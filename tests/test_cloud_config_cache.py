"""The relay's public figures are cached for an hour: one boot waits on the relay, not every one."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from nanomuse.cloud import CloudClient
from nanomuse.config import Settings
from nanomuse.llm import MockLLM
from nanomuse.server import create_app
from nanomuse.server.service import MuseService

TOKEN = "quanti-secret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client_with_fake_relay(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, int]]]:
    settings.server.token = TOKEN
    calls = {"n": 0}

    async def fake_config(self: CloudClient) -> dict[str, object]:
        calls["n"] += 1
        return {"allowance": 123, "signup_open": True}

    monkeypatch.setattr(CloudClient, "config", fake_config)
    app = create_app(settings, MuseService(settings, llm=MockLLM([])))
    with TestClient(app) as client:
        yield client, calls


def test_cloud_config_is_fetched_once_and_served_from_cache(
    client_with_fake_relay: tuple[TestClient, dict[str, int]],
) -> None:
    client, calls = client_with_fake_relay
    first = client.get("/api/cloud/config", headers=AUTH)
    second = client.get("/api/cloud/config", headers=AUTH)
    assert first.status_code == 200
    assert first.json() == {"allowance": 123, "signup_open": True}
    assert second.status_code == 200
    assert second.json() == first.json()
    assert calls["n"] == 1
