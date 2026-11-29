"""Медиатека MANU AI (§6.7, Этап 6).

Возможности:
  * ингест медиа из оригинального Telegram-экспорта в локальное хранилище;
  * дедупликация файлов по SHA-256;
  * учёт прав и fail-closed проверка перед публикацией;
  * регистрация сгенерированных изображений с обязательным подтверждением прав.

Сервис НЕ публикует и не обходит approval: он только готовит медиа и
выдаёт решение о допустимости использования.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import MediaValidationError
from app.adapters.storage.base import StorageAdapter, StoredFile
from app.domain.media_rights import (
    RIGHTS_STATUSES,
    USABLE_RIGHTS,
    can_use_in_publication,
)
from app.domain.models import MediaAsset


@dataclass(frozen=True)
class UsageDecision:
    """Решение о допустимости использования медиа в публикации."""

    allowed: bool
    reason: str
    rights_status: str | None
    has_file: bool


class MediaLibraryService:
    """Подготовка и учёт медиа."""

    def __init__(
        self,
        session: AsyncSession,
        storage: StorageAdapter,
        *,
        export_root: Path | None = None,
    ) -> None:
        self.session = session
        self.storage = storage
        self.export_root = Path(export_root) if export_root else None

    # --- Чтение ---------------------------------------------------------

    async def list_items(
        self,
        *,
        kind: str | None = None,
        rights_status: str | None = None,
        source_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MediaAsset]:
        stmt = select(MediaAsset).where(MediaAsset.is_active.is_(True))
        if kind:
            stmt = stmt.where(MediaAsset.kind == kind)
        if rights_status:
            stmt = stmt.where(MediaAsset.rights_status == rights_status)
        if source_type:
            stmt = stmt.where(MediaAsset.source_type == source_type)
        stmt = stmt.order_by(MediaAsset.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, asset_id: uuid.UUID) -> MediaAsset | None:
        return await self.session.scalar(select(MediaAsset).where(MediaAsset.id == asset_id))

    # --- Ингест из Telegram-экспорта ------------------------------------

    async def ingest_from_export(
        self,
        asset_id: uuid.UUID,
        *,
        export_root: Path | None = None,
    ) -> MediaAsset:
        asset = await self.get(asset_id)
        if asset is None:
            raise LookupError("Медиа не найдено")
        if not asset.source_path:
            raise MediaValidationError(
                "У этого медиа нет пути в экспорте (status=not_exported): "
                "файл отсутствует в выгрузке"
            )

        root = Path(export_root) if export_root else self.export_root
        if root is None:
            raise MediaValidationError(
                "Не задан каталог оригинального экспорта (media_export_root)"
            )
        root = root.resolve()
        source = (root / asset.source_path).resolve()
        if root != source and root not in source.parents:
            raise MediaValidationError("Путь к файлу выходит за каталог экспорта")
        if not source.is_file():
            raise MediaValidationError(f"Файл отсутствует в экспорте: {asset.source_path}")

        stored = await self.storage.save_file(
            source,
            filename=source.name,
            mime_type=asset.mime_type,
        )

        # Дедупликация: тот же файл уже сохранён под другой ссылкой
        duplicate = await self.session.scalar(
            select(MediaAsset)
            .where(
                MediaAsset.sha256 == stored.sha256,
                MediaAsset.local_path.is_not(None),
                MediaAsset.id != asset.id,
            )
            .limit(1)
        )
        asset.local_path = duplicate.local_path if duplicate is not None else stored.relative_path
        asset.sha256 = stored.sha256
        asset.size_bytes = stored.size_bytes
        asset.mime_type = asset.mime_type or stored.mime_type
        asset.file_name = asset.file_name or source.name
        asset.status = "copied"

        await self.session.flush()
        return asset

    # --- Права ----------------------------------------------------------

    async def set_rights(
        self,
        asset_id: uuid.UUID,
        *,
        rights_status: str,
        license_name: str | None = None,
        license_url: str | None = None,
        author: str | None = None,
        description: str | None = None,
        notes: str | None = None,
    ) -> MediaAsset:
        if rights_status not in RIGHTS_STATUSES:
            raise MediaValidationError(f"Неизвестный статус прав: {rights_status!r}")
        if rights_status == "clear" and not (license_name or license_url):
            raise MediaValidationError(
                "Для статуса clear нужна лицензия: license_name или license_url"
            )

        asset = await self.get(asset_id)
        if asset is None:
            raise LookupError("Медиа не найдено")

        asset.rights_status = rights_status
        if license_name is not None:
            asset.license_name = license_name
        if license_url is not None:
            asset.license_url = license_url
        if author is not None:
            asset.author = author
        if description is not None:
            asset.description = description
        if notes is not None:
            asset.rights_notes = notes

        await self.session.flush()
        return asset

    async def usage_decision(self, asset_id: uuid.UUID) -> UsageDecision:
        asset = await self.get(asset_id)
        if asset is None:
            raise LookupError("Медиа не найдено")

        has_file = False
        if asset.local_path:
            try:
                has_file = await self.storage.exists(asset.local_path)
            except Exception:
                has_file = False

        allowed, reason = can_use_in_publication(asset.rights_status, has_file=has_file)
        if allowed and asset.status == "blocked":
            allowed, reason = False, "Медиа помечено как заблокированное"

        return UsageDecision(
            allowed=allowed,
            reason=reason,
            rights_status=asset.rights_status,
            has_file=has_file,
        )

    # --- Регистрация сгенерированного изображения -----------------------

    async def register_generated(
        self,
        *,
        channel_id: uuid.UUID,
        provider: str,
        prompt: str,
        stored: StoredFile,
        width: int | None = None,
        height: int | None = None,
    ) -> MediaAsset:
        asset = MediaAsset(
            channel_id=channel_id,
            message_id=None,
            identity=f"generated:{uuid.uuid4()}",
            telegram_message_id=None,
            kind="generated_image",
            source_type="generated",
            provider=provider,
            prompt=prompt,
            status="copied",
            local_path=stored.relative_path,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            mime_type=stored.mime_type,
            width=width,
            height=height,
            # Права на генерацию подтверждает владелец — до этого запрет
            rights_status="unclear",
        )
        self.session.add(asset)
        await self.session.flush()
        return asset

    # --- Политика -------------------------------------------------------

    @staticmethod
    def usable_rights() -> frozenset[str]:
        return USABLE_RIGHTS
