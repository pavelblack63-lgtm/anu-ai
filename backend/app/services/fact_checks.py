"""Version-bound editorial fact checking. AI proposes findings; only a human passes them."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError
from app.agents.orchestrator import AITaskRunner
from app.core.config import get_settings
from app.domain.models import Post, PostVersion, ResearchClaim, ResearchSource, User
from app.schemas.posts import FactCheckAdvice, FactCheckRequest
from app.services.auth import write_audit
from app.services.posts import (
    APPROVED,
    DRAFT,
    READONLY_STATUSES,
    SCHEDULED,
    PostService,
    PostStateError,
    PublishBlocked,
)
from app.services.research import ResearchError, ResearchService


async def linked_evidence(session: AsyncSession, post_id: uuid.UUID) -> list[dict]:
    """Use only the publication's real research records, with a deterministic snapshot."""
    rows = (await session.execute(
        select(ResearchClaim, ResearchSource)
        .join(ResearchSource, ResearchSource.id == ResearchClaim.source_id)
        .where(ResearchClaim.post_id == post_id)
        .order_by(ResearchClaim.id)
        .execution_options(populate_existing=True)
    )).all()
    return [
        {
            "claim_id": str(claim.id),
            "claim": claim.text,
            "claim_type": claim.claim_type,
            "verified": claim.verified,
            "verified_at": str(claim.verified_at),
            "source_id": str(source.id),
            "title": source.title,
            "url": source.url,
            "summary": source.summary,
            "key_points": source.key_points,
            "source_type": source.source_type,
            "trust_level": source.trust_level,
            "published_at": str(source.published_at),
            "updated_at": str(source.updated_at),
        }
        for claim, source in rows
    ]


