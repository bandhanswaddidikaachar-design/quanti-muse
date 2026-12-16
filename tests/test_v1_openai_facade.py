"""Wave 12A: OpenAI-compatible /v1 facade (GET /v1/models, POST /v1/chat/completions, GET /healthz).

Guards the Android "OpenAI / Compatible API" provider flow: Base URL .../v1 with the
instance access token as API key must list models and complete chats (streamed and
not) under the existing server auth (Bearer token or quanti_session cookie), and the
relay probe on /healthz must answer.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from nanomuse.config import Settings
from nanomuse.llm import MockLLM
from nanomuse.schema import LLMResponse
from nanomuse.server import create_app
from nanomuse.server.service import MuseService

TOKEN = "quanti-secret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MODEL = "mantle-test-model"


@pytest.fixture()
def v1_client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings.server.token = TOKEN
    settings.llm.model = MODEL
    monkeypatch.delenv("QUANTI_OWNER_ID", raising=False)
    llm = MockLLM([LLMResponse(content="hello from mock", finish_reason="stop")])
    app = create_app(settings, MuseService(settings, llm=llm))
    with TestClient(app) as client:
        yield client


def test_models_list(v1_client: TestClient) -> None:
    resp = v1_client.get("/v1/models", headers=AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object"] == "list"
    assert len(body["data"]) == 1
    entry = body["data"][0]
    assert entry["id"] == MODEL
    assert entry["object"] == "model"
    assert entry["owned_by"] == "quanti"
    assert isinstance(entry["created"], int)


def test_chat_non_stream(v1_client: TestClient) -> None:
    resp = v1_client.post(
        "/v1/chat/completions",
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": "say hello"}],
            "stream": False,
        },
        headers=AUTH,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object"] == "chat.completion"
    assert body["id"].startswith("chatcmpl-")
    assert body["model"] == MODEL
    choice = body["choices"][0]
    assert choice["message"] == {"role": "assistant", "content": "hello from mock"}
    assert choice["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def test_chat_stream_sse(v1_client: TestClient) -> None:
    with v1_client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": "say hello"}],
            "stream": True,
        },
        headers=AUTH,
    ) as resp:
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        text = "".join(resp.iter_text())

    assert "data: [DONE]" in text
    chunks = []
    for line in text.splitlines():
        if line.startswith("data: ") and "[DONE]" not in line:
            chunks.append(json.loads(line.removeprefix("data: ")))
    assert chunks, "expected at least one SSE chunk"
    assert chunks[0]["object"] == "chat.completion.chunk"
    assert chunks[0]["choices"][0]["delta"].get("role") == "assistant"
    content = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in chunks)
    assert content == "hello from mock"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_models_unauth_no_header(v1_client: TestClient) -> None:
    resp = v1_client.get("/v1/models")
    assert resp.status_code == 401
    error = resp.json()["error"]
    assert error["type"] == "invalid_request_error"
    assert "invalid" in error["message"]


def test_models_unauth_bad_token(v1_client: TestClient) -> None:
    resp = v1_client.get("/v1/models", headers={"Authorization": "Bearer wrong-token"})
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "invalid_request_error"


def test_chat_unauth_no_header(v1_client: TestClient) -> None:
    resp = v1_client.post(
        "/v1/chat/completions",
        json={"model": MODEL, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "invalid_request_error"


def test_chat_unauth_bad_token(v1_client: TestClient) -> None:
    resp = v1_client.post(
        "/v1/chat/completions",
        json={"model": MODEL, "messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "invalid_request_error"


def test_healthz(v1_client: TestClient) -> None:
    resp = v1_client.get("/healthz")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["service"] == "quanti"
    assert body["version"]
