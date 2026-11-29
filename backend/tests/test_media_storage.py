"""Тесты локального хранилища медиа."""

from __future__ import annotations

import hashlib

import pytest

from app.adapters.errors import MediaValidationError, StorageError
from app.adapters.storage.local import LocalStorageAdapter


def _storage(tmp_path, **overrides) -> LocalStorageAdapter:
    params = {
        "max_bytes": 1024 * 1024,
        "allowed_mime": {"image/png", "image/jpeg"},
        **overrides,
    }
    return LocalStorageAdapter(tmp_path, **params)


async def test_save_bytes_is_content_addressed_and_deduplicated(tmp_path) -> None:
    storage = _storage(tmp_path)
    data = b"\x89PNG-fake-bytes"

    first = await storage.save_bytes(data, filename="a.png", mime_type="image/png")
    second = await storage.save_bytes(data, filename="b.png", mime_type="image/png")

    expected_sha = hashlib.sha256(data).hexdigest()
    assert first.sha256 == expected_sha
    assert first.size_bytes == len(data)
    assert first.mime_type == "image/png"
    assert first.relative_path == second.relative_path
    assert first.relative_path.startswith(expected_sha[:2] + "/")
    assert await storage.exists(first.relative_path)

    # Один и тот же контент — один файл
    files = [p for p in tmp_path.rglob("*") if p.is_file() and ".tmp" not in p.parts]
    assert len(files) == 1


async def test_save_file_copies_and_hashes(tmp_path) -> None:
    source = tmp_path / "src.jpg"
    source.write_bytes(b"jpeg-data")
    storage = _storage(tmp_path / "store")

    stored = await storage.save_file(source, filename="src.jpg", mime_type="image/jpeg")
    assert stored.sha256 == hashlib.sha256(b"jpeg-data").hexdigest()
    abs_path = storage.resolve(stored.relative_path)
    assert abs_path.is_file()
    assert abs_path.read_bytes() == b"jpeg-data"


async def test_mime_is_guessed_from_filename(tmp_path) -> None:
    storage = _storage(tmp_path)
    stored = await storage.save_bytes(b"data", filename="pic.png")
    assert stored.mime_type == "image/png"


async def test_rejects_disallowed_mime(tmp_path) -> None:
    storage = _storage(tmp_path)
    with pytest.raises(MediaValidationError, match="MIME"):
        await storage.save_bytes(b"data", filename="file.exe", mime_type="application/x-msdownload")


async def test_rejects_oversized_file(tmp_path) -> None:
    storage = _storage(tmp_path, max_bytes=4)
    with pytest.raises(MediaValidationError, match="размер"):
        await storage.save_bytes(b"12345", filename="a.png", mime_type="image/png")


async def test_rejects_empty_file(tmp_path) -> None:
    storage = _storage(tmp_path)
    with pytest.raises(MediaValidationError, match="Пустой"):
        await storage.save_bytes(b"", filename="a.png", mime_type="image/png")


def test_resolve_blocks_path_traversal(tmp_path) -> None:
    storage = _storage(tmp_path)
    with pytest.raises(StorageError):
        storage.resolve("../outside.png")
    with pytest.raises(StorageError):
        storage.resolve("/etc/passwd")


async def test_delete(tmp_path) -> None:
    storage = _storage(tmp_path)
    stored = await storage.save_bytes(b"x", filename="a.png", mime_type="image/png")
    assert await storage.delete(stored.relative_path) is True
    assert await storage.exists(stored.relative_path) is False
    assert await storage.delete(stored.relative_path) is False
