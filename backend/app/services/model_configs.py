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
        """Ключ конфига или ключ из окружения (второе — с пометкой)."""
        if config.api_key_ciphertext:
            return self.decrypt_key(config.api_key_ciphertext), False
        settings = get_settings()
        env_key = settings.anymodel_api_key or settings.llm_api_key
        return (env_key or None), bool(env_key)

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

        resolved_base = base_url or PROVIDERS[provider]["base_url"]
        if provider in {"custom", "hermes"} and not resolved_base:
            raise ModelConfigError(f"Для провайдера {provider} обязателен base_url")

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
        settings = get_settings()
        try:
            text = await self.resolve_chain("text")
            embeddings = await self.resolve_chain("embeddings")
            text_config = text.chain[0] if text.chain else None
            embed_config = embeddings.chain[0] if embeddings.chain else None
            primary = text_config or embed_config
            if primary:
                key = (self.decrypt_key(primary.api_key_ciphertext)
                       if primary.api_key_ciphertext
                       else (settings.llm_api_key or settings.anymodel_api_key))
                model = text_config.model if text_config else primary.model
                if primary.base_url and key and model:
                    return "database", model
        except ModelConfigError:
            # Runtime get_llm_adapter_current также переходит на ENV.
            pass
        if settings.anymodel_api_key:
            base, key = settings.anymodel_base_url, settings.anymodel_api_key
            model = settings.anymodel_text_model or settings.llm_model_text
        else:
            base, key, model = settings.llm_base_url, settings.llm_api_key, settings.llm_model_text
        return ("env", model) if base and key and model else (None, None)

    async def resolve_chain(self, purpose: str) -> ResolvedModel:
        """Цепочка моделей для назначения: БД → окружение → пусто."""
        if purpose not in PURPOSES:
            raise ModelConfigError(f"Неизвестное назначение: {purpose}")

        configs: list[ModelConfig] = []
        if self.session is not None:
            configs = await self.list_configs(purpose=purpose, enabled=True)

        if configs:
            return ResolvedModel(
                purpose=purpose,
                source="database",
                model=configs[0].model,
                base_url=configs[0].base_url,
                has_key=bool(configs[0].api_key_ciphertext)
                or bool(get_settings().anymodel_api_key or get_settings().llm_api_key),
                chain=configs,
            )

        settings = get_settings()
        env_model = getattr(settings, _ENV_MODEL_FIELDS[purpose], "") or ""
        if not env_model and purpose in {"primary", "text"}:
            env_model = settings.llm_model_text
        base_url = settings.anymodel_base_url or settings.llm_base_url
        has_key = bool(settings.anymodel_api_key or settings.llm_api_key)
        if env_model and base_url:
            return ResolvedModel(
                purpose=purpose,
                source="env",
                model=env_model,
                base_url=base_url,
                has_key=has_key,
                chain=[],
            )
        return ResolvedModel(
            purpose=purpose, source="none", model=None, base_url=None, has_key=False, chain=[]
        )

    # --- Проверка соединения --------------------------------------------

    async def test_connection(self, config: ModelConfig) -> dict:
        """Реальный запрос к провайдеру: список моделей по ключу конфига."""
        api_key, uses_env = self._resolve_key(config)
        if not api_key:
            return {
                "ok": False,
                "status_code": None,
                "latency_ms": 0,
                "detail": "Нет API-ключа: ни в конфиге, ни в окружении",
                "uses_env_key": False,
            }

        api_kind = PROVIDERS[config.provider]["api"]
        base = (config.base_url or "").rstrip("/")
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
            "detail": f"HTTP {response.status_code}: {response.text[:200]}",
            "uses_env_key": uses_env,
        }
