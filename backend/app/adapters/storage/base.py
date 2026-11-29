"""Контракт локального хранилища медиа (§6.7, §14)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class StoredFile:
    """Файл, сохранённый в хранилище."""

    relative_path: str
    sha256: str
    size_bytes: int
    mime_type: str


@runtime_checkable
class StorageAdapter(Protocol):
    """Хранилище медиафайлов."""

    async def save_file(
        self,
        source: Path,
        *,
        filename: str,
        mime_type: str | None = None,
    ) -> StoredFile:
        """Скопировать файл в хранилище (контент-адресация по SHA-256)."""
        ...

    async def save_bytes(
        self,
        data: bytes,
        *,
        filename: str,
        mime_type: str | None = None,
    ) -> StoredFile:
        """Сохранить байты в хранилище."""
        ...

    async def exists(self, relative_path: str) -> bool:
        """Есть ли файл по относительному пути."""
        ...

    async def delete(self, relative_path: str) -> bool:
        """Удалить файл (True, если он был)."""
        ...

    def resolve(self, relative_path: str) -> Path:
        """Абсолютный путь с защитой от выхода за корень хранилища."""
        ...
