"""Research Engine: источники и утверждения (§6.4).

Правила модуля (§6.4, §19.4–§19.7):

  - каждый источник хранит URL, автора, даты, тип, степень доверия и тезисы;
  - утверждение всегда ссылается на источник (без источника — не сохраняется);
  - утверждения о спросе, продажах, марже, прибыльности и статистике требуют
    источника типа `statistics` / `report` / `study` со степенью доверия ≥ 4;
  - `FACT` требует источника со степенью доверия ≥ 3;
  - ссылки-заглушки (example.com и подобные) запрещены — это выдуманные ссылки;
  - утверждения можно прикреплять к публикации и снимать привязку.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Post, ResearchClaim, ResearchSource, User
from app.services.auth import write_audit

SOURCE_TYPES = frozenset(
    {"study", "report", "statistics", "article", "news", "interview", "book", "other"}
)
CLAIM_TYPES = frozenset({"FACT", "INTERPRETATION", "FORECAST", "OPINION"})

# Минимальная степень доверия для утверждений разных типов
MIN_TRUST_FACT = 3
MIN_TRUST_METRICS = 4
# Источники, которые могут подтверждать числовые рыночные утверждения
EVIDENCE_SOURCE_TYPES = frozenset({"statistics", "report", "study"})

# Признаки утверждений о рынке/финансах (§6.4: требуют проверяемых источников)
_METRIC_MARKERS = (
    "спрос",
    "продаж",
    "маржа",
    "маржинал",
    "прибыл",
    "выручк",
    "себестоим",
    "статист",
    "доля рынка",
    "оборот",
    "retail sales",
    "growth",
)
_NUMBER_RE = re.compile(r"\d")
_PLACEHOLDER_HOSTS = frozenset({"example.com", "example.org", "example.net", "test.local"})


class ResearchError(ValueError):
    """Нарушение правил модуля исследования."""


class SourceNotFound(ResearchError):
    """Источник не найден."""


class ClaimNotFound(ResearchError):
    """Утверждение не найдено."""


class ResearchPostNotFound(ResearchError):
    """Публикация, к которой прикрепляют исследование, не найдена."""


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class ResearchService:
    """CRUD источников и утверждений, привязка к публикациям."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Проверки -------------------------------------------------------

    @staticmethod
    def validate_url(url: str) -> str:
        """URL должен быть рабочим http(s)-адресом, без домов-заглушек."""
        url = (url or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ResearchError("Ссылка должна начинаться с http:// или https://")
        host = (parsed.hostname or "").lower()
        if not host or "." not in host:
            raise ResearchError("Ссылка должна содержать полный домен источника")
        if host in _PLACEHOLDER_HOSTS or host.endswith(".example"):
            raise ResearchError(
                "Ссылки-заглушки запрещены: укажите реальный источник (§6.4)"
            )
        return url

    @staticmethod
    def _validate_source_type(source_type: str) -> str:
        if source_type not in SOURCE_TYPES:
            raise ResearchError(
                f"Неизвестный тип источника: {source_type}. "
                f"Допустимо: {', '.join(sorted(SOURCE_TYPES))}"
            )
        return source_type

    @staticmethod
    def _validate_claim_type(claim_type: str) -> str:
        if claim_type not in CLAIM_TYPES:
            raise ResearchError(
                f"Неизвестный тип утверждения: {claim_type}. "
                f"Допустимо: {', '.join(sorted(CLAIM_TYPES))}"
            )
        return claim_type

    @staticmethod
    def _is_metric_claim(text: str) -> bool:
        lowered = text.lower()
        return any(marker in lowered for marker in _METRIC_MARKERS) and bool(
            _NUMBER_RE.search(text)
        )

    def _validate_claim_against_source(
        self, source: ResearchSource, text: str, claim_type: str
    ) -> None:
        """Проверяет, что источник действительно может подтверждать утверждение."""
        if claim_type == "FACT":
            if source.trust_level < MIN_TRUST_FACT:
                raise ResearchError(
                    "Утверждение FACT требует источника со степенью доверия "
                    f"не ниже {MIN_TRUST_FACT} (у источника {source.trust_level})"
                )
            if self._is_metric_claim(text):
                if source.source_type not in EVIDENCE_SOURCE_TYPES:
                    raise ResearchError(
                        "Числовые утверждения о спросе/продажах/марже требуют "
                        "источника типа statistics, report или study (§6.4)"
                    )
                if source.trust_level < MIN_TRUST_METRICS:
                    raise ResearchError(
                        "Рыночные показатели требуют источника со степенью доверия "
                        f"не ниже {MIN_TRUST_METRICS} (у источника {source.trust_level})"
                    )

    # --- Источники ------------------------------------------------------

    async def create_source(
        self,
        *,
        title: str,
        url: str,
        summary: str,
        source_type: str = "article",
        trust_level: int = 3,
        author: str | None = None,
        published_at: datetime | None = None,
        key_points: list[str] | None = None,
        topics: list[str] | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> ResearchSource:
        url = self.validate_url(url)
        self._validate_source_type(source_type)
        if not 1 <= trust_level <= 5:
            raise ResearchError("Степень доверия должна быть от 1 до 5")
        if not (summary or "").strip():
            raise ResearchError("Краткое содержание источника обязательно")

        existing = await self.session.scalar(
            select(ResearchSource).where(ResearchSource.url == url)
        )
        if existing is not None:
            raise ResearchError(f"Источник с этим URL уже есть (id={existing.id})")

        source = ResearchSource(
            title=title.strip(),
            url=url,
            summary=summary.strip(),
            source_type=source_type,
            trust_level=trust_level,
            author=(author or None),
            published_at=_utc(published_at),
            accessed_at=datetime.now(UTC),
            key_points=key_points,
            topics=topics,
            created_by_id=created_by_id,
        )
        self.session.add(source)
        await self.session.flush()
        return source

    async def get_source(self, source_id: uuid.UUID) -> ResearchSource:
        source = await self.session.scalar(
            select(ResearchSource).where(ResearchSource.id == source_id)
        )
        if source is None:
            raise SourceNotFound(f"Источник {source_id} не найден")
        return source

    async def list_sources(
        self,
        *,
        q: str | None = None,
        source_type: str | None = None,
        min_trust: int | None = None,
        topic: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ResearchSource]:
        stmt = select(ResearchSource)
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                ResearchSource.title.ilike(pattern) | ResearchSource.summary.ilike(pattern)
            )
        if source_type:
            stmt = stmt.where(ResearchSource.source_type == source_type)
        if min_trust is not None:
            stmt = stmt.where(ResearchSource.trust_level >= min_trust)
        if topic:
            stmt = stmt.where(ResearchSource.topics.contains([topic]))
        stmt = stmt.order_by(ResearchSource.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.scalars(stmt)).all())

    async def update_source(self, source_id: uuid.UUID, **fields) -> ResearchSource:
        source = await self.get_source(source_id)
        if fields.get("url"):
            fields["url"] = self.validate_url(fields["url"])
        if fields.get("source_type"):
            self._validate_source_type(fields["source_type"])
        trust = fields.get("trust_level")
        if trust is not None and not 1 <= trust <= 5:
            raise ResearchError("Степень доверия должна быть от 1 до 5")
        if "published_at" in fields:
            fields["published_at"] = _utc(fields["published_at"])
        for key, value in fields.items():
            if value is not None and hasattr(source, key):
                setattr(source, key, value)
        await self.session.flush()
        return source

    async def delete_source(self, source_id: uuid.UUID) -> None:
        source = await self.get_source(source_id)
        await self.session.delete(source)
        await self.session.flush()

    # --- Утверждения ----------------------------------------------------

    async def add_claim(
        self,
        source_id: uuid.UUID,
        *,
        text: str,
        claim_type: str = "FACT",
        post_id: uuid.UUID | None = None,
        notes: str | None = None,
    ) -> ResearchClaim:
        source = await self.get_source(source_id)
        claim_type = self._validate_claim_type(claim_type)
        text = (text or "").strip()
        if len(text) < 5:
            raise ResearchError("Утверждение слишком короткое")
        self._validate_claim_against_source(source, text, claim_type)
        if post_id is not None:
            await self._assert_post_exists(post_id)

        claim = ResearchClaim(
            source_id=source.id,
            post_id=post_id,
            text=text,
            claim_type=claim_type,
            notes=notes,
            verified=False,
        )
        self.session.add(claim)
        await self.session.flush()
        return claim

    async def get_claim(self, claim_id: uuid.UUID) -> ResearchClaim:
        claim = await self.session.scalar(select(ResearchClaim).where(ResearchClaim.id == claim_id))
        if claim is None:
            raise ClaimNotFound(f"Утверждение {claim_id} не найдено")
        return claim

    async def list_claims(
        self,
        *,
        source_id: uuid.UUID | None = None,
        post_id: uuid.UUID | None = None,
        claim_type: str | None = None,
        verified: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ResearchClaim]:
        stmt = select(ResearchClaim)
        if source_id is not None:
            stmt = stmt.where(ResearchClaim.source_id == source_id)
        if post_id is not None:
            stmt = stmt.where(ResearchClaim.post_id == post_id)
        if claim_type:
            stmt = stmt.where(ResearchClaim.claim_type == claim_type)
        if verified is not None:
            stmt = stmt.where(ResearchClaim.verified.is_(verified))
        stmt = stmt.order_by(ResearchClaim.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.scalars(stmt)).all())

    async def update_claim(self, claim_id: uuid.UUID, **fields) -> ResearchClaim:
        claim = await self.get_claim(claim_id)
        new_text = fields.get("text") or claim.text
        new_type = fields.get("claim_type") or claim.claim_type
        new_type = self._validate_claim_type(new_type)
        source = await self.get_source(claim.source_id)
        self._validate_claim_against_source(source, new_text, new_type)

        if fields.get("text"):
            claim.text = fields["text"].strip()
        claim.claim_type = new_type
        if "notes" in fields:
            claim.notes = fields["notes"]
        # Изменение текста или типа сбрасывает ручную проверку
        if claim.verified and (fields.get("text") or fields.get("claim_type")):
            claim.verified = False
            claim.verified_by_id = None
            claim.verified_at = None
        await self.session.flush()
        return claim

    async def delete_claim(self, claim_id: uuid.UUID) -> None:
        claim = await self.get_claim(claim_id)
        await self.session.delete(claim)
        await self.session.flush()

    async def attach_claim(self, claim_id: uuid.UUID, post_id: uuid.UUID) -> ResearchClaim:
        claim = await self.get_claim(claim_id)
        await self._assert_post_exists(post_id)
        claim.post_id = post_id
        await self.session.flush()
        return claim

    async def detach_claim(self, claim_id: uuid.UUID) -> ResearchClaim:
        claim = await self.get_claim(claim_id)
        claim.post_id = None
        await self.session.flush()
        return claim

    async def verify_claim(self, claim_id: uuid.UUID, actor: User) -> ResearchClaim:
        """Ручная сверка утверждения владельцем (§6.4 + §6.10 по духу)."""
        claim = await self.get_claim(claim_id)
        claim.verified = True
        claim.verified_by_id = actor.id
        claim.verified_at = datetime.now(UTC)
        await write_audit(
            self.session,
            action="research.claim.verify",
            user_id=actor.id,
            entity="research_claim",
            entity_id=str(claim.id),
            detail={"claim_type": claim.claim_type, "source_id": str(claim.source_id)},
        )
        await self.session.flush()
        return claim

    # --- Сводка по публикации -------------------------------------------

    async def post_research(self, post_id: uuid.UUID) -> dict:
        await self._assert_post_exists(post_id)
        claims = await self.list_claims(post_id=post_id, limit=200)
        by_type: dict[str, int] = {}
        for claim in claims:
            by_type[claim.claim_type] = by_type.get(claim.claim_type, 0) + 1
        sources = {}
        for claim in claims:
            source = await self.get_source(claim.source_id)
            sources[source.id] = source
        return {
            "post_id": post_id,
            "claims": claims,
            "total": len(claims),
            "by_type": by_type,
            "unverified": sum(1 for claim in claims if not claim.verified),
            "sources": list(sources.values()),
        }

    async def count_sources(self) -> int:
        return int(await self.session.scalar(select(func.count()).select_from(ResearchSource)) or 0)

    async def _assert_post_exists(self, post_id: uuid.UUID) -> None:
        exists = await self.session.scalar(select(Post.id).where(Post.id == post_id))
        if exists is None:
            raise ResearchPostNotFound(f"Публикация {post_id} не найдена")
