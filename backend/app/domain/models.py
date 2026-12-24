"""SQLAlchemy-модели MANU AI.

Правила (§12):
  - UUID в качестве первичного ключа;
  - даты хранятся в UTC (TIMESTAMPTZ);
  - миграции — через Alembic;
  - импортированные сообщения идемпотентны: UNIQUE(channel_id, telegram_message_id).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    """Общие поля created_at / updated_at (UTC)."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# =====================================================================
# Доступ (Этап 2 — авторизация и RBAC)
# =====================================================================


class Role(Base, TimestampMixin):
    """Роль пользователя. OWNER — единственная роль, имеющая право согласования."""

    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)

    users: Mapped[list[User]] = relationship(secondary="user_roles", back_populates="roles")


class User(Base, TimestampMixin):
    """Пользователь системы."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Хэш пароля (argon2id). Никогда не хранится открытым.
    password_hash: Mapped[str | None] = mapped_column(String(512))
    # Telegram user ID владельца — критично для Approval Engine (fail-closed без него)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    roles: Mapped[list[Role]] = relationship(secondary="user_roles", back_populates="users")


class RevokedAccessToken(Base):
    """Отозванный access-токен: только идентификатор и время истечения."""

    __tablename__ = "revoked_access_tokens"

    jti: Mapped[str] = mapped_column(Text(), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )


class UserRole(Base):
    """Связь пользователь ↔ роль."""

    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_role"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), nullable=False
    )


# =====================================================================
# Канал и импорт Telegram-архива (Этап 3 — первый вертикальный срез)
# =====================================================================


class Channel(Base, TimestampMixin):
    """Telegram-канал бренда."""

    __tablename__ = "channels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    # ID канала в Telegram (для @manustylist = 1224099327)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    username: Mapped[str | None] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # public_channel / private_channel / group / ...
    channel_type: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    # Подпись автора, добавляемая к тексту при создании версии (§ авторство)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)

    import_batches: Mapped[list[ImportBatch]] = relationship(
        back_populates="channel", cascade="all, delete-orphan"
    )
    messages: Mapped[list[ImportedMessage]] = relationship(
        back_populates="channel", cascade="all, delete-orphan"
    )


class ImportBatch(Base, TimestampMixin):
    """Один запуск импорта Telegram-архива.

    Источник истины по объёму — этот объект + его report (JSONB).
    """

    __tablename__ = "import_batches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Источник
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Статус: pending | running | completed | failed
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)

    # Счётчики
    total_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imported_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    media_referenced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Отчёт импорта (§6, Этап 3)
    report: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    channel: Mapped[Channel] = relationship(back_populates="import_batches")


class ImportedMessage(Base):
    """Сообщение Telegram-канала, импортированное из архива.

    Идемпотентность: UNIQUE(channel_id, telegram_message_id) —
    повторный импорт не создаёт дубликатов.
    """

    __tablename__ = "imported_messages"
    __table_args__ = (
        UniqueConstraint("channel_id", "telegram_message_id", name="uq_imported_message_identity"),
        Index("ix_imported_messages_channel_date", "channel_id", "date"),
        Index("ix_imported_messages_type", "message_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False
    )
    import_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True
    )

    # Идентичность в Telegram
    telegram_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Содержимое
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # message | service
    message_type: Mapped[str] = mapped_column(String(32), nullable=False, default="message")
    text: Mapped[str | None] = mapped_column(Text)
    # Полный оригинал записи из result.json — для точного восстановления
    raw: Mapped[dict | None] = mapped_column(JSONB)

    # Метаданные
    has_media: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    media_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reply_to_message_id: Mapped[int | None] = mapped_column(BigInteger)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    views: Mapped[int | None] = mapped_column(BigInteger)
    forwards: Mapped[int | None] = mapped_column(BigInteger)
    reactions: Mapped[dict | None] = mapped_column(JSONB)

    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    channel: Mapped[Channel] = relationship(back_populates="messages")
    media: Mapped[list[MediaAsset]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class MediaAsset(Base, TimestampMixin):
    """Медиафайл, на который ссылается сообщение.

    Одна строка = одна ссылка на медиа в сообщении (не уникальный файл).
    Уникальность обеспечивает `identity` формата
    `<telegram_message_id>:<kind>:<source_path или ->`, поэтому число
    строк совпадает с числом ссылок в отчёте импорта.

    В экспорте канала доступны только фотографии (docs/00-AUDIT.md §4.3):
    у 98 не-фото вложений поле `file` содержит заглушку
    "(File not included. Change data exporting settings to download.)",
    поэтому `source_path` у них NULL, а `status="not_exported"`.

    Статусы:
      present       — файл найден в media_root
      missing       — файла нет в media_root
      not_exported  — в экспорте файл отсутствует (заглушка или нет пути)
      copied        — скопирован в data/media
      blocked       — права не подтверждены, использование запрещено (§6.7)
    """

    __tablename__ = "media_assets"
    __table_args__ = (
        UniqueConstraint("channel_id", "identity", name="uq_media_asset_identity"),
        Index("ix_media_assets_kind", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("imported_messages.id", ondelete="CASCADE"), index=True
    )
    # Стабильный идентификатор ссылки — гарантия идемпотентности повторного импорта
    identity: Mapped[str] = mapped_column(String(1024), nullable=False)
    # ID сообщения в Telegram (есть даже если строка сообщения не импортирована)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, index=True)

    # photo | video_file | voice_message | animation | document | ...
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # Путь внутри экспорта, например "photos/photo_578@16-09-2024_18-55-35.jpg"
    source_path: Mapped[str | None] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(String(512))
    mime_type: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)

    # Локальное хранилище после копирования в data/media
    local_path: Mapped[str | None] = mapped_column(Text)
    # present | missing | not_exported | copied | blocked
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="referenced", index=True
    )

    # --- Медиатека (Этап 6) ---
    # telegram_import | upload | searched | generated
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="telegram_import", index=True
    )
    # Провайдер, отдавший файл (для searched/generated)
    provider: Mapped[str | None] = mapped_column(String(64))
    # Промпт генерации
    prompt: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(Text)
    license_name: Mapped[str | None] = mapped_column(String(255))
    license_url: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    rights_notes: Mapped[str | None] = mapped_column(Text)
    # Доступно в медиатеке
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Права на использование (§6.7): при неясности — запрет
    license_info: Mapped[dict | None] = mapped_column(JSONB)
    rights_status: Mapped[str | None] = mapped_column(String(32))  # clear | unclear | owned

    message: Mapped[ImportedMessage | None] = relationship(back_populates="media")


# =====================================================================
# Рубрикатор и сегменты аудитории (Этап 4 — анализ канала)
#
# Доли контента, приоритеты и сезонность настраиваются владельцем через
# интерфейс — они НЕ зашиты в код (§5.3 МАСТЕР-ПРОМПТ).
# =====================================================================


class AudienceSegment(Base, TimestampMixin):
    """Сегмент аудитории (§5.2).

    Три базовых сегмента: B2C_STYLE, B2B_FASHION, GENERAL_FASHION.
    Каждая публикация имеет один основной сегмент.
    """

    __tablename__ = "audience_segments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # B2C_STYLE | B2B_FASHION | GENERAL_FASHION
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    rubrics: Mapped[list[Rubric]] = relationship(back_populates="target_segment_obj")
    themes: Mapped[list[MessageTheme]] = relationship(back_populates="segment")


class Rubric(Base, TimestampMixin):
    """Рубрика контента (§5.3).

    Управляемые рубрики: владелец может создавать, редактировать,
    архивировать, задавать приоритет, долю контента, целевой сегмент,
    сезонность и частоту публикаций.
    """

    __tablename__ = "rubrics"
    __table_args__ = (Index("ix_rubrics_is_active", "is_active"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    # Приоритет рубрики (чем выше, тем важнее)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Целевой сегмент аудитории (опционально)
    target_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audience_segments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Сезонность: все季 seasons | весна-лето | осень-зима | ...
    seasonality: Mapped[str | None] = mapped_column(String(64))
    # Желаемая частота публикаций в неделю (0 = не регламентировано)
    frequency_per_week: Mapped[int | None] = mapped_column(Integer)
    # Доля контента в процентах (0..100). Настраивается владельцем, не зашита в код.
    content_share_percent: Mapped[float | None] = mapped_column(Numeric(5, 2))

    target_segment_obj: Mapped[AudienceSegment | None] = relationship(back_populates="rubrics")
    themes: Mapped[list[MessageTheme]] = relationship(back_populates="rubric")


class MessageTheme(Base):
    """Тематическая метка импортированного сообщения.

    Одна метка на сообщение. Содержит ссылку на исходное сообщение
    (source_ref = telegram_message_id) — все выводы имеют источник (§5.5).
    """

    __tablename__ = "message_themes"
    __table_args__ = (
        UniqueConstraint("imported_message_id", name="uq_message_theme_message"),
        Index("ix_message_themes_channel", "channel_id"),
        Index("ix_message_themes_rubric", "rubric_id"),
        Index("ix_message_themes_segment", "segment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    imported_message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("imported_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="SET NULL"), nullable=True, index=True
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audience_segments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Уверенность классификации (0..1)
    confidence: Mapped[float] = mapped_column(Numeric(3, 2), default=0.0, nullable=False)
    # Ссылка на исходное сообщение в архиве (source_ref)
    source_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    # Ключевые слова, найденные при классификации (только для справки —
    # не используется как единственный источник истины)
    keywords_matched: Mapped[list[str] | None] = mapped_column(JSONB)
    # Метод классификации: keyword_heuristic | llm | manual
    classification_method: Mapped[str] = mapped_column(String(32), default="keyword_heuristic")
    classified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    channel: Mapped[Channel] = relationship()
    message: Mapped[ImportedMessage] = relationship()
    rubric: Mapped[Rubric | None] = relationship(back_populates="themes")
    segment: Mapped[AudienceSegment | None] = relationship(back_populates="themes")


# =====================================================================
# База знаний MANU AI (Этап 4)
#
# Собственное хранилище знаний — не память Hermes (§8).
# Каждый фрагмент знания содержит источник и метаданные.
# =====================================================================


class KnowledgeDocument(Base, TimestampMixin):
    """Документ базы знаний."""

    __tablename__ = "knowledge_documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # telegram_archive | research | manual | brand_voice
    source_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_ref: Mapped[str | None] = mapped_column(String(255), index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    doc_metadata: Mapped[dict | None] = mapped_column(JSONB)

    chunks: Mapped[list[KnowledgeChunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class KnowledgeChunk(Base):
    """Чанк документа для RAG с векторным представлением."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (Index("ix_knowledge_chunks_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Вектор эмбеддинга (размерность зависит от модели эмбеддингов)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    doc_metadata: Mapped[dict | None] = mapped_column(JSONB)

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")


