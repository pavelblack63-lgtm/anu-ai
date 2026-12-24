"""Fact checks are version-bound, fail-closed and never auto-passed by AI."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import Channel
from app.schemas.posts import FactCheckRequest
from app.services.auth import create_owner, create_user
from app.services.fact_checks import FactCheckService
from app.services.posts import PostService, PostStateError, PublishBlocked
from app.services.research import ResearchService


@pytest.fixture(autouse=True)
def require_fact_check(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "fact_check_required", True)
    monkeypatch.setattr(settings, "telegram_publish_channel", "@factchecktest")


async def _draft(session):
    channel = Channel(telegram_id=987654, title="Synthetic", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    posts = PostService(session)
    post, version = await posts.create(channel_id=channel.id, title="Совет", content="Пример")
    await posts.submit(post.id)
    return owner, post, version


def _no_facts(version):
    return FactCheckRequest(
        expected_version_id=version.id, status="passed",
        notes="Личный совет, проверяемых утверждений нет", no_factual_claims=True,
    )


async def test_fact_check_blocks_unreviewed_and_known_issue(db_session, monkeypatch):
    owner, post, version = await _draft(db_session)
    posts = PostService(db_session)
    checks = FactCheckService(db_session)
    with pytest.raises(PublishBlocked, match="не прошла"):
        await posts.approve(post.id, owner)
    await checks.record(
        post.id,
        FactCheckRequest(expected_version_id=version.id, status="blocked", notes="Ошибка в фактах"),
        owner,
    )
    monkeypatch.setattr(get_settings(), "fact_check_required", False)
    with pytest.raises(PublishBlocked, match="заблокировала"):
        await posts.approve(post.id, owner)
    assert await posts.active_approval(post.id) is None


async def test_manual_pass_is_bound_to_exact_version_and_invalidates_on_edit(db_session):
    owner, post, original = await _draft(db_session)
    service, checks = PostService(db_session), FactCheckService(db_session)
    await checks.record(post.id, _no_facts(original), owner)
    await service.approve(post.id, owner)
    assert (await service.publish_check(post.id))[0]
    _, new = await service.update_content(post.id, content="Другой текст")
    await service.submit(post.id)
    assert new.fact_check_status is None
    with pytest.raises(PostStateError, match="Версия изменилась"):
        await checks.record(post.id, _no_facts(original), owner)
    with pytest.raises(PublishBlocked, match="не прошла"):
        await service.approve(post.id, owner)


async def test_research_evidence_must_be_verified_and_stale_sources_block_publish(db_session):
    owner, post, version = await _draft(db_session)
    research = ResearchService(db_session)
    source = await research.create_source(
        title="Synthetic report", url="https://research.test-domain.dev/report",
        summary="Synthetic evidence.", source_type="report", trust_level=4,
    )
    claim = await research.add_claim(
        source.id, text="Это проверяемый факт", post_id=post.id, claim_type="FACT",
    )
    checks, posts = FactCheckService(db_session), PostService(db_session)
    payload = FactCheckRequest(
        expected_version_id=version.id, status="passed", notes="Сверен источник",
    )
    with pytest.raises(PostStateError, match="прикреплённые факты"):
        await checks.record(post.id, payload, owner)
    await research.verify_claim(claim.id, owner)
    await checks.record(post.id, payload, owner)
    await posts.approve(post.id, owner)
    assert (await posts.publish_check(post.id))[0]
    await research.update_source(source.id, summary="Revised synthetic evidence.")
    allowed, reason = await posts.publish_check(post.id)
    assert not allowed and "Источники" in reason


async def test_ai_positive_is_not_manual_pass_and_negative_blocks(db_session):
    owner, post, version = await _draft(db_session)
    service, checks = PostService(db_session), FactCheckService(db_session)
    runner = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(
        data={"status": "approved", "findings": [], "verdict": "Пример"},
    )))
    result = await checks.advise(post.id, version.id, owner, runner)
    assert result.fact_check_advice["status"] == "approved"
    assert result.fact_check_status is None
    with pytest.raises(PublishBlocked, match="не прошла"):
        await service.approve(post.id, owner)
    runner.run.return_value = SimpleNamespace(data={
        "status": "needs_revision", "findings": [
            {"claim": "Недоказанный факт", "status": "unconfirmed", "reason": "Нет источника"}
        ], "verdict": "Ручная проверка",
    })
    result = await checks.advise(post.id, version.id, owner, runner)
    assert result.fact_check_status == "blocked"
    with pytest.raises(PublishBlocked, match="заблокировала"):
        await service.approve(post.id, owner)


async def test_api_fact_check_viewer_cannot_pass(db_session, api_client):
    owner, post, version = await _draft(db_session)
    viewer = await create_user(
        db_session, email="viewer@example.com", display_name="Viewer", password="secret123",
        role_codes=["VIEWER"],
    )
    await db_session.commit()
    settings = get_settings()

    def auth(user):
        token, _ = create_access_token(
            user.id, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm,
            expires_minutes=30,
        )
        return {"Authorization": f"Bearer {token}"}

    url = f"/api/v1/posts/{post.id}/fact-check"
    data = _no_facts(version).model_dump(mode="json")
    response = await api_client.post(url, json=data, headers=auth(viewer))
    assert response.status_code == 403
    response = await api_client.post(url, json=data, headers=auth(owner))
    assert response.status_code == 200, response.text
    assert response.json()["fact_check_status"] == "passed"
