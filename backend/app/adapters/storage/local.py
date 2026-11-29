"""Локальное хранилище медиа с контент-адресацией.

* путь строится из SHA-256, а не из имени пользователя → нет path traversal;
* дубликаты файлов не занимают место дважды;
* проверяются размер и MIME (allowlist).
"""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
import uuid
from pathlib import Path

from app.adapters.errors import MediaValidationError, StorageError
from app.adapters.storage.base import StoredFile


class LocalStorageAdapter:
    """Файловое хранилище под заданным корнем."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int,
        allowed_mime: set[str],
    ) -> None:
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.allowed_mime = {m.strip().lower() for m in allowed_mime if m.strip()}

    # --- Публичный контракт ---------------------------------------------

    async def save_file(
        self,
        source: Path,
        *,
        filename: str,
        mime_type: str | None = None,
    ) -> StoredFile:
        source = Path(source)
        if not source.is_file():
            raise MediaValidationError(f"Файл не найден: {source}")
        size = source.stat().st_size
        resolved_mime = self._validate(filename, mime_type, size)
        return await asyncio.to_thread(self._save_file_sync, source, filename, resolved_mime)

    async def save_bytes(
        self,
        data: bytes,
        *,
        filename: str,
        mime_type: str | None = None,
    ) -> StoredFile:
        resolved_mime = self._validate(filename, mime_type, len(data))
        return await asyncio.to_thread(self._save_bytes_sync, data, filename, resolved_mime)

    async def exists(self, relative_path: str) -> bool:
        return await asyncio.to_thread(lambda: self.resolve(relative_path).is_file())

    async def delete(self, relative_path: str) -> bool:
        def _delete() -> bool:
            path = self.resolve(relative_path)
            if path.is_file():
                path.unlink()
                return True
            return False

        return await asyncio.to_thread(_delete)

    def resolve(self, relative_path: str) -> Path:
        """Безопасно превращает относительный путь в абсолютный."""
        if not relative_path or relative_path.startswith(("/", "\\")):
            raise StorageError("Некорректный путь хранилища")
        candidate = (self.root / relative_path).resolve()
        root = self.root.resolve()
        if root != candidate and root not in candidate.parents:
            raise StorageError("Путь выходит за корень хранилища")
        return candidate

    # --- Внутреннее -----------------------------------------------------

    def _validate(self, filename: str, mime_type: str | None, size: int) -> str:
        if size <= 0:
            raise MediaValidationError("Пустой файл")
        if size > self.max_bytes:
            raise MediaValidationError(f"Файл больше допустимого размера ({self.max_bytes} байт)")
        resolved = (mime_type or mimetypes.guess_type(filename)[0] or "").lower()
        if resolved not in self.allowed_mime:
            raise MediaValidationError(f"MIME-тип не разрешён: {resolved or 'unknown'}")
        return resolved

    def _extension_for(self, filename: str, mime_type: str) -> str:
        suffix = Path(filename).suffix.lower()
        if suffix and len(suffix) <= 10:
            return suffix
        guessed = mimetypes.guess_extension(mime_type) or ""
        return guessed

    def _target(self, sha256: str, extension: str) -> Path:
        return self.root / sha256[:2] / f"{sha256}{extension}"

    def _save_file_sync(self, source: Path, filename: str, mime_type: str) -> StoredFile:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp_dir = self.root / ".tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = tmp_dir / f"{uuid.uuid4().hex}.part"

        hasher = hashlib.sha256()
        try:
            with source.open("rb") as src, tmp_path.open("wb") as dst:
                while chunk := src.read(1024 * 1024):
                    hasher.update(chunk)
                    dst.write(chunk)
            sha256 = hasher.hexdigest()
            target = self._target(sha256, self._extension_for(filename, mime_type))
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                tmp_path.unlink(missing_ok=True)
            else:
                os.replace(tmp_path, target)
        finally:
            tmp_path.unlink(missing_ok=True)

        return StoredFile(
            relative_path=self._relative(target),
            sha256=sha256,
            size_bytes=source.stat().st_size,
            mime_type=mime_type,
        )

    def _save_bytes_sync(self, data: bytes, filename: str, mime_type: str) -> StoredFile:
        sha256 = hashlib.sha256(data).hexdigest()
        target = self._target(sha256, self._extension_for(filename, mime_type))
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_name(target.name + ".part")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        return StoredFile(
            relative_path=self._relative(target),
            sha256=sha256,
            size_bytes=len(data),
            mime_type=mime_type,
        )

    def _relative(self, target: Path) -> str:
        try:
            return target.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError as exc:  # pragma: no cover - защита от регрессии
            raise StorageError("Файл вне корня хранилища") from exc
