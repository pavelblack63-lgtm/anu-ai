"""Настройки медиа-провайдеров, редактируемые из UI (§9, §12).

Значения лежат в таблице `app_settings` (key/value). Секреты шифруются тем же
ключом Fernet, что и API-ключи моделей, и наружу отдаются только подсказкой
вида `…1234`. Порядок разрешения: БД → `.env` → ничего (честный 503).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import AppSetting
from app.services.model_configs import ModelConfigError, ModelConfigService

# Поддержанные провайдеры поиска изображений (контракт подтверждён документацией)
IMAGE_SEARCH_PROVIDERS: dict[str, str] = {"pexels": "Pexels"}

KEY_SEARCH_PROVIDER = "image_search.provider"
KEY_SEARCH_API_KEY = "image_search.api_key"
KEY_GEN_PROVIDER = "image_gen.provider"
KEY_GEN_BASE_URL = "image_gen.base_url"
KEY_GEN_MODEL = "image_gen.model"
KEY_GEN_API_KEY = "image_gen.api_key"

KEY_TG_BOT_TOKEN = "telegram.bot_token"
KEY_TG_OWNER_ID = "telegram.owner_user_id"
KEY_TG_DASHBOARD_URL = "telegram.dashboard_url"
KEY_TG_BOT_USERNAME = "telegram.bot_username"
KEY_PUB_TOKEN = "publishing.token"
KEY_PUB_CHANNEL = "publishing.channel"

SECRET_KEYS = frozenset({KEY_SEARCH_API_KEY, KEY_GEN_API_KEY, KEY_TG_BOT_TOKEN, KEY_PUB_TOKEN})
ALLOWED_KEYS = frozenset(
    {
        KEY_SEARCH_PROVIDER,
        KEY_SEARCH_API_KEY,
        KEY_GEN_PROVIDER,
        KEY_GEN_BASE_URL,
        KEY_GEN_MODEL,
        KEY_GEN_API_KEY,
        KEY_TG_BOT_TOKEN,
        KEY_TG_OWNER_ID,
        KEY_TG_DASHBOARD_URL,
        KEY_TG_BOT_USERNAME,
        KEY_PUB_TOKEN,
        KEY_PUB_CHANNEL,
    }
)


def _hint(value: str | None) -> str | None:
    """Хвост секрета для отображения: …1234."""
    if not value:
        return None
    return f"…{value[-4:]}" if len(value) >= 8 else "…"


def _validate_bot_token(token: str) -> str:
    token = token.strip()
    if ":" not in token or not token.split(":", 1)[0].isdigit():
        raise AppSettingsError("Токен бота: ожидается формат 123456789:AA…")
    if len(token) < 20:
        raise AppSettingsError("Токен бота слишком короткий — скопируйте его из @BotFather")
    return token


def normalize_publish_target(value: str) -> str:
    """@username, числовой id (-100…) или ссылка t.me."""
    value = value.strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if value.startswith(prefix):
            value = "@" + value[len(prefix) :]
            break
    if value.startswith("@"):
        if len(value) < 5:
            raise AppSettingsError("Канал: @username короче 4 символов")
        return value.lower()
    if value.removeprefix("-").isascii() and value.removeprefix("-").isdigit():
        return str(int(value))
    raise AppSettingsError("Канал: укажите @username или числовой id (например -1001234567890)")


class AppSettingsError(ValueError):
    """Некорректные настройки провайдера."""


@dataclass
class ImageSearchSettings:
    provider: str | None = None
    api_key: str | None = None
    api_key_hint: str | None = None
    source: str = "none"

    @property
    def configured(self) -> bool:
        return bool(self.provider and self.api_key)


@dataclass
class TelegramSettings:
    bot_token: str | None = None
    bot_token_hint: str | None = None
    bot_username: str | None = None
    owner_user_id: int | None = None
    dashboard_url: str | None = None
    source: str = "none"

    @property
    def configured(self) -> bool:
        return bool(self.bot_token)

    @property
    def owner_configured(self) -> bool:
        return self.owner_user_id is not None


@dataclass
class PublishingSettings:
    token: str | None = None
    token_hint: str | None = None
    channel: str | None = None
    source: str = "none"
    enabled: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.token and self.channel)

    @property
    def ready(self) -> bool:
        """Единый runtime-признак: флаг включён и заданы токен и канал."""
        return bool(self.enabled and self.token and self.channel)


@dataclass
class ImageGenerationSettings:
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    api_key_hint: str | None = None
    source: str = "none"
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)


class AppSettingsService:
    """Чтение и запись настроек провайдеров изображений."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- низкий уровень --------------------------------------------------

    async def _raw(self, key: str) -> str | None:
        row = await self.session.get(AppSetting, key)
        return row.value if row is not None else None

    async def get_value(self, key: str) -> str | None:
        """Значение с расшифровкой секретов."""
        if key not in ALLOWED_KEYS:
            raise AppSettingsError(f"Неизвестный ключ настроек: {key}")
        raw = await self._raw(key)
        if raw is None:
            return None
        if key in SECRET_KEYS:
            try:
                return ModelConfigService.decrypt_key(raw)
            except ModelConfigError:
                return None
        return raw

    async def set_value(self, key: str, value: str | None) -> None:
        """Сохраняет (или удаляет при пустом значении) настройку."""
        if key not in ALLOWED_KEYS:
            raise AppSettingsError(f"Неизвестный ключ настроек: {key}")
        row = await self.session.get(AppSetting, key)
        if value is None or value == "":
            if row is not None:
                await self.session.delete(row)
                await self.session.flush()
            return

        stored = value
        if key in SECRET_KEYS:
            try:
                stored, _hint = ModelConfigService.encrypt_key(value)
            except ModelConfigError as exc:
                raise AppSettingsError(str(exc)) from exc
        if row is None:
            self.session.add(AppSetting(key=key, value=stored, is_secret=key in SECRET_KEYS))
        else:
            row.value = stored
            row.is_secret = key in SECRET_KEYS
        await self.session.flush()

    # --- разрешение настроек --------------------------------------------

    async def image_search(self) -> ImageSearchSettings:
        """Настройки поиска: БД → .env."""
        settings = get_settings()
        provider = await self.get_value(KEY_SEARCH_PROVIDER)
        api_key = await self.get_value(KEY_SEARCH_API_KEY)
        source = "database" if provider or api_key else "none"

        if not provider and settings.image_search_provider:
            provider = settings.image_search_provider
            source = "env"
        if not api_key and settings.image_search_api_key:
            api_key = settings.image_search_api_key
            source = "env" if source == "none" else source

        hint = f"…{api_key[-4:]}" if api_key and len(api_key) >= 8 else ("…" if api_key else None)
        return ImageSearchSettings(
            provider=provider or None,
            api_key=api_key or None,
            api_key_hint=hint,
            source=source if (provider or api_key) else "none",
        )

    async def image_generation(self) -> ImageGenerationSettings:
        """Настройки генерации: БД → .env (image_generation_* → anymodel_*)."""
        settings = get_settings()
        provider = await self.get_value(KEY_GEN_PROVIDER)
        base_url = await self.get_value(KEY_GEN_BASE_URL)
        model = await self.get_value(KEY_GEN_MODEL)
        api_key = await self.get_value(KEY_GEN_API_KEY)
        source = "database" if (provider or base_url or model or api_key) else "none"

        if not base_url and not model and not api_key:
            if settings.image_generation_base_url and settings.image_generation_api_key:
                base_url = settings.image_generation_base_url
                api_key = settings.image_generation_api_key
                model = settings.anymodel_image_model or model
                provider = settings.image_generation_provider or "anymodel"
                source = "env"
            elif settings.anymodel_api_key and settings.anymodel_image_model:
                base_url = settings.anymodel_base_url
                api_key = settings.anymodel_api_key
                model = settings.anymodel_image_model
                provider = "anymodel"
                source = "env"

        hint = f"…{api_key[-4:]}" if api_key and len(api_key) >= 8 else ("…" if api_key else None)
        return ImageGenerationSettings(
            provider=provider or ("anymodel" if base_url and model else None),
            base_url=base_url or None,
            model=model or None,
            api_key=api_key or None,
            api_key_hint=hint,
            source=source if (base_url or model or api_key) else "none",
        )

    # --- запись ----------------------------------------------------------

    async def save_image_search(self, *, provider: str, api_key: str | None) -> None:
        provider = (provider or "").strip().lower()
        if provider not in IMAGE_SEARCH_PROVIDERS:
            raise AppSettingsError(
                "Поддержанные провайдеры поиска: " + ", ".join(sorted(IMAGE_SEARCH_PROVIDERS))
            )
        await self.set_value(KEY_SEARCH_PROVIDER, provider)
        if api_key is not None:
            await self.set_value(KEY_SEARCH_API_KEY, api_key.strip())

    async def save_image_generation(
        self, *, base_url: str, model: str, api_key: str | None
    ) -> None:
        base_url = (base_url or "").strip()
        model = (model or "").strip()
        if not base_url.startswith(("http://", "https://")):
            raise AppSettingsError("base_url должен начинаться с http:// или https://")
        if not model:
            raise AppSettingsError("Не задана модель генерации изображений")
        await self.set_value(KEY_GEN_PROVIDER, "anymodel")
        await self.set_value(KEY_GEN_BASE_URL, base_url)
        await self.set_value(KEY_GEN_MODEL, model)
        if api_key is not None:
            await self.set_value(KEY_GEN_API_KEY, api_key.strip())

    async def telegram(self) -> TelegramSettings:
        """Бот согласования: БД → .env, поле за полем."""
        settings = get_settings()
        token = await self.get_value(KEY_TG_BOT_TOKEN)
        owner_raw = await self.get_value(KEY_TG_OWNER_ID)
        dashboard = await self.get_value(KEY_TG_DASHBOARD_URL)
        bot_username = await self.get_value(KEY_TG_BOT_USERNAME)
        source = "database" if (token or owner_raw or dashboard or bot_username) else "none"

        if not token and settings.telegram_bot_token:
            token = settings.telegram_bot_token
            source = "env" if source == "none" else source
        if owner_raw is None and settings.telegram_owner_user_id is not None:
            owner_raw = str(settings.telegram_owner_user_id)
            source = "env" if source == "none" else source
        if not dashboard and settings.telegram_dashboard_url:
            dashboard = settings.telegram_dashboard_url
        if not bot_username and settings.telegram_bot_username:
            bot_username = settings.telegram_bot_username

        owner_id: int | None = None
        if owner_raw not in (None, ""):
            try:
                owner_id = int(owner_raw)
            except ValueError:
                owner_id = None

        return TelegramSettings(
            bot_token=token or None,
            bot_token_hint=_hint(token),
            bot_username=bot_username or None,
            owner_user_id=owner_id,
            dashboard_url=dashboard or None,
            source=source,
        )

    async def publishing_target(self) -> str | None:
        """Канонический адресат, без чтения или расшифровки токена."""
        channel = await self.get_value(KEY_PUB_CHANNEL) or get_settings().telegram_publish_channel
        return normalize_publish_target(channel) if channel else None

    async def publishing(self) -> PublishingSettings:
        """Публикация в канал: БД → .env, поле за полем."""
        settings = get_settings()
        token = await self.get_value(KEY_PUB_TOKEN)
        channel = await self.get_value(KEY_PUB_CHANNEL)
        source = "database" if (token or channel) else "none"

        if not token and settings.telegram_publish_token:
            token = settings.telegram_publish_token
            source = "env" if source == "none" else source
        if not channel and settings.telegram_publish_channel:
            channel = settings.telegram_publish_channel
            source = "env" if source == "none" else source

        return PublishingSettings(
            token=token or None,
            token_hint=_hint(token),
            channel=channel or None,
            source=source,
            enabled=bool(settings.publishing_enabled),
        )

    async def save_telegram(
        self,
        *,
        bot_token: str | None = None,
        owner_user_id: int | None = None,
        dashboard_url: str | None = None,
        bot_username: str | None = None,
    ) -> None:
        """None — не менять поле; пустая строка — удалить настройку."""
        if bot_token is not None:
            value = bot_token.strip()
            await self.set_value(KEY_TG_BOT_TOKEN, _validate_bot_token(value) if value else None)
        if owner_user_id is not None:
            await self.set_value(KEY_TG_OWNER_ID, str(owner_user_id) if owner_user_id > 0 else None)
        if dashboard_url is not None:
            value = dashboard_url.strip()
            if value and not value.startswith(("http://", "https://")):
                raise AppSettingsError("Dashboard URL должен начинаться с http:// или https://")
            await self.set_value(KEY_TG_DASHBOARD_URL, value or None)
        if bot_username is not None:
            value = bot_username.strip().lstrip("@")
            await self.set_value(KEY_TG_BOT_USERNAME, value or None)

    async def save_publishing(
        self, *, token: str | None = None, channel: str | None = None
    ) -> None:
        """None — не менять поле; пустая строка — удалить настройку."""
        if token is not None:
            value = token.strip()
            await self.set_value(KEY_PUB_TOKEN, _validate_bot_token(value) if value else None)
        if channel is not None:
            value = channel.strip()
            await self.set_value(
                KEY_PUB_CHANNEL, normalize_publish_target(value) if value else None
            )

    async def clear(self, keys: list[str]) -> None:
        for key in keys:
            await self.set_value(key, None)


async def list_rows(session: AsyncSession) -> list[AppSetting]:
    """Все строки настроек (для диагностики; секреты остаются шифротекстом)."""
    result = await session.execute(select(AppSetting).order_by(AppSetting.key))
    return list(result.scalars())
