"""Управление моделями и провайдерами (§10).

Что делает модуль:

  * хранит конфиги провайдеров/моделей в БД (`model_configs`);
  * назначает модель на тип задачи (`purpose`): primary, text, research,
    classification, embeddings, vision, fact_check;
  * строит цепочку fallback по `priority` внутри назначения;
  * шифрует API-ключи (Fernet, ключ выводится из SECRET_KEY) и никогда
    не отдаёт их наружу — только `api_key_hint`;
  * проверяет соединение с провайдером реальным HTTP-запросом;
  * если в БД нет конфига для назначения — берёт значение из `.env`
    (`LLM_*_MODEL`), то есть работает и до настройки через UI.

Политика §10 «не отправлять один и тот же контекст в несколько дорогих
моделей»: `resolve_chain` возвращает упорядоченный список, но потребитель
обязан использовать только первый успешный — остальные являются fallback
на случай ошибки, а не параллельными вызовами.
"""

from __future__ import annotations

import base64
import hashlib
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import ModelConfig

PROVIDERS: dict[str, dict[str, str | None]] = {
    # provider → базовый URL по умолчанию и тип API
    "openai": {"base_url": "https://api.openai.com/v1", "api": "openai"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "api": "openai"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "api": "anthropic"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta", "api": "gemini"},
    "hermes": {"base_url": None, "api": "openai"},
    "custom": {"base_url": None, "api": "openai"},
}

PURPOSES: dict[str, str] = {
    "primary": "Основная модель для общих запросов",
    "text": "Генерация текста публикаций",
    "research": "Исследование и работа с источниками",
    "classification": "Классификация и разметка",
    "embeddings": "Эмбеддинги для RAG",
    "vision": "Работа с изображениями",
    "fact_check": "Проверка фактов",
}

# Переменные окружения как запасной источник для каждого назначения
_ENV_MODEL_FIELDS: dict[str, str] = {
    "primary": "llm_primary_model",
    "text": "llm_generation_model",
    "research": "llm_research_model",
    "classification": "llm_classification_model",
    "embeddings": "llm_embeddings_model",
    "vision": "llm_vision_model",
    "fact_check": "llm_fact_check_model",
}


class ModelConfigError(ValueError):
    """Ошибка конфигурации модели."""


class ModelConfigNotFound(ModelConfigError):
    """Конфиг не найден."""


@dataclass(frozen=True)
class ResolvedModel:
    """Результат разрешения назначения."""

    purpose: str
    source: str  # database | env | none
    model: str | None
    base_url: str | None
    has_key: bool
    chain: list[ModelConfig]


def _endpoint(value: str | None) -> str:
    """Нормализуем только завершающий слэш; путь также часть доверенного endpoint."""
    raw = (value or "").strip().rstrip("/")
    try:
        parts = urlsplit(raw)
        if (
            parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment
        ):
            return ""
        # Некорректный порт тоже делает URL непригодным.
        _ = parts.port
    except ValueError:
        return ""
    return raw


def env_llm_configuration(purpose: str) -> tuple[str, str, str]:
    """Модель и целостная пара endpoint/key из одного семейства настроек."""
    settings = get_settings()
    model = getattr(settings, _ENV_MODEL_FIELDS[purpose], "") or ""
    if purpose in {"primary", "text"}:
        model = settings.llm_model_text or model
    elif purpose == "embeddings":
        model = settings.llm_model_embedding or model
    if settings.anymodel_api_key:
        if purpose in {"primary", "text"}:
            model = settings.anymodel_text_model or model
        elif purpose == "embeddings":
            model = settings.anymodel_embedding_model or model
        return _endpoint(settings.anymodel_base_url), settings.anymodel_api_key, model
    return _endpoint(settings.llm_base_url), settings.llm_api_key, model


def _fernet() -> Fernet:
    """Ключ шифрования выводится из SECRET_KEY (HKDF-подобно, через SHA-256)."""
    settings = get_settings()
    if not settings.secret_key:
        raise ModelConfigError(
            "SECRET_KEY не задан: сохранение API-ключей через UI запрещено. "
            "Задайте SECRET_KEY в .env или используйте ключи из окружения."
        )
    digest = hashlib.sha256(f"manu.model_config|{settings.secret_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class ModelConfigService:
    """CRUD конфигов и разрешение моделей по назначению."""

    def __init__(self, session: AsyncSession | None = None) -> None:
        self.session = session

    # --- Шифрование ключей ---------------------------------------------

    @staticmethod
    def encrypt_key(api_key: str) -> tuple[str, str]:
        """Возвращает (ciphertext, hint). Ключ в открытом виде не сохраняется."""
        token = _fernet().encrypt(api_key.encode()).decode()
        hint = f"…{api_key[-4:]}" if len(api_key) >= 8 else "…"
        return token, hint

    @staticmethod
    def decrypt_key(ciphertext: str) -> str:
        try:
            return _fernet().decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:  # SECRET_KEY сменился
            raise ModelConfigError(
                "Не удалось расшифровать API-ключ: SECRET_KEY изменился"
            ) from exc

    def _resolve_key(self, config: ModelConfig) -> tuple[str | None, bool]:
        """Никогда не переносим ключ ENV на отличный endpoint/тип провайдера."""
        base = _endpoint(config.base_url)
        if not base:
            return None, False
        if config.api_key_ciphertext:
            return self.decrypt_key(config.api_key_ciphertext), False

        provider = PROVIDERS[config.provider]
        # ENV-адаптер использует только OpenAI-compatible протокол.
        # Для известных провайдеров не интерпретируем чужой endpoint как их собственный.
        if provider["api"] != "openai":
            return None, False
        default = provider["base_url"]
        if default and base != _endpoint(default):
            return None, False

        settings = get_settings()
        pairs = (
            (settings.anymodel_base_url, settings.anymodel_api_key),
            (settings.llm_base_url, settings.llm_api_key),
        )
        for env_url, key in pairs:
            if key and base == _endpoint(env_url):
                return key, True
        return None, False

    def has_usable_key(self, config: ModelConfig) -> bool:
        try:
            return bool(self._resolve_key(config)[0])
        except ModelConfigError:
            return False

    # --- CRUD -----------------------------------------------------------

    async def create_config(
        self,
        *,
        name: str,
        provider: str,
        model: str,
        purpose: str = "primary",
        base_url: str | None = None,
        api_key: str | None = None,
        priority: int = 1,
        enabled: bool = True,
        max_tokens: int = 2000,
        temperature: float = 0.7,
        timeout_seconds: int = 60,
        input_cost_per_1k: float | None = None,
        output_cost_per_1k: float | None = None,
        notes: str | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> ModelConfig:
        if self.session is None:  # pragma: no cover - защита от неверного использования
            raise ModelConfigError("Сервис создан без сессии БД")
        self._validate(provider, purpose, priority)

        resolved_base = _endpoint(base_url or PROVIDERS[provider]["base_url"])
        if not resolved_base:
            raise ModelConfigError("Требуется корректный HTTP(S) base_url без учётных данных")

        ciphertext = hint = None
        if api_key:
            ciphertext, hint = self.encrypt_key(api_key)

        config = ModelConfig(
            name=name.strip(),
            provider=provider,
            model=model.strip(),
            base_url=resolved_base,
            api_key_ciphertext=ciphertext,
            api_key_hint=hint,
            purpose=purpose,
            priority=priority,
            enabled=enabled,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            input_cost_per_1k=input_cost_per_1k,
            output_cost_per_1k=output_cost_per_1k,
            notes=notes,
            created_by_id=created_by_id,
        )
        self.session.add(config)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ModelConfigError(
                "Конфликт конфигов: имя должно быть уникальным, "
                "а priority — уникальным внутри назначения"
            ) from exc
        return config

    @staticmethod
    def _validate(provider: str, purpose: str, priority: int) -> None:
        if provider not in PROVIDERS:
            raise ModelConfigError(
                f"Неизвестный провайдер: {provider}. Допустимо: {', '.join(sorted(PROVIDERS))}"
            )
        if purpose not in PURPOSES:
            raise ModelConfigError(
                f"Неизвестное назначение: {purpose}. Допустимо: {', '.join(sorted(PURPOSES))}"
            )
        if not 1 <= priority <= 10:
            raise ModelConfigError("Приоритет должен быть от 1 до 10")

    async def get_config(self, config_id: uuid.UUID) -> ModelConfig:
        if self.session is None:  # pragma: no cover
            raise ModelConfigError("Сервис создан без сессии БД")
        config = await self.session.scalar(select(ModelConfig).where(ModelConfig.id == config_id))
        if config is None:
            raise ModelConfigNotFound(f"Конфиг {config_id} не найден")
        return config

    async def list_configs(
        self, *, purpose: str | None = None, enabled: bool | None = None
    ) -> list[ModelConfig]:
        if self.session is None:  # pragma: no cover
            raise ModelConfigError("Сервис создан без сессии БД")
        stmt = select(ModelConfig)
        if purpose:
            stmt = stmt.where(ModelConfig.purpose == purpose)
        if enabled is not None:
            stmt = stmt.where(ModelConfig.enabled.is_(enabled))
        stmt = stmt.order_by(ModelConfig.purpose, ModelConfig.priority)
        return list((await self.session.scalars(stmt)).all())

    async def update_config(self, config_id: uuid.UUID, **fields) -> ModelConfig:
        if self.session is None:  # pragma: no cover
            raise ModelConfigError("Сервис создан без сессии БД")
        config = await self.get_config(config_id)

        provider = fields.get("provider") or config.provider
        purpose = fields.get("purpose") or config.purpose
        priority = fields.get("priority") or config.priority
        self._validate(provider, purpose, priority)

        api_key = fields.pop("api_key", None)
        new_base = fields.get("base_url")
        if new_base is not None:
            normalized = _endpoint(new_base)
            if not normalized:
                raise ModelConfigError("Требуется корректный HTTP(S) base_url без учётных данных")
            fields["base_url"] = normalized
        else:
            normalized = _endpoint(config.base_url)
        if (
            config.api_key_ciphertext
            and (normalized != _endpoint(config.base_url) or provider != config.provider)
            and not api_key
        ):
            raise ModelConfigError(
                "При изменении провайдера или base_url укажите новый API-ключ"
            )
        if api_key:
            config.api_key_ciphertext, config.api_key_hint = self.encrypt_key(api_key)

        for field, value in fields.items():
            if value is not None and hasattr(config, field):
                setattr(config, field, value)

        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ModelConfigError(
                "Конфликт конфигов: имя должно быть уникальным, "
                "а priority — уникальным внутри назначения"
            ) from exc
        return config

    async def delete_config(self, config_id: uuid.UUID) -> None:
        if self.session is None:  # pragma: no cover
            raise ModelConfigError("Сервис создан без сессии БД")
        config = await self.get_config(config_id)
        await self.session.delete(config)
        await self.session.flush()

    # --- Разрешение по назначению ---------------------------------------

    async def text_configuration(self) -> tuple[str | None, str | None]:
        """Конфигурация текстового runtime без сетевого запроса и раскрытия ключа."""
        resolved = await self.resolve_chain("text")
        if resolved.has_key and resolved.model and resolved.base_url:
            return resolved.source, resolved.model
        return None, None

    async def resolve_chain(self, purpose: str) -> ResolvedModel:
        """Цепочка моделей для назначения: БД → окружение → пусто."""
        if purpose not in PURPOSES:
            raise ModelConfigError(f"Неизвестное назначение: {purpose}")

        configs: list[ModelConfig] = []
        if self.session is not None:
            configs = await self.list_configs(purpose=purpose, enabled=True)

        if configs:
            primary = configs[0]
            supported = (
                purpose not in {"text", "embeddings"}
                or PROVIDERS[primary.provider]["api"] == "openai"
            )
            return ResolvedModel(
                purpose=purpose,
                source="database",
                model=primary.model,
                base_url=_endpoint(primary.base_url) or None,
                has_key=supported and self.has_usable_key(primary),
                chain=configs,
            )

        base_url, key, model = env_llm_configuration(purpose)
        if model and base_url:
            return ResolvedModel(
                purpose=purpose,
                source="env",
                model=model,
                base_url=base_url,
                has_key=bool(key),
                chain=[],
            )
        return ResolvedModel(
            purpose=purpose, source="none", model=None, base_url=None, has_key=False, chain=[]
        )

    # --- Проверка соединения --------------------------------------------

    async def test_connection(self, config: ModelConfig) -> dict:
        """Реальный запрос к провайдеру: список моделей по ключу конфига."""
        if (
            config.purpose in {"text", "embeddings"}
            and PROVIDERS[config.provider]["api"] != "openai"
        ):
            return {
                "ok": False,
                "status_code": None,
                "latency_ms": 0,
                "detail": "Для text/embeddings требуется OpenAI-compatible endpoint",
                "uses_env_key": False,
            }
        try:
            api_key, uses_env = self._resolve_key(config)
        except ModelConfigError:
            api_key, uses_env = None, False
        if not api_key:
            return {
                "ok": False,
                "status_code": None,
                "latency_ms": 0,
                "detail": "Нет API-ключа для этого endpoint или ключ недоступен",
                "uses_env_key": False,
            }

        api_kind = PROVIDERS[config.provider]["api"]
        base = _endpoint(config.base_url)
        headers: dict[str, str] = {}
        params: dict[str, str] = {}
        if api_kind == "anthropic":
            url = f"{base}/models"
            headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        elif api_kind == "gemini":
            url = f"{base}/models"
            params = {"key": api_key}
        else:
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {api_key}"}

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
                response = await client.get(url, headers=headers, params=params)
        except httpx.HTTPError as exc:
            return {
                "ok": False,
                "status_code": None,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "detail": f"Сеть/таймаут: {type(exc).__name__}",
                "uses_env_key": uses_env,
            }

        latency = int((time.perf_counter() - started) * 1000)
        if response.status_code in {200, 201}:
            return {
                "ok": True,
                "status_code": response.status_code,
                "latency_ms": latency,
                "detail": f"Провайдер ответил за {latency} мс",
                "uses_env_key": uses_env,
            }
        return {
            "ok": False,
            "status_code": response.status_code,
            "latency_ms": latency,
            "detail": f"HTTP {response.status_code} от провайдера",
            "uses_env_key": uses_env,
        }
