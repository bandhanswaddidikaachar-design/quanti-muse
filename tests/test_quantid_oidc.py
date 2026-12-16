"""Unit and FastAPI integration tests for QuantID OIDC PKCE SSO on the server."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from nanomuse.config import Settings
from nanomuse.llm import MockLLM
from nanomuse.server import api as server_api
from nanomuse.server import create_app
from nanomuse.server.service import MuseService


@pytest.fixture()
def oidc_client(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, MuseService]]:
    settings.server.token = "quanti-secret-token"
    monkeypatch.setenv("QUANTI_OIDC_ISSUER", "https://id.quantmail.in/oidc")
    monkeypatch.setenv("QUANTI_OIDC_CLIENT_ID", "quanti-muse")
    monkeypatch.setenv(
        "QUANTI_OIDC_REDIRECT_URI", "https://quanti.quantrinity.in/auth/quantid/callback"
    )
    monkeypatch.setenv("QUANTI_OIDC_ALLOWED_EMAILS", "krish@quantmail.in,owner@example.com")
    svc = MuseService(settings, llm=MockLLM([]))
    app = create_app(settings, svc)
    with TestClient(app) as client:
        yield client, svc


def test_health_exposes_quantid_oidc_flag(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.server.token = "secret-token"
    monkeypatch.delenv("QUANTI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("QUANTI_OIDC_CLIENT_ID", raising=False)
    monkeypatch.delenv("QUANTI_OIDC_REDIRECT_URI", raising=False)
    app_off = create_app(settings, MuseService(settings, llm=MockLLM([])))
    with TestClient(app_off) as client:
        health = client.get("/api/health").json()
        assert health["ok"] is True
        assert health["auth"] is True
        assert health["quantid_oidc"] is False

    monkeypatch.setenv("QUANTI_OIDC_ISSUER", "https://id.quantmail.in/oidc")
    monkeypatch.setenv("QUANTI_OIDC_CLIENT_ID", "quanti-muse")
    monkeypatch.setenv(
        "QUANTI_OIDC_REDIRECT_URI", "https://quanti.quantrinity.in/auth/quantid/callback"
    )
    app_on = create_app(settings, MuseService(settings, llm=MockLLM([])))
    with TestClient(app_on) as client:
        health = client.get("/api/health").json()
        assert health["quantid_oidc"] is True


def test_quantid_login_redirects_with_pkce_and_cookie(
    oidc_client: tuple[TestClient, MuseService],
) -> None:
    client, _ = oidc_client
    resp = client.get("/auth/quantid/login", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["cache-control"] == "no-store"

    parsed = urlparse(resp.headers["location"])
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://id.quantmail.in/oidc/auth"
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["quanti-muse"]
    assert params["redirect_uri"] == ["https://quanti.quantrinity.in/auth/quantid/callback"]
    assert params["response_type"] == ["code"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"][0]
    state = params["state"][0]
    assert client.cookies.get("quanti_oidc_state") == state


def test_quantid_callback_rejects_missing_or_mismatched_state(
    oidc_client: tuple[TestClient, MuseService],
) -> None:
    client, _ = oidc_client
    missing = client.get("/auth/quantid/callback?code=abc&state=bad", follow_redirects=False)
    assert missing.status_code == 400

    login_resp = client.get("/auth/quantid/login", follow_redirects=False)
    state = parse_qs(urlparse(login_resp.headers["location"]).query)["state"][0]
    mismatch = client.get(
        f"/auth/quantid/callback?code=abc&state={state}-tampered",
        follow_redirects=False,
    )
    assert mismatch.status_code == 400


def test_quantid_callback_fails_closed_when_allowlist_empty_or_unauthorized(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.server.token = "quanti-secret-token"
    monkeypatch.setenv("QUANTI_OIDC_ISSUER", "https://id.quantmail.in/oidc")
    monkeypatch.setenv("QUANTI_OIDC_CLIENT_ID", "quanti-muse")
    monkeypatch.setenv(
        "QUANTI_OIDC_REDIRECT_URI", "https://quanti.quantrinity.in/auth/quantid/callback"
    )
    monkeypatch.setenv("QUANTI_OIDC_ALLOWED_EMAILS", "")

    async def fake_exchange(*_args: Any) -> dict[str, Any]:
        return {"email": "someone@quantmail.in", "preferred_username": "someone"}

    monkeypatch.setattr(server_api, "_oidc_exchange_and_userinfo", fake_exchange)

    app = create_app(settings, MuseService(settings, llm=MockLLM([])))
    with TestClient(app) as client:
        login = client.get("/auth/quantid/login", follow_redirects=False)
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        denied = client.get(f"/auth/quantid/callback?code=c1&state={state}", follow_redirects=False)
        assert denied.status_code == 403
        assert "Access denied" in denied.text


def test_quantid_callback_allows_owner_by_email_or_handle_and_is_single_use(
    oidc_client: tuple[TestClient, MuseService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = oidc_client
    seen_verifiers: list[str] = []

    async def fake_exchange(
        _issuer: str,
        _client_id: str,
        _redirect_uri: str,
        code: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        seen_verifiers.append(code_verifier)
        if code == "owner-email":
            return {"email": "Owner@Example.com", "preferred_username": "alias"}
        if code == "owner-handle":
            return {"email": "recovery@gmail.com", "preferred_username": "krish"}
        return {"email": "stranger@example.com", "preferred_username": "stranger"}

    monkeypatch.setattr(server_api, "_oidc_exchange_and_userinfo", fake_exchange)

    # 1) Allowlisted primary email succeeds: clean redirect + HttpOnly session
    # cookie (Wave 6C: the long-lived bearer token must never appear in a URL).
    login1 = client.get("/auth/quantid/login", follow_redirects=False)
    state1 = parse_qs(urlparse(login1.headers["location"]).query)["state"][0]
    ok1 = client.get(
        f"/auth/quantid/callback?code=owner-email&state={state1}", follow_redirects=False
    )
    assert ok1.status_code == 303
    assert ok1.headers["cache-control"] == "no-store"
    assert ok1.headers["location"] == "/?session=1"
    assert "quanti-secret-token" not in ok1.headers["location"]
    set_cookie1 = ok1.headers.get("set-cookie", "")
    assert "quanti_session=" in set_cookie1
    assert "HttpOnly" in set_cookie1

    # Replaying the same state fails even if forged back into cookie
    replay = client.get(
        f"/auth/quantid/callback?code=owner-email&state={state1}",
        cookies={"quanti_oidc_state": state1},
        follow_redirects=False,
    )
    assert replay.status_code == 400

    # 2) Allowlisted preferred_username@quantmail.in also succeeds (QuantID recovery-email case)
    login2 = client.get("/auth/quantid/login", follow_redirects=False)
    state2 = parse_qs(urlparse(login2.headers["location"]).query)["state"][0]
    ok2 = client.get(
        f"/auth/quantid/callback?code=owner-handle&state={state2}", follow_redirects=False
    )
    assert ok2.status_code == 303
    assert ok2.headers["location"] == "/?session=1"
    assert "quanti_session=" in ok2.headers.get("set-cookie", "")

    # 3) Stranger gets 403 fail-closed
    login3 = client.get("/auth/quantid/login", follow_redirects=False)
    state3 = parse_qs(urlparse(login3.headers["location"]).query)["state"][0]
    denied = client.get(
        f"/auth/quantid/callback?code=stranger&state={state3}", follow_redirects=False
    )
    assert denied.status_code == 403
    assert len(seen_verifiers) == 3 and all(len(v) > 20 for v in seen_verifiers)
