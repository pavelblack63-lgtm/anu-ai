"""Декларативный базовый класс SQLAlchemy 2.0."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """База для всех моделей MANU AI."""
