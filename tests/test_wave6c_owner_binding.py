"""Wave 6C regression tests: server-derived owner binding on /api/quanti/* routes.

Guards the audit P1s: client-supplied owner_id must never be trusted, voice
sessions must be owner-bound, and the owner helpers must be reachable from the
module-level route installer (previously closures inside create_app -> NameError
-> HTTP 500 on every /api/quanti/* owner route).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import HTTPException as FastAPIHTTPException
from fastapi.testclient import TestClient

from nanomuse.config import Settings
from nanomuse.llm import MockLLM
from nanomuse.server import api as server_api
from nanomuse.server import create_app
from nanomuse.server.service import MuseService

TOKEN = "quanti-secret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def quanti_client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings.server.token = TOKEN
    monkeypatch.delenv("QUANTI_OWNER_ID", raising=False)
    app = create_app(settings, MuseService(settings, llm=MockLLM([])))
    with TestClient(app) as client:
        yield client


def test_derived_owner_helpers_are_module_level() -> None:
    assert server_api._derived_owner_id() == "local-owner"
    assert server_api._assert_owner_matches(None) == "local-owner"
    assert server_api._assert_owner_matches("local-owner") == "local-owner"
    with pytest.raises(FastAPIHTTPException) as excinfo:
        server_api._assert_owner_matches("someone-else")
    assert excinfo.value.status_code == 403


def test_voice_session_rejects_mismatched_client_owner(quanti_client: TestClient) -> None:
    resp = quanti_client.post(
        "/api/quanti/voice/session",
        json={"owner_id": "victim-owner", "voice_id": "preset:nova"},
        headers=AUTH,
    )
    assert resp.status_code == 403


def test_voice_session_without_owner_uses_derived_owner(quanti_client: TestClient) -> None:
    resp = quanti_client.post(
        "/api/quanti/voice/session",
        json={"voice_id": "preset:nova", "retain_mic_audio": True},
        headers=AUTH,
    )
    # Reachable route (no NameError -> 500); session bound to derived owner and
    # client-demanded mic retention is ignored.
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("owner_id") == "local-owner"
    assert body.get("retain_mic_audio") in (False, None) or body.get("audio_bytes_stored") == 0


def test_hermes_recall_rejects_mismatched_owner(quanti_client: TestClient) -> None:
    resp = quanti_client.get("/api/quanti/hermes/recall?owner_id=victim-owner&q=test", headers=AUTH)
    assert resp.status_code == 403


def test_guessed_voice_session_turn_is_404(quanti_client: TestClient) -> None:
    resp = quanti_client.post(
        "/api/quanti/voice/turn",
        json={"session_id": "qvs_guessed123", "text": "hello"},
        headers=AUTH,
    )
    assert resp.status_code == 404


def test_openclaw_status_scoped_to_derived_owner(quanti_client: TestClient) -> None:
    resp = quanti_client.get("/api/quanti/openclaw/status", headers=AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("owner_id") == "local-owner"
    owners = body.get("stats", {}).get("owners", {})
    assert set(owners.keys()) <= {"local-owner"}


def test_malformed_session_cookie_is_401_not_500(quanti_client: TestClient) -> None:
    resp = quanti_client.get(
        "/api/threads", cookies={"quanti_session": "!!!not-base64!!!.deadbeef"}, headers={}
    )
    assert resp.status_code == 401


def test_token_exchange_sets_session_cookie(quanti_client: TestClient) -> None:
    resp = quanti_client.post("/api/auth/token", json={"token": TOKEN})
    assert resp.status_code == 200, resp.text
    assert resp.json().get("ok") is True
    set_cookie = resp.headers.get("set-cookie", "")
    assert "quanti_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    # The cookie alone authenticates the next request (no Authorization header).
    threads = quanti_client.get("/api/threads")
    assert threads.status_code == 200, threads.text


def test_token_exchange_rejects_wrong_token(quanti_client: TestClient) -> None:
    resp = quanti_client.post("/api/auth/token", json={"token": "wrong-token"})
    assert resp.status_code == 401
    assert "quanti_session=" not in resp.headers.get("set-cookie", "")


def test_ws_accepts_session_cookie(quanti_client: TestClient) -> None:
    resp = quanti_client.post("/api/auth/token", json={"token": TOKEN})
    assert resp.status_code == 200
    # The HttpOnly cookie alone must open the live-events socket (no auth frame).
    with quanti_client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello.get("kind") == "hello"


def test_voice_interrupt_without_session_is_ok(quanti_client: TestClient) -> None:
    # The voice panel interrupts on open with no session yet; that must be ok, not 422.
    resp = quanti_client.post("/api/quanti/voice/interrupt", json={}, headers=AUTH)
    assert resp.status_code == 200, resp.text
    assert resp.json().get("ok") is True
