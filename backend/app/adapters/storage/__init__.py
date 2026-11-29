"""Хранилище медиа."""

from app.adapters.storage.base import StorageAdapter, StoredFile
from app.adapters.storage.local import LocalStorageAdapter

__all__ = ["LocalStorageAdapter", "StorageAdapter", "StoredFile"]
