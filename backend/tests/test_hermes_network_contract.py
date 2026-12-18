"""Сетевой контракт Hermes ⇄ MANU: адреса согласованы, наружу не опубликованы."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    not (REPO / "docker-compose.yml").exists(),
    reason="docker-compose.yml доступен только вне контейнера backend",
)


def _compose() -> dict:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))


def test_manu_services_reach_hermes_via_host_gateway_alias() -> None:
    services = _compose()["services"]
    for name in ("backend", "worker"):
        svc = services[name]
        assert "host.docker.internal:host-gateway" in (svc.get("extra_hosts") or [])
        assert svc["environment"]["HERMES_BASE_URL"] == "http://host.docker.internal:8642/p/manu"


def test_manu_does_not_join_hermes_network_or_host_network() -> None:
    services = _compose()["services"]
    for name in ("backend", "worker"):
        svc = services[name]
        assert svc.get("network_mode") != "host"
        assert svc.get("networks") == ["manu_internal"]
        for port in svc.get("ports") or []:
            assert "8642" not in str(port)


def test_hermes_api_not_published_publicly_anywhere() -> None:
    for compose_path in (
        REPO / "docker-compose.yml",
        REPO / "infra/docker/docker-compose.hermes.yml",
    ):
        if not compose_path.exists():
            continue
        data = yaml.safe_load(compose_path.read_text(encoding="utf-8")) or {}
        for name, svc in (data.get("services") or {}).items():
            for port in svc.get("ports") or []:
                assert "8642" not in str(port) or str(port).startswith("172.17.0.1:"), (
                    f"{compose_path.name}:{name} публикует Hermes API не только на docker0: {port}"
                )


def test_hermes_compose_binds_inside_container_and_publishes_on_docker0() -> None:
    data = yaml.safe_load(
        (REPO / "infra/docker/docker-compose.hermes.yml").read_text(encoding="utf-8")
    )
    hermes = data["services"]["hermes"]
    assert hermes["environment"]["API_SERVER_HOST"] == "0.0.0.0"
    assert "172.17.0.1:8642:8642" in (hermes.get("ports") or [])


def test_publish_token_not_used_in_hermes_path() -> None:
    for rel in ("app/agents/orchestrator.py", "app/adapters/hermes/http_adapter.py"):
        text = (REPO / "backend" / rel).read_text(encoding="utf-8")
        assert "telegram_publish_token" not in text