# =====================================================================
# Brand Voice Profile (Этап 4)
#
# Профиль авторского стиля, построенный на реальных публикациях канала.
# Не копирует целые старые публикации и не превращает всё в один шаблон.
# =====================================================================


class BrandVoiceProfile(Base, TimestampMixin):
    """Профиль авторского стиля канала."""

    __tablename__ = "brand_voice_profiles"
    __table_args__ = (Index("ix_brand_voice_profiles_is_active", "is_active"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Общая характеристика авторского голоса
    overall_character: Mapped[str] = mapped_column(Text, nullable=False)
    # Особенности B2C-публикаций
    b2c_characteristics: Mapped[str | None] = mapped_column(Text)
    # Особенности B2B-публикаций
    b2b_characteristics: Mapped[str | None] = mapped_column(Text)
    # Особенности продающих публикаций
    selling_characteristics: Mapped[str | None] = mapped_column(Text)
    # Особенности экспертных публикаций
    expert_characteristics: Mapped[str | None] = mapped_column(Text)
    # Нежелательные речевые конструкции
    undesirable_constructs: Mapped[list[str] | None] = mapped_column(JSONB)
    # Рекомендация по длине публикации
    length_recommendation: Mapped[str | None] = mapped_column(Text)
    # Рекомендация по структуре публикации
    structure_recommendation: Mapped[str | None] = mapped_column(Text)
    # Рекомендация по использованию эмодзи
    emoji_usage: Mapped[str | None] = mapped_column(Text)
    # Рекомендация по частоте CTA
    cta_frequency: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    examples: Mapped[list[BrandVoiceExample]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class BrandVoiceExample(Base):
    """Реальный пример публикации из архива, иллюстрирующий профиль стиля."""

    __tablename__ = "brand_voice_examples"
    __table_args__ = (
        Index("ix_brand_voice_examples_profile", "profile_id"),
        Index("ix_brand_voice_examples_message", "telegram_message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("brand_voice_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    telegram_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    why_good: Mapped[str | None] = mapped_column(Text)

    profile: Mapped[BrandVoiceProfile] = relationship(back_populates="examples")


# =====================================================================
# Идеи контента (Этап 4)
# =====================================================================


class ContentIdea(Base, TimestampMixin):
    """Идея публикации, предложенная AI или владельцем."""

    __tablename__ = "content_ideas"
    __table_args__ = (
        Index("ix_content_ideas_status", "status"),
        Index("ix_content_ideas_segment", "segment_id"),
        Index("ix_content_ideas_rubric", "rubric_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    goal: Mapped[str | None] = mapped_column(Text)
    # format: статья | подборка | опрос | кейс | экспертный разбор | ...
    format: Mapped[str | None] = mapped_column(String(64))
    suggested_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    information_cause: Mapped[str | None] = mapped_column(Text)
    potential_cta: Mapped[str | None] = mapped_column(Text)
    needs_research: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    needs_image: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # proposed | accepted | rejected | in_work
    status: Mapped[str] = mapped_column(String(32), default="proposed", nullable=False)
    # Ссылка на исходное сообщение архива, если идея оттуда взята
    source_message_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audience_segments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rubrics.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    segment: Mapped[AudienceSegment | None] = relationship()
    rubric: Mapped[Rubric | None] = relationship()
    channel: Mapped[Channel] = relationship()


# =====================================================================
# Журнал действий (Этап 2, §14 — аудит)
# =====================================================================


class AuditLog(Base):
    """Запись журнала действий (без секретов)."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_action", "action"),
        Index("ix_audit_logs_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # login_success | login_failed | user_created | media_ingested | ...
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity: Mapped[str | None] = mapped_column(String(128))
    entity_id: Mapped[str | None] = mapped_column(String(128))
    detail: Mapped[dict | None] = mapped_column(JSONB)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# =====================================================================
# Публикации, версии и согласование (Этап 7)
#
# Версии неизменяемы: редактирование создаёт новую версию с новым
# content_hash. Любое изменение контента/медиа/даты/канала аннулирует
# активное согласование (§6.10).
# =====================================================================


class Post(Base, TimestampMixin):
    """Публикация канала."""

    __tablename__ = "posts"
    __table_args__ = (
        Index("ix_posts_status", "status"),
        Index("ix_posts_scheduled_at", "scheduled_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="SET NULL"), index=True
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audience_segments.id", ondelete="SET NULL"), index=True
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # IDEA | DRAFT | IN_REVIEW | REVISION | APPROVED | SCHEDULED | PUBLISHING |
    # PUBLISHED | REJECTED | FAILED | CANCELLED
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Доработка: комментарий последнего запроса, его автор и время
    revision_comment: Mapped[str | None] = mapped_column(Text)
    revision_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision_requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Номер текущего раунда доработки (0 — доработок ещё не было)
    revision_round: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    versions: Mapped[list[PostVersion]] = relationship(
        back_populates="post", cascade="all, delete-orphan"
    )
    approvals: Mapped[list[Approval]] = relationship(
        back_populates="post", cascade="all, delete-orphan"
    )
    revisions: Mapped[list[PostRevision]] = relationship(
        back_populates="post", cascade="all, delete-orphan"
    )


class PostVersion(Base):
    """Неизменяемая версия публикации."""

    __tablename__ = "post_versions"
    __table_args__ = (
        UniqueConstraint("post_id", "version_number", name="uq_post_version_number"),
        Index("ix_post_versions_post", "post_id"),
        Index("ix_post_versions_hash", "content_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    telegram_entities: Mapped[list | None] = mapped_column(JSONB)
    # JSON TipTap/ProseMirror — для повторного редактирования без потери структуры
    editor_doc: Mapped[dict | None] = mapped_column(JSONB)
    # Список id медиа (media_assets.id) в порядке публикации
    media_ids: Mapped[list | None] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Verification metadata is version-bound and does not change content.
    fact_check_status: Mapped[str | None] = mapped_column(String(16))
    fact_check_hash: Mapped[str | None] = mapped_column(String(64))
    fact_check_report: Mapped[dict | None] = mapped_column(JSONB)
    fact_check_advice: Mapped[dict | None] = mapped_column(JSONB)
    fact_checked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    fact_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    post: Mapped[Post] = relationship(back_populates="versions")


class Approval(Base):
    """Согласование конкретной версии публикации владельцем."""

    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_post", "post_id"),
        # Не более одного активного согласования на публикацию
        Index(
            "uq_active_approval_per_post",
            "post_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    post_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="CASCADE"), nullable=False
    )
    approved_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Хэш контента версии на момент согласования
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Зафиксированные канал и время
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False
    )
    # Фактический адресат Telegram; NULL означает, что старый адресат неизвестен.
    telegram_target: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # active | invalidated
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    invalidated_reason: Mapped[str | None] = mapped_column(Text)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    post: Mapped[Post] = relationship(back_populates="approvals")


# =====================================================================
# Telegram Approval Bot (Этап 8)
# =====================================================================


class TelegramApprovalMessage(Base, TimestampMixin):
    """Уведомление о публикации, отправленное в Telegram.

    callback_token — одноразовый случайный токен для кнопок; по нему
    находится публикация без доверия к данным из callback.
    """

    __tablename__ = "telegram_approval_messages"
    __table_args__ = (
        UniqueConstraint("callback_token", name="uq_telegram_callback_token"),
        Index("ix_telegram_approval_post", "post_id"),
        Index("ix_telegram_approval_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    post_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="CASCADE"), nullable=False
    )
    # Адресат показан на карточке; NULL у прежних или ненастроенных карточек.
    telegram_target: Mapped[str | None] = mapped_column(Text)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    callback_token: Mapped[str] = mapped_column(String(64), nullable=False)
    # pending | approved | rejected | revised | expired
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    responded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationOutbox(Base, TimestampMixin):
    """Transactional outbox уведомлений модерации (Этап 5).

    Строка создаётся в той же транзакции, что и перевод поста в IN_REVIEW;
    отправку в Telegram выполняет отдельный воркер строго после commit.
    Статусы: pending → sending → sent | failed | needs_review.
    """

    __tablename__ = "notification_outbox"
    __table_args__ = (
        Index("ix_notification_outbox_status", "status", "created_at"),
        Index("ix_notification_outbox_post", "post_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    post_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="CASCADE"), nullable=False
    )
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    can_approve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # pending | sending | sent | failed | needs_review
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =====================================================================
# Доработка публикаций (revision workflow)
# =====================================================================


class PostRevision(Base):
    """Запрос на доработку публикации (один раунд).

    open → addressed (версия доработана и отправлена на согласование)
         → cancelled (доработка не понадобилась: отмена/отклонение).
    """

    __tablename__ = "post_revisions"
    __table_args__ = (
        Index("ix_post_revisions_post", "post_id"),
        Index("ix_post_revisions_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    post_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="CASCADE"), nullable=False
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    comment: Mapped[str | None] = mapped_column(Text)
    # open | addressed | cancelled
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    addressed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    addressed_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="SET NULL")
    )

    post: Mapped[Post] = relationship(back_populates="revisions")


class RevisionReworkJob(Base, TimestampMixin):
    """Durable AI rework request for an exact revision and source version."""

    __tablename__ = "revision_rework_jobs"
    __table_args__ = (
        UniqueConstraint("revision_id", "version_id", name="uq_rework_revision_version"),
        Index("ix_rework_status_created", "status", "created_at"),
        Index("ix_rework_post", "post_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_revisions.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("post_versions.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    comment: Mapped[str | None] = mapped_column(Text)
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # queued | running | succeeded | failed | stale | disabled | rate_limited
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramRevisionUpdate(Base):
    """Deduplicate text updates within one bot account, in the same DB transaction."""

    __tablename__ = "telegram_revision_updates"
    bot_scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# =====================================================================
# Publishing Engine (Этап 9)
# =====================================================================


class PublishJob(Base, TimestampMixin):
    """Задача публикации конкретной версии в Telegram.

    Уникальность `(post_id, content_hash)` — ключевая защита от дублей:
    повторная публикация той же версии возвращает существующую задачу.
    """

    __tablename__ = "publish_jobs"
    __table_args__ = (
        UniqueConstraint("post_id", "content_hash", name="uq_publish_job_version"),
        Index("ix_publish_jobs_status", "status"),
        Index("ix_publish_jobs_post", "post_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approvals.id", ondelete="SET NULL")
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False
    )
    # Фактический адресат Telegram; NULL означает, что старый адресат неизвестен.
    telegram_target: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    # pending | sending | published | failed | needs_review
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    response: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =====================================================================
# Research Engine (Этап 5, §6.4)
# =====================================================================


class ResearchSource(Base, TimestampMixin):
    """Источник исследования: статья, отчёт, статистика, исследование.

    §6.4: храним URL, автора/организацию, дату публикации и дату обращения,
    краткое содержание, тезисы, тип источника, степень доверия и темы.
    """

    __tablename__ = "research_sources"
    __table_args__ = (
        Index("ix_research_sources_type_trust", "source_type", "trust_level"),
        UniqueConstraint("url", name="uq_research_sources_url"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    author: Mapped[str | None] = mapped_column(String(255))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Дата обращения (§6.4). Ставится сервисом в момент сохранения.
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    # Основные тезисы источника
    key_points: Mapped[list | None] = mapped_column(JSONB)
    # study | report | statistics | article | news | interview | book | other
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="article")
    # Степень доверия 1..5
    trust_level: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    # Связанные темы
    topics: Mapped[list | None] = mapped_column(JSONB)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    claims: Mapped[list[ResearchClaim]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )


class ResearchClaim(Base, TimestampMixin):
    """Утверждение, извлечённое из источника.

    Тип обязателен: FACT / INTERPRETATION / FORECAST / OPINION (§6.4).
    Может быть прикреплено к публикации (§6.4: «прикрепить результаты
    исследования к конкретной публикации»).
    """

    __tablename__ = "research_claims"
    __table_args__ = (
        Index("ix_research_claims_post", "post_id"),
        Index("ix_research_claims_type", "claim_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("research_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL")
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # FACT | INTERPRETATION | FORECAST | OPINION
    claim_type: Mapped[str] = mapped_column(String(16), nullable=False, default="FACT")
    # Ручная сверка владельцем
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)

    source: Mapped[ResearchSource] = relationship(back_populates="claims")


# =====================================================================
# Управление моделями (Этап 5, §10)
# =====================================================================


class ModelConfig(Base, TimestampMixin):
    """Настройка провайдера и модели под конкретное назначение (§10).

    Назначения (`purpose`) разделяют модели по типу задачи:
    primary | text | research | classification | embeddings | vision | fact_check.
    Внутри назначения конфиги упорядочены `priority` — это цепочка fallback:
    используется первый рабочий, остальные только при ошибке.
    """

    __tablename__ = "model_configs"
    __table_args__ = (
        UniqueConstraint("purpose", "priority", name="uq_model_configs_purpose_priority"),
        Index("ix_model_configs_purpose_enabled", "purpose", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    # openai | anthropic | gemini | openrouter | hermes | custom
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(512))
    # Ключ хранится только в зашифрованном виде (Fernet, ключ из SECRET_KEY).
    # Наружу отдаётся лишь api_key_hint (последние 4 символа).
    api_key_ciphertext: Mapped[str | None] = mapped_column(Text)
    api_key_hint: Mapped[str | None] = mapped_column(String(16))
    # Назначение модели (§10): primary | text | research | ...
    purpose: Mapped[str] = mapped_column(String(32), nullable=False, default="primary")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=2000)
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.7)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    # Стоимость для учёта затрат (§10), если провайдер её публикует
    input_cost_per_1k: Mapped[float | None] = mapped_column(Numeric(10, 6))
    output_cost_per_1k: Mapped[float | None] = mapped_column(Numeric(10, 6))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class ModelCall(Base):
    """Журнал вызовов моделей (§10): токены, задержка, стоимость, ошибки.

    Запись неизменяема и создаётся обёрткой над LLM-адаптером. Ошибка
    записи не должна ломать сам вызов модели, поэтому журнал ведётся
    в отдельной транзакции.
    """

    __tablename__ = "model_calls"
    __table_args__ = (
        Index("ix_model_calls_created_at", "created_at"),
        Index("ix_model_calls_purpose", "purpose"),
        Index("ix_model_calls_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    model_config_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_configs.id", ondelete="SET NULL")
    )
    # Назначение (§10): text | research | classification | embeddings | ...
    purpose: Mapped[str] = mapped_column(String(32), nullable=False, default="unspecified")
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(128))
    # chat | embed | vision
    operation: Mapped[str] = mapped_column(String(16), nullable=False, default="chat")
    # ok | error
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    total_tokens: Mapped[int | None] = mapped_column(Integer)
    input_cost: Mapped[float | None] = mapped_column(Numeric(12, 6))
    output_cost: Mapped[float | None] = mapped_column(Numeric(12, 6))
    total_cost: Mapped[float | None] = mapped_column(Numeric(12, 6))
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AppSetting(Base):
    """Настройка, редактируемая из UI (§9): key/value, секреты шифруются.

    Хранит только то, что нельзя отнести к конкретной сущности: настройки
    провайдеров изображений. Ключи LLM живут в `model_configs`.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    is_secret: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ContentPlanItem(Base, TimestampMixin):
    """Пункт контент-плана (§6.2): что и когда планируется опубликовать.

    Пропорции считаются по рубрикам: цель (`rubrics.content_share_percent`),
    план (эти пункты) и факт (опубликованные за период посты).
    """

    __tablename__ = "content_plan_items"
    __table_args__ = (
        Index("ix_content_plan_channel_date", "channel_id", "planned_date"),
        Index("ix_content_plan_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False
    )
    planned_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    rubric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rubrics.id", ondelete="SET NULL"), nullable=True
    )
    segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audience_segments.id", ondelete="SET NULL"), nullable=True
    )
    # planned | in_progress | done | cancelled
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="planned")
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text)