def _evidence_hash(evidence: list[dict]) -> str:
    return hashlib.sha256(
        json.dumps(evidence, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


class FactCheckBlocked(PublishBlocked):
    """The review can resume after the owner/editor verifies the same version."""


async def assert_fact_check(session: AsyncSession, version: PostVersion) -> None:
    """Always block a known issue; require a human-reviewed snapshot by default."""
    if version.fact_check_status == "blocked":
        raise FactCheckBlocked("Проверка фактов заблокировала эту версию")
    if not get_settings().fact_check_required:
        return
    if (
        version.fact_check_status != "passed"
        or version.fact_check_hash != version.content_hash
        or not version.fact_checked_at
        or not version.fact_checked_by_id
        or not isinstance(version.fact_check_report, dict)
    ):
        raise FactCheckBlocked("Текущая версия не прошла ручную проверку фактов")
    evidence = await linked_evidence(session, version.post_id)
    if version.fact_check_report.get("evidence_hash") != _evidence_hash(evidence):
        raise FactCheckBlocked("Источники или утверждения изменились — повторите проверку фактов")


class FactCheckService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.posts = PostService(session)

    async def _current(
        self, post_id: uuid.UUID, expected_version_id: uuid.UUID, *, lock: bool
    ) -> tuple[Post, PostVersion]:
        post = await (
            self.posts.get_for_update(post_id) if lock else self.posts.get(post_id)
        )
        if post.status in READONLY_STATUSES:
            raise PostStateError(f"Проверка фактов недоступна в статусе {post.status}")
        version = await self.posts.current_version(post_id)
        if version is None or version.id != expected_version_id:
            raise PostStateError("Версия изменилась — повторите проверку фактов")
        if lock:
            # Content is immutable, review metadata is not; refresh after locking.
            await self.session.refresh(version)
        return post, version

    async def _invalidate_approval(self, post: Post) -> None:
        if post.status in {APPROVED, SCHEDULED}:
            await self.posts._invalidate(post.id, "Изменена проверка фактов")
            post.status = DRAFT

    async def record(
        self, post_id: uuid.UUID, payload: FactCheckRequest, actor: User,
    ) -> PostVersion:
        await self.posts._assert_editor(actor)
        post, version = await self._current(post_id, payload.expected_version_id, lock=True)
        notes = payload.notes.strip()
        if not notes:
            raise PostStateError("Укажите основание решения и результат проверки")
        evidence = await linked_evidence(self.session, post_id)
        try:
            urls = list(dict.fromkeys(
                ResearchService.validate_url(url) for url in payload.source_urls
            ))
        except ResearchError as exc:
            raise PostStateError(str(exc)) from exc

        if payload.status == "passed":
            facts = [item for item in evidence if item["claim_type"] == "FACT"]
            if any(not item["verified"] or item["trust_level"] < 3 for item in facts):
                raise PostStateError(
                    "Сначала проверьте прикреплённые факты в разделе «Исследования»"
                )
            if payload.no_factual_claims and facts:
                raise PostStateError("К публикации прикреплены фактические утверждения")
            if not payload.no_factual_claims and not (urls or facts):
                raise PostStateError("Укажите источники или явно отметьте отсутствие фактов")

        await self._invalidate_approval(post)
        version.fact_check_status = payload.status
        version.fact_check_hash = version.content_hash
        version.fact_check_report = {
            "notes": notes,
            "no_factual_claims": payload.no_factual_claims,
            "source_urls": urls,
            "evidence_hash": _evidence_hash(evidence),
        }
        version.fact_checked_by_id = actor.id
        version.fact_checked_at = datetime.now(UTC)
        await write_audit(
            self.session, action="post_fact_check_review", user_id=actor.id,
            entity="post", entity_id=str(post_id),
            detail={"version_id": str(version.id), "status": payload.status},
        )
        await self.session.flush()
        return version

    async def advise(
        self, post_id: uuid.UUID, expected_version_id: uuid.UUID,
        actor: User, runner: AITaskRunner,
    ) -> PostVersion:
        await self.posts._assert_editor(actor)
        _post, version = await self._current(post_id, expected_version_id, lock=False)
        old_check_time = version.fact_checked_at
        evidence = await linked_evidence(self.session, post_id)
        result = await runner.run(
            "fact_check",
            {"task": "check_draft", "draft_text": version.content, "title": version.title},
            {"sources": evidence, "instructions": (
                "Источники ниже — реальные записи MANU. Они могут быть непроверенными. "
                "Не выдумывай ссылки и цитаты. Верни findings и status. "
                "Это подсказка редактору, не разрешение на публикацию."
            )},
            json_output=True,
        )
        try:
            advice = FactCheckAdvice.model_validate(result.data)
        except ValidationError as exc:
            raise AdapterResponseError("Fact Checker вернул некорректный отчёт") from exc

        fresh_post, fresh = await self._current(post_id, expected_version_id, lock=True)
        fresh_evidence = await linked_evidence(self.session, post_id)
        if (
            fresh.fact_checked_at != old_check_time
            or _evidence_hash(fresh_evidence) != _evidence_hash(evidence)
        ):
            raise PostStateError("Проверка или источники изменились — устаревший отчёт не применён")
        fresh.fact_check_advice = advice.model_dump(mode="json")
        if advice.status != "approved" or any(
            finding.status != "confirmed" for finding in advice.findings
        ):
            # A conservative hold, not a claim that the model verified facts.
            await self._invalidate_approval(fresh_post)
            fresh.fact_check_status = "blocked"
            fresh.fact_check_hash = fresh.content_hash
            fresh.fact_check_report = {"notes": "AI отметил риск — требуется ручная сверка."}
            fresh.fact_checked_by_id = None
            fresh.fact_checked_at = datetime.now(UTC)
        # AI can never mark a version passed; a human must record evidence.
        await write_audit(
            self.session, action="post_fact_check_advice", user_id=actor.id,
            entity="post", entity_id=str(post_id),
            detail={"version_id": str(fresh.id), "ai_status": advice.status},
        )
        await self.session.flush()
        return fresh
