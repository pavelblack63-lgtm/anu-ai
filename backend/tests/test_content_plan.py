"""§6.2: контент-план и пропорции рубрик."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.domain.models import AudienceSegment, Channel, Rubric
from app.services.posts import PostService

API = "/api/v1/content-plan"


async def _channel(db_session) -> Channel:
    channel = Channel(telegram_id=1274099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()
    return channel


async def _rubric(db_session, *, name="Гардероб", slug="garderob", share=60.0) -> Rubric:
    rubric = Rubric(name=name, slug=slug, content_share_percent=share)
    db_session.add(rubric)
    await db_session.flush()
    return rubric


async def _segment(db_session) -> AudienceSegment:
    segment = AudienceSegment(code="B2C_STYLE", name="B2C Style")
    db_session.add(segment)
    await db_session.flush()
    return segment


async def _create(api_client, channel_id, **extra):
    body = {
        "channel_id": str(channel_id),
        "planned_date": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        "title": "Пункт плана",
    }
    body.update(extra)
    return await api_client.post(API, json=body)


async def test_plan_item_crud_flow(api_client, db_session) -> None:
    channel = await _channel(db_session)
    await db_session.commit()

    created = await _create(api_client, channel.id, description="Описание")
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["status"] == "planned"
    assert item["title"] == "Пункт плана"

    listed = await api_client.get(API, params={"channel_id": str(channel.id)})
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [item["id"]]

    patched = await api_client.patch(f"{API}/{item['id']}", json={"status": "done"})
    assert patched.status_code == 200
    assert patched.json()["status"] == "done"

    deleted = await api_client.delete(f"{API}/{item['id']}")
    assert deleted.status_code == 204
    again = await api_client.patch(f"{API}/{item['id']}", json={"status": "cancelled"})
    assert again.status_code == 404


async def test_create_validates_references(api_client, db_session) -> None:
    channel = await _channel(db_session)
    await db_session.commit()

    unknown_channel = await _create(api_client, "00000000-0000-0000-0000-000000000099")
    assert unknown_channel.status_code == 404

    unknown_rubric = await _create(
        api_client, channel.id, rubric_id="00000000-0000-0000-0000-000000000099"
    )
    assert unknown_rubric.status_code == 404
    assert "Рубрика" in unknown_rubric.json()["detail"]


async def test_invalid_status_rejected(api_client, db_session) -> None:
    channel = await _channel(db_session)
    await db_session.commit()
    item = (await _create(api_client, channel.id)).json()

    resp = await api_client.patch(f"{API}/{item['id']}", json={"status": "bogus"})

    assert resp.status_code == 422


async def test_list_date_filter(api_client, db_session) -> None:
    channel = await _channel(db_session)
    await db_session.commit()
    near = (await _create(api_client, channel.id, title="Скоро")).json()
    far = (
        await _create(
            api_client,
            channel.id,
            title="Позже",
            planned_date=(datetime.now(UTC) + timedelta(days=40)).isoformat(),
        )
    ).json()

    resp = await api_client.get(
        API,
        params={
            "channel_id": str(channel.id),
            "date_to": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
        },
    )

    ids = [row["id"] for row in resp.json()]
    assert near["id"] in ids
    assert far["id"] not in ids


async def test_proportions_compare_target_plan_and_published(api_client, db_session) -> None:
    channel = await _channel(db_session)
    segment = await _segment(db_session)
    rubric_a = await _rubric(db_session, name="Гардероб", slug="garderob", share=60.0)
    rubric_b = await _rubric(db_session, name="Тренды", slug="trendy", share=40.0)
    await db_session.commit()

    for rubric in (rubric_a, rubric_a, rubric_b):
        resp = await _create(api_client, channel.id, rubric_id=str(rubric.id))
        assert resp.status_code == 201, resp.text

    # Опубликованный пост только по рубрике A
    post, _ = await PostService(db_session).create(
        channel_id=channel.id,
        title="Пост",
        content="Текст",
        rubric_id=rubric_a.id,
        segment_id=segment.id,
    )
    post.status = "PUBLISHED"
    await db_session.commit()

    resp = await api_client.get(API + "/proportions", params={"channel_id": str(channel.id)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["planned_total"] == 3
    assert body["published_total"] == 1

    rows = {row["rubric_id"]: row for row in body["rows"]}
    row_a = rows[str(rubric_a.id)]
    row_b = rows[str(rubric_b.id)]
    assert row_a["target_percent"] == 60.0
    assert row_a["planned"] == 2
    assert row_a["planned_percent"] == 66.7
    assert row_a["published"] == 1
    assert row_a["published_percent"] == 100.0
    assert row_b["planned"] == 1
    assert row_b["planned_percent"] == 33.3
    assert row_b["published"] == 0
