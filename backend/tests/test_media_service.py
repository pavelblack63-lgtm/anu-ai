"""Тесты сервиса медиатеки: ингест, дедупликация, права, fail-closed."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.errors import MediaValidationError
from app.adapters.storage.local import LocalStorageAdapter
from app.domain.models import Channel, MediaAsset
from app.services.media_library import MediaLibraryService


def _storage(tmp_path) -> LocalStorageAdapter:
    return LocalStorageAdapter(
        tmp_path / "store",
        max_bytes=1024 * 1024,
        allowed_mime={"image/png", "image/jpeg"},
    )


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


def _asset(channel_id, *, source_path="photos/a.jpg", identity=None, kind="photo") -> MediaAsset:
    return MediaAsset(
        channel_id=channel_id,
        identity=identity or f"{uuid.uuid4().hex}",
        telegram_message_id=1,
        kind=kind,
        source_path=source_path,
        file_name="a.jpg" if source_path else None,
        mime_type="image/jpeg",
        status="present",
    )


async def test_ingest_copies_file(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    export = tmp_path / "export"
    (export / "photos").mkdir(parents=True)
    (export / "photos" / "a.jpg").write_bytes(b"jpeg-bytes")

    asset = _asset(channel.id)
    db_session.add(asset)
    await db_session.flush()

    storage = _storage(tmp_path)
    service = MediaLibraryService(db_session, storage, export_root=export)
    updated = await service.ingest_from_export(asset.id)

    assert updated.status == "copied"
    assert updated.sha256
    assert updated.local_path
    assert await storage.exists(updated.local_path)


async def test_ingest_deduplicates_identical_files(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    export = tmp_path / "export"
    (export / "photos").mkdir(parents=True)
    (export / "photos" / "a.jpg").write_bytes(b"same")

    first = _asset(channel.id)
    second = _asset(channel.id)
    db_session.add_all([first, second])
    await db_session.flush()

    storage = _storage(tmp_path)
    service = MediaLibraryService(db_session, storage, export_root=export)
    await service.ingest_from_export(first.id)
    await service.ingest_from_export(second.id)
    await db_session.commit()

    assert first.local_path == second.local_path
    count = await db_session.scalar(select(func.count()).select_from(MediaAsset))
    assert count == 2  # две ссылки, один файл


async def test_ingest_not_exported_rejected(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    asset = _asset(channel.id, source_path=None)
    db_session.add(asset)
    await db_session.flush()

    service = MediaLibraryService(db_session, _storage(tmp_path), export_root=tmp_path)
    with pytest.raises(MediaValidationError, match=r"not_exported|пути"):
        await service.ingest_from_export(asset.id)


async def test_ingest_requires_export_root(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    asset = _asset(channel.id)
    db_session.add(asset)
    await db_session.flush()

    service = MediaLibraryService(db_session, _storage(tmp_path), export_root=None)
    with pytest.raises(MediaValidationError, match="экспорта"):
        await service.ingest_from_export(asset.id)


async def test_ingest_blocks_path_traversal(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    export = tmp_path / "export"
    export.mkdir()
    (tmp_path / "secret.jpg").write_bytes(b"secret")

    asset = _asset(channel.id, source_path="../secret.jpg")
    db_session.add(asset)
    await db_session.flush()

    service = MediaLibraryService(db_session, _storage(tmp_path), export_root=export)
    with pytest.raises(MediaValidationError, match="выходит"):
        await service.ingest_from_export(asset.id)


async def test_usage_is_fail_closed(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    export = tmp_path / "export"
    (export / "photos").mkdir(parents=True)
    (export / "photos" / "a.jpg").write_bytes(b"jpeg")

    asset = _asset(channel.id)
    db_session.add(asset)
    await db_session.flush()

    storage = _storage(tmp_path)
    service = MediaLibraryService(db_session, storage, export_root=export)

    # До ингеста файла нет
    decision = await service.usage_decision(asset.id)
    assert decision.allowed is False
    assert decision.has_file is False

    await service.ingest_from_export(asset.id)

    # Файл есть, но права не подтверждены
    decision = await service.usage_decision(asset.id)
    assert decision.allowed is False
    assert "не указан" in decision.reason or "неясны" in decision.reason

    # clear без лицензии запрещён
    with pytest.raises(MediaValidationError, match="лицензия"):
        await service.set_rights(asset.id, rights_status="clear")

    await service.set_rights(asset.id, rights_status="clear", license_name="CC0")
    decision = await service.usage_decision(asset.id)
    assert decision.allowed is True

    await service.set_rights(asset.id, rights_status="blocked")
    decision = await service.usage_decision(asset.id)
    assert decision.allowed is False


async def test_register_generated_requires_rights_confirmation(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    storage = _storage(tmp_path)
    stored = await storage.save_bytes(b"png", filename="g", mime_type="image/png")

    service = MediaLibraryService(db_session, storage)
    asset = await service.register_generated(
        channel_id=channel.id,
        provider="fake-gen",
        prompt="капсула",
        stored=stored,
        width=512,
        height=512,
    )
    await db_session.flush()

    assert asset.source_type == "generated"
    assert asset.rights_status == "unclear"
    assert asset.provider == "fake-gen"

    decision = await service.usage_decision(asset.id)
    assert decision.allowed is False

    await service.set_rights(asset.id, rights_status="owned")
    decision = await service.usage_decision(asset.id)
    assert decision.allowed is True


async def test_set_rights_unknown_status(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    asset = _asset(channel.id)
    db_session.add(asset)
    await db_session.flush()

    service = MediaLibraryService(db_session, _storage(tmp_path))
    with pytest.raises(MediaValidationError, match="статус"):
        await service.set_rights(asset.id, rights_status="whatever")


async def test_list_items_filters(db_session, tmp_path) -> None:
    channel = await _channel(db_session)
    photo = _asset(channel.id, identity="p1")
    generated = _asset(channel.id, identity="g1", kind="generated_image")
    generated.source_type = "generated"
    generated.rights_status = "owned"
    db_session.add_all([photo, generated])
    await db_session.flush()

    service = MediaLibraryService(db_session, _storage(tmp_path))
    all_items = await service.list_items()
    assert len(all_items) == 2

    owned = await service.list_items(rights_status="owned")
    assert [a.id for a in owned] == [generated.id]

    generated_only = await service.list_items(source_type="generated")
    assert [a.id for a in generated_only] == [generated.id]
