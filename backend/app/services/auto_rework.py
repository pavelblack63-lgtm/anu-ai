"""Durable, bounded queue for automatic and explicit AI revisions.

Callers enqueue within their existing transaction; the worker performs AI
only after commit. A crashed worker never silently regenerates a response:
abandoned attempts become failed and can be retried explicitly.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.domain.models import RevisionReworkJob, User
from app.services.ai_runtime import build_orchestrator
from app.services.posts import REVISION, PostService, PostStateError
from app.services.revisions import RevisionReworkService, ReworkInProgress

logger = logging.getLogger(__name__)
# Per job, shorter than the Celery wrapper timeout. Recovery also skips locked
# rows so a slow but healthy worker cannot be displaced.
REWORK_TIMEOUT_SECONDS = 240
ABANDONED_SECONDS = 600


async def latest_rework_job(
    session: AsyncSession, post_id: uuid.UUID, *, revision_id: uuid.UUID | None = None
) -> RevisionReworkJob | None:
    stmt = select(RevisionReworkJob).where(RevisionReworkJob.post_id == post_id)
    if revision_id is not None:
        stmt = stmt.where(RevisionReworkJob.revision_id == revision_id)
    return await session.scalar(
        stmt.order_by(RevisionReworkJob.created_at.desc(), RevisionReworkJob.id.desc()).limit(1)
        .execution_options(populate_existing=True)
    )


async def enqueue_rework(
    session: AsyncSession, post_id: uuid.UUID, actor: User, *, automatic: bool
) -> tuple[RevisionReworkJob, int]:
    """Lock the parent, snapshot current revision/version, enqueue or return existing job.

    Return retry-after seconds if rate limited. The caller still commits the
    revision and its status; a failed/disabled job can be retried manually.
    """
    from app.api.rate_limit import check_ai_rate_limit

    posts = PostService(session)
    post = await posts.get_for_update(post_id)
    revision = await posts.open_revision(post_id)
    version = await posts.current_version(post_id)
    if post.status != REVISION or revision is None or version is None:
        raise PostStateError("Нет открытого запроса на доработку")
    job = await session.scalar(
        select(RevisionReworkJob)
        .where(
            RevisionReworkJob.revision_id == revision.id,
            RevisionReworkJob.version_id == version.id,
        )
        .execution_options(populate_existing=True)
    )
    # Do NOT lock an active job here, as the worker may hold it while waiting
    # for the post lock. Returning the same job does not start another AI call.
    if job is not None and job.status in {"queued", "running", "succeeded"}:
        return job, 0
    if job is None:
        job = RevisionReworkJob(
            post_id=post.id, revision_id=revision.id, version_id=version.id,
            actor_id=actor.id, comment=revision.comment, status="queued",
        )
        session.add(job)
    else:
        job.actor_id = actor.id
        job.comment = revision.comment
    job.automatic = automatic
    job.error = None
    job.started_at = None
    job.finished_at = None
    retry_after = 0
    if automatic and not get_settings().auto_rework_enabled:
        job.status = "disabled"
        job.error = "Автодоработка отключена; доступна ручная доработка"
    else:
        decision = await check_ai_rate_limit(f"user:{actor.id}")
        if decision.allowed:
            job.status = "queued"
        else:
            retry_after = max(decision.retry_after, 1)
            job.status = "rate_limited"
            job.error = "Лимит AI исчерпан; повторите позже"
    await session.flush()
    return job, retry_after


async def recover_abandoned_rework() -> int:
    cutoff = datetime.now(UTC) - timedelta(seconds=ABANDONED_SECONDS)
    async with get_session_factory()() as session:
        jobs = list((await session.scalars(
            select(RevisionReworkJob)
            .where(RevisionReworkJob.status == "running", RevisionReworkJob.started_at < cutoff)
            .with_for_update(skip_locked=True).limit(100)
        )).all())
        for job in jobs:
            job.status = "failed"
            job.error = "Предыдущая попытка прервана; повторите доработку вручную"
            job.finished_at = datetime.now(UTC)
        await session.commit()
        return len(jobs)


async def claim_rework_job() -> uuid.UUID | None:
    async with get_session_factory()() as session:
        job = await session.scalar(
            select(RevisionReworkJob).where(RevisionReworkJob.status == "queued")
            .order_by(RevisionReworkJob.created_at, RevisionReworkJob.id)
            .limit(1).with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.started_at = datetime.now(UTC)
        job_id = job.id
        await session.commit()
        return job_id


async def run_rework_job(job_id: uuid.UUID) -> str:
    """Perform one durably claimed job; success and new version commit together."""
    from app.services.ai_runtime import close_owned_orchestrator
    from app.services.auth import get_user_roles

    async with get_session_factory()() as session:
        job = await session.scalar(
            select(RevisionReworkJob).where(RevisionReworkJob.id == job_id).with_for_update()
        )
        if job is None or job.status != "running":
            return "skipped"
        if job.automatic and not get_settings().auto_rework_enabled:
            job.status = "disabled"
            job.error = "Автодоработка отключена; доступна ручная доработка"
            job.finished_at = datetime.now(UTC)
            await session.commit()
            return "disabled"
        orchestrator = None
        try:
            async with session.begin_nested():
                actor = await session.get(User, job.actor_id) if job.actor_id else None
                if (
                    actor is None or not actor.is_active
                    or not {"OWNER", "EDITOR"}.intersection(await get_user_roles(session, actor.id))
                ):
                    raise PostStateError("Автор запроса больше не имеет прав редактора")
                async with asyncio.timeout(REWORK_TIMEOUT_SECONDS):
                    orchestrator = await build_orchestrator(session)
                    await RevisionReworkService(session, orchestrator).rework(
                        job.post_id, actor, expected_revision_id=job.revision_id,
                        expected_version_id=job.version_id, expected_comment=job.comment,
                    )
        except ReworkInProgress:
            job.status = "queued"
            job.started_at = None
            job.attempts -= 1
        except PostStateError as exc:
            job.status = "stale"
            job.error = str(exc)
        except (AdapterError, TimeoutError) as exc:
            job.status = "failed"
            # Do not expose unexpected response bodies or provider credentials to users.
            job.error = (
                "Истёк таймаут AI" if isinstance(exc, TimeoutError)
                else "AI-провайдер не выполнил доработку; проверьте настройки и журнал"
            )
            logger.warning("revision job %s failed: %s", job_id, type(exc).__name__)
        except Exception as exc:
            job.status = "failed"
            job.error = "Внутренняя ошибка AI-доработки; повторите или проверьте журнал"
            logger.error("revision job %s failed: %s", job_id, type(exc).__name__)
        else:
            job.status = "succeeded"
            job.error = None
        finally:
            if orchestrator is not None:
                await close_owned_orchestrator(orchestrator)
        job.finished_at = None if job.status == "queued" else datetime.now(UTC)
        outcome = job.status
        await session.commit()
        return outcome


async def process_rework_queue() -> dict[str, int | str]:
    """One bounded job per beat sweep, safe with overlapping workers."""
    recovered = await recover_abandoned_rework()
    job_id = await claim_rework_job()
    return {
        "recovered": recovered,
        "outcome": await run_rework_job(job_id) if job_id is not None else "idle",
    }
