"""Конфигурация MANU AI.

Секреты берутся только из окружения / .env. Никогда не хранятся в Git.
"""

import uuid
from datetime import date
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Общее ---
    app_name: str = "MANU AI"
    environment: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    # --- База данных ---
    database_url: str = "postgresql+asyncpg://postgres@/postgres?host=/tmp/manu-pgdata"

    # --- Очереди и фоновые задачи (ADR-003, §11) ---
    redis_url: str = "redis://127.0.0.1:6379/0"
    # Пусто → используется redis_url
    celery_broker_url: str = ""
    celery_result_backend: str = ""
    # Период свипа запланированных публикаций, сек (§6.12)
    publish_sweep_interval: int = 60
    # Период доставки transactional outbox уведомлений модерации, сек
    notification_outbox_interval: int = 30
    # Автослот при одобрении: пост без времени получает ближайший свободный
    # слот из сетки (локальное время канала) и уходит в SCHEDULED.
    auto_schedule_enabled: bool = True
    auto_schedule_slots: str = "10:00,13:00,16:00,19:00"
    auto_schedule_timezone: str = "Europe/Moscow"
    auto_schedule_min_lead_minutes: int = 30
    # Любой запрос на доработку сразу запускает AI-переписывание (без кнопки)
    auto_rework_enabled: bool = True

    @field_validator("auto_schedule_timezone")
    @classmethod
    def _valid_auto_schedule_timezone(cls, value: str) -> str:
        value = (value or "").strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"AUTO_SCHEDULE_TIMEZONE: неизвестная таймзона {value!r}") from exc
        return value

    @field_validator("auto_schedule_slots")
    @classmethod
    def _valid_auto_schedule_slots(cls, value: str) -> str:
        slots: list[str] = []
        for raw in (value or "").split(","):
            item = raw.strip()
            if not item:
                continue
            try:
                hours, minutes = item.split(":")
                hour, minute = int(hours), int(minutes)
            except ValueError as exc:
                raise ValueError(f"AUTO_SCHEDULE_SLOTS: слот {item!r} не в формате HH:MM") from exc
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError(f"AUTO_SCHEDULE_SLOTS: слот {item!r} вне диапазона 00:00–23:59")
            slots.append(f"{hour:02d}:{minute:02d}")
        if not slots:
            raise ValueError("AUTO_SCHEDULE_SLOTS: список слотов пуст")
        return ",".join(slots)

    @field_validator("auto_schedule_min_lead_minutes")
    @classmethod
    def _valid_auto_schedule_lead(cls, value: int) -> int:
        if value < 0:
            raise ValueError("AUTO_SCHEDULE_MIN_LEAD_MINUTES: не может быть отрицательным")
        return value

    # --- Rate limiting (Этап 6) ---
    # Включён всегда; выключается только явно (для отладки/тестов).
    rate_limit_enabled: bool = True
    # Ошибки входа: попыток в минуту на IP клиента
    rate_limit_login_per_minute: int = 10
    # Дорогие AI-endpoints: запросов в минуту на пользователя (или IP без токена)
    rate_limit_ai_per_minute: int = 30
    # Доверенные reverse-proxy (CSV IP), от которых принимается X-Forwarded-For.
    # Пусто → заголовок игнорируется (клиент = прямой peer).
    rate_limit_trusted_proxies: str = ""

    # --- Telegram ---
    # ID канала @manustylist (из экспорта, docs/00-AUDIT.md §4.2)
    telegram_channel_id: int = 1224099327
    telegram_channel_username: str = "manustylist"
    telegram_owner_user_id: int | None = None  # критично для Этапа 8

    # --- Telegram Approval Bot (Этап 8) ---
    # Отдельный бот для согласования; НЕ токен публикации канала.
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_bot_enabled: bool = True
    telegram_review_require_photo: bool = False
    telegram_webhook_secret: str = ""
    telegram_webhook_url: str = ""
    telegram_dashboard_url: str = "http://localhost:5173"

    # --- Publishing Engine (Этап 9) ---
    # ОТДЕЛЬНЫЙ токен с правами публикации в канал. Не равен токену бота.
    telegram_publish_token: str = ""
    # Канал публикации: @username или числовой id
    telegram_publish_channel: str = ""
    publishing_enabled: bool = True

    # Отдельный публичный бот для участия. Пустой канал выключает расписание.
    giveaway_bot_token: str = ""
    giveaway_weekly_channel_id: uuid.UUID | None = None
    giveaway_interval_weeks: int = Field(default=3, ge=1)
    giveaway_cycle_start: date = date(2027, 1, 4)

    @field_validator("giveaway_cycle_start")
    @classmethod
    def _monday(cls, value: date) -> date:
        if value.weekday() != 0:
            raise ValueError("Начало цикла должно приходиться на понедельник")
        return value

    @field_validator("giveaway_weekly_channel_id", mode="before")
    @classmethod
    def _optional_giveaway_channel(cls, value: Any) -> Any:
        return None if value == "" else value

    codex_socket: str = ""
    codex_task_timeout: int = 100

    # --- LLM fallback (ADR-006) ---
    # Независимый провайдер для прямых вызовов и эмбеддингов.
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model_text: str = ""
    llm_model_embedding: str = ""
    llm_timeout_seconds: int = 60
    llm_max_tokens: int = 2000
    llm_temperature: float = 0.7
    # JSON-объект с доп. полями тела /chat/completions (например,
    # {"thinking": {"type": "disabled"}} для reasoning-моделей DeepSeek).
    llm_extra_body: dict[str, Any] = {}

    # --- Модели по назначениям (§10) ---
    # Значения из .env действуют как значение по умолчанию, пока в БД
    # (model_configs) нет конфига для соответствующего назначения.
    llm_primary_model: str = ""
    llm_generation_model: str = ""
    llm_research_model: str = ""
    llm_classification_model: str = ""
    llm_embeddings_model: str = ""
    llm_vision_model: str = ""
    llm_fact_check_model: str = ""

    # Мастер-ключ для шифрования API-ключей провайдеров в БД (§10, §14).
    # Пусто → сохранение ключей через UI запрещено (только .env).
    secret_key: str = ""

    # Каталог промптов ролей (по умолчанию — <корень проекта>/prompts)
    prompts_dir: str = ""

    # --- Медиа / Image Engine (Этап 6) ---
    # Локальное хранилище медиатеки (по умолчанию <корень проекта>/data/media)
    media_root: str = ""
    # Каталог оригинального Telegram-экспорта для ингеста (photos/ и т.п.)
    media_export_root: str = ""
    media_max_file_bytes: int = 20 * 1024 * 1024
    # Разрешённые MIME (через запятую)
    media_allowed_mime: str = "image/jpeg,image/png,image/webp,image/gif"
    # Провайдеры изображений: пусто → 503 (честный отказ, без заглушек)
    image_search_provider: str = ""
    image_search_api_key: str = ""
    image_generation_provider: str = ""
    image_generation_api_key: str = ""
    image_generation_base_url: str = ""

    # --- AnyModel (OpenAI-совместимый шлюз: текст, эмбеддинги, изображения) ---
    anymodel_api_key: str = ""
    anymodel_base_url: str = "https://anymodel.org/v1"
    anymodel_text_model: str = ""
    anymodel_embedding_model: str = ""
    anymodel_image_model: str = ""

    # --- Импорт ---
    import_max_file_bytes: int = 50 * 1024 * 1024
    # Путь к result.json по умолчанию; пусто → вычисляется относительно корня проекта
    import_source_path: str = ""

    # --- Лимиты ---
    page_size_default: int = 50
    page_size_max: int = 200

    # --- Auth / RBAC (Этап 2) ---
    # В production обязательно AUTH_REQUIRED=true и JWT_SECRET из окружения
    auth_required: bool = False
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Для CLI-скрипта создания владельца (не хранятся в Git)
    owner_email: str = ""
    owner_password: str = ""
    owner_display_name: str = "MANU Owner"
    owner_telegram_id: int | None = None


@lru_cache
def get_settings() -> Settings:
    """Синглтон настроек."""
    return Settings()
