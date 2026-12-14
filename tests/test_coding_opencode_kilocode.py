"""OpenCode and Kilo Code discovery, transcript/task parsing, timeline, and CLI runner tests."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nanomuse.coding import agents, runner
from nanomuse.coding.runner import Run, _normalise, agent_env, command_for, start_run
from nanomuse.coding.timeline import history
from nanomuse.tools.coding_tool import CodingAgents


@pytest.fixture()
def coding_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("NANOMUSE_CODING_HOME", str(h))
    monkeypatch.setattr(agents, "which", lambda _agent: None)
    monkeypatch.setattr(agents, "running_processes", lambda _agent: 0)
    yield h


def _write_fake_cli(tmp_path: Path, name: str, py_body: str) -> Path:
    """Cross-platform fake CLI executable backed by the active Python interpreter."""
    script = tmp_path / f"{name}.py"
    script.write_text(py_body, encoding="utf-8", newline="\n")
    if sys.platform == "win32":
        exe = tmp_path / f"{name}.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return exe
    wrapper = tmp_path / name
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    return wrapper


def _seed_opencode_db(db_path: Path, workspace: str, sub_workspace: str) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE project (id TEXT PRIMARY KEY, worktree TEXT);
            CREATE TABLE session (
                id TEXT PRIMARY KEY,
                project_id TEXT,
                parent_id TEXT,
                directory TEXT,
                title TEXT,
                time_created INTEGER,
                time_updated INTEGER
            );
            CREATE TABLE message (
                id TEXT PRIMARY KEY,
                session_id TEXT,
                time_created INTEGER,
                data TEXT
            );
            CREATE TABLE part (
                id TEXT PRIMARY KEY,
                message_id TEXT,
                session_id TEXT,
                time_created INTEGER,
                data TEXT
            );
            """
        )
        conn.execute("INSERT INTO project VALUES (?, ?)", ("proj-1", workspace))
        conn.execute(
            "INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("ses-sql-1", "proj-1", None, "", "Fix token cache", 1700000000000, 1700000060000),
        )
        # Child subagent session must not appear in the primary chat list or read_session.
        conn.execute(
            "INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "ses-sub-1",
                "proj-1",
                "ses-sql-1",
                sub_workspace,
                "Subagent work",
                1700000010000,
                1700000050000,
            ),
        )
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?)",
            ("m-u1", "ses-sql-1", 1700000001000, json.dumps({"role": "user"})),
        )
        conn.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            (
                "p-u1",
                "m-u1",
                "ses-sql-1",
                1700000001000,
                json.dumps({"type": "text", "text": "Why did refresh fail?"}),
            ),
        )
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?)",
            ("m-a1", "ses-sql-1", 1700000002000, json.dumps({"role": "assistant"})),
        )
        conn.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            (
                "p-a1-tool",
                "m-a1",
                "ses-sql-1",
                1700000002500,
                json.dumps(
                    {
                        "type": "tool",
                        "callID": "call-oc-1",
                        "tool": "bash",
                        "state": {
                            "status": "completed",
                            "input": {"command": "pytest -q"},
                            "output": "12 passed",
                        },
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            (
                "p-a1-text",
                "m-a1",
                "ses-sql-1",
                1700000003000,
                json.dumps({"type": "text", "text": "Fixed TTL expiry in token store."}),
            ),
        )


def test_detect_finds_opencode_and_kilocode_across_storage_roots(
    coding_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (coding_home / ".opencode").mkdir(parents=True)
    vscode_kilo = (
        coding_home / ".config" / "Code" / "User" / "globalStorage" / "kilocode.kilo-code" / "tasks"
    )
    vscode_kilo.mkdir(parents=True)

    found = {a.id: a for a in agents.detect()}
    assert found["opencode"].installed is True
    assert found["opencode"].name == "OpenCode"
    assert found["opencode"].sessions_root.endswith(".opencode")
    assert found["kilocode"].installed is True
    assert found["kilocode"].name == "Kilo Code"
    assert "kilocode.kilo-code" in found["kilocode"].sessions_root

    monkeypatch.setattr(
        agents,
        "which",
        lambda aid: f"/usr/local/bin/{aid}" if aid in ("opencode", "kilocode") else None,
    )
    found_cli = {a.id: a for a in agents.detect()}
    assert found_cli["opencode"].cli == "/usr/local/bin/opencode"
    assert found_cli["kilocode"].cli == "/usr/local/bin/kilocode"


def test_opencode_sqlite_legacy_and_jsonl_sessions_and_transcripts(
    coding_home: Path, tmp_path: Path
) -> None:
    ws = tmp_path / "repo" / "alpha"
    ws.mkdir(parents=True)
    other = tmp_path / "repo" / "beta"
    other.mkdir(parents=True)

    db_path = coding_home / ".local" / "share" / "opencode" / "opencode.db"
    _seed_opencode_db(db_path, str(ws), str(ws))

    # Legacy JSON storage under ~/.local/share/opencode/storage/
    storage = coding_home / ".local" / "share" / "opencode" / "storage"
    (storage / "session" / "global").mkdir(parents=True)
    (storage / "session" / "global" / "ses-legacy-1.json").write_text(
        json.dumps(
            {
                "id": "ses-legacy-1",
                "directory": str(other),
                "title": "Legacy JSON session",
                "time": {"created": 1700000100000, "updated": 1700000150000},
            }
        ),
        encoding="utf-8",
    )
    (storage / "message" / "ses-legacy-1").mkdir(parents=True)
    (storage / "message" / "ses-legacy-1" / "m1.json").write_text(
        json.dumps({"id": "m1", "role": "user", "time": {"created": 1700000101000}}),
        encoding="utf-8",
    )
    (storage / "part" / "m1").mkdir(parents=True)
    (storage / "part" / "m1" / "p1.json").write_text(
        json.dumps({"type": "text", "text": "Audit router rules"}),
        encoding="utf-8",
    )

    # Flat JSONL in ~/.opencode/
    oc_dot = coding_home / ".opencode" / "sessions"
    oc_dot.mkdir(parents=True)
    (oc_dot / "ses-jsonl-1.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"type": "step_start", "sessionID": "ses-jsonl-1", "cwd": str(ws)}),
                json.dumps(
                    {
                        "type": "tool_use",
                        "sessionID": "ses-jsonl-1",
                        "part": {
                            "callID": "c-j1",
                            "tool": "read",
                            "state": {
                                "status": "completed",
                                "input": {"path": "README.md"},
                                "output": "# Q",
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "text",
                        "sessionID": "ses-jsonl-1",
                        "part": {"id": "pt-1", "text": "Checked README routes."},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    listed = agents.sessions("opencode", limit=10)
    ids = {s.id for s in listed}
    assert {"ses-sql-1", "ses-legacy-1", "ses-jsonl-1"} <= ids
    assert "ses-sub-1" not in ids

    filtered = agents.sessions("opencode", limit=10, workspace=str(ws))
    assert {s.id for s in filtered} == {"ses-sql-1", "ses-jsonl-1"}

    detail = agents.read_session("opencode", "ses-sql-1")
    assert detail is not None
    assert detail.title == "Fix token cache"
    assert detail.workspace == str(ws)
    assert [m["text"] for m in detail.transcript] == [
        "Why did refresh fail?",
        "Fixed TTL expiry in token store.",
    ]
    kinds = [item["kind"] for item in detail.timeline]
    assert "message" in kinds and "command" in kinds
    assert agents.read_session("opencode", "ses-sub-1") is None
    assert agents.read_session("opencode", "../bad") is None


def test_kilocode_cli_and_vscode_task_storage_discovery(coding_home: Path, tmp_path: Path) -> None:
    ws_cli = tmp_path / "proj" / "kilo-cli"
    ws_vscode = tmp_path / "proj" / "kilo-ext"
    ws_cli.mkdir(parents=True)
    ws_vscode.mkdir(parents=True)

    cli_task = coding_home / ".kilocode" / "tasks" / "task-cli-1"
    cli_task.mkdir(parents=True)
    (cli_task / "task_metadata.json").write_text(
        json.dumps(
            {"cwd": str(ws_cli), "title": "Add telemetry guard", "createdAt": 1700001000000}
        ),
        encoding="utf-8",
    )
    (cli_task / "api_conversation_history.json").write_text(
        json.dumps(
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "<task>Add CSP telemetry header</task>\n<environment_details>\n# Current Working Directory\n"
                            + str(ws_cli)
                            + "\n</environment_details>",
                        }
                    ],
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu-1",
                            "name": "Edit",
                            "input": {"file_path": "api.py", "old_string": "a", "new_string": "b"},
                        },
                        {"type": "text", "text": "Updated CSP header safely."},
                    ],
                },
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tu-1", "content": "ok"}],
                },
            ]
        ),
        encoding="utf-8",
    )

    ext_task = (
        coding_home
        / ".config"
        / "Code"
        / "User"
        / "globalStorage"
        / "kilocode.kilo-code"
        / "tasks"
        / "task-vscode-1"
    )
    ext_task.mkdir(parents=True)
    (ext_task / "ui_messages.json").write_text(
        json.dumps(
            [
                {
                    "ts": 1700002000000,
                    "type": "say",
                    "say": "task",
                    "text": "<task>Build Obsidian theme</task>",
                },
                {
                    "ts": 1700002005000,
                    "type": "say",
                    "say": "completion_result",
                    "text": "Dark palette applied.",
                },
            ]
        ),
        encoding="utf-8",
    )
    (ext_task / "api_conversation_history.json").write_text(
        json.dumps(
            [
                {
                    "role": "user",
                    "content": "<task>Build Obsidian theme</task>\n<environment_details>\n# Current Working Directory\n"
                    + str(ws_vscode)
                    + "\n</environment_details>",
                },
                {"role": "assistant", "content": "Dark palette applied."},
            ]
        ),
        encoding="utf-8",
    )

    all_kilo = agents.sessions("kilocode", limit=10)
    by_id = {s.id: s for s in all_kilo}
    assert {"task-cli-1", "task-vscode-1"} <= set(by_id)
    assert by_id["task-cli-1"].source == "cli"
    assert by_id["task-vscode-1"].source == "vscode"
    assert by_id["task-vscode-1"].workspace == str(ws_vscode)
    assert by_id["task-vscode-1"].title == "Build Obsidian theme"

    only_ext = agents.sessions("kilocode", limit=10, workspace=str(ws_vscode))
    assert [s.id for s in only_ext] == ["task-vscode-1"]

    detail = agents.read_session("kilocode", "task-cli-1")
    assert detail is not None
    assert [m["text"] for m in detail.transcript] == [
        "Add CSP telemetry header",
        "Updated CSP header safely.",
    ]
    assert any(item.get("kind") == "file_change" for item in detail.timeline)


def test_kilocode_workspace_filter_survives_many_newer_other_tasks(
    coding_home: Path, tmp_path: Path
) -> None:
    target = tmp_path / "ws-target"
    other = tmp_path / "ws-other"
    target.mkdir()
    other.mkdir()

    old_task = coding_home / ".kilocode" / "tasks" / "old-wanted"
    old_task.mkdir(parents=True)
    (old_task / "task_metadata.json").write_text(
        json.dumps({"workspace": str(target), "title": "Old wanted task", "updatedAt": 1_000_000}),
        encoding="utf-8",
    )
    for i in range(25):
        tdir = coding_home / ".kilocode" / "tasks" / f"newer-{i:02d}"
        tdir.mkdir(parents=True)
        (tdir / "task_metadata.json").write_text(
            json.dumps(
                {"workspace": str(other), "title": f"Noise {i}", "updatedAt": 2_000_000 + i}
            ),
            encoding="utf-8",
        )

    rows = agents.sessions("kilocode", limit=5, workspace=str(target))
    assert [r.id for r in rows] == ["old-wanted"]


def test_opencode_and_kilocode_runner_command_env_and_streaming(
    coding_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    oc_fake = _write_fake_cli(
        tmp_path,
        "opencode",
        """
import json, pathlib, sys
log = pathlib.Path(r"@ARGS_LOG@")
log.write_text(" ".join(sys.argv[1:]), encoding="utf-8")
if "fail-now" in sys.argv:
    print(json.dumps({"type": "error", "sessionID": "ses-err", "error": {"message": "provider auth failed"}}))
    sys.exit(1)
print(json.dumps({"type": "step_start", "sessionID": "ses-oc-99"}))
print(json.dumps({"type": "tool_use", "sessionID": "ses-oc-99", "part": {"callID": "call-1", "tool": "bash", "state": {"status": "completed", "input": {"command": "pytest"}, "output": "ok"}}}))
print(json.dumps({"type": "text", "sessionID": "ses-oc-99", "part": {"id": "p-1", "text": "All green."}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses-oc-99", "part": {"reason": "stop"}}))
""".replace("@ARGS_LOG@", str(tmp_path / "oc-args.log")),
    )
    kilo_exe = tmp_path / ("kilo.cmd" if sys.platform == "win32" else "kilo")
    kilocode_exe = tmp_path / ("kilocode.cmd" if sys.platform == "win32" else "kilocode")
    kilo_exe.write_text("", encoding="utf-8")
    kilocode_exe.write_text("", encoding="utf-8")

    monkeypatch.setattr(
        runner,
        "which",
        lambda a: str(oc_fake) if a == "opencode" else str(kilo_exe) if a == "kilocode" else None,
    )
    monkeypatch.setattr(
        agents,
        "which",
        lambda a: str(oc_fake) if a == "opencode" else str(kilo_exe) if a == "kilocode" else None,
    )

    assert command_for("opencode", "ses-1", "", "Fix tests", resume=True) == [
        str(oc_fake),
        "run",
        "--format",
        "json",
        "--session",
        "ses-1",
        "Fix tests",
    ]
    assert command_for("kilocode", "task-1", "", "Apply patch", resume=True) == [
        str(kilo_exe),
        "run",
        "--auto",
        "--format",
        "json",
        "--session",
        "task-1",
        "Apply patch",
    ]

    monkeypatch.setattr(
        runner, "which", lambda a: str(kilocode_exe) if a == "kilocode" else str(oc_fake)
    )
    assert command_for("kilocode", "", "", "Start task", resume=False) == [
        str(kilocode_exe),
        "--auto",
        "--json",
        "Start task",
    ]

    # Env scrubbing isolates credentials cleanly
    parent = {
        "PATH": "/usr/bin",
        "HOME": "/home/me",
        "NANOMUSE_CLOUD_TOKEN": "secret-cloud",
        "OPENAI_API_KEY": "sk-openai",
        "OPENCODE_API_KEY": "oc-key",
        "KILOCODE_API_KEY": "kc-key",
        "KILO_PROVIDER": "openrouter",
        "SSH_AUTH_SOCK": "/tmp/ssh.sock",
    }
    oc_env = agent_env("opencode", parent)
    assert oc_env["OPENCODE_API_KEY"] == "oc-key"
    assert "KILOCODE_API_KEY" not in oc_env
    assert "OPENAI_API_KEY" not in oc_env
    assert "NANOMUSE_CLOUD_TOKEN" not in oc_env
    assert "SSH_AUTH_SOCK" not in oc_env

    kc_env = agent_env("kilocode", parent)
    assert kc_env["KILOCODE_API_KEY"] == "kc-key"
    assert kc_env["KILO_PROVIDER"] == "openrouter"
    assert "OPENCODE_API_KEY" not in kc_env
    assert "NANOMUSE_CLOUD_TOKEN" not in kc_env

    # Fake OpenCode streaming run
    events: list[dict[str, Any]] = []

    async def on_event(ev: dict[str, Any]) -> None:
        events.append(ev)

    run = asyncio.run(
        start_run("opencode", "Run tests", workspace=str(tmp_path), on_event=on_event, timeout_s=15)
    )
    assert run.status == "done"
    assert run.result_session_id == "ses-oc-99"
    assert run.tools == 1
    assert run.output == "All green."
    assert [e["kind"] for e in events] == ["started", "tool", "text", "done"]
    assert "run --format json Run tests" in (tmp_path / "oc-args.log").read_text(encoding="utf-8")

    # Failure run propagates terminal JSON error cleanly
    failed = asyncio.run(start_run("opencode", "fail-now", workspace=str(tmp_path), timeout_s=15))
    assert failed.status == "failed"
    assert "provider auth failed" in failed.error

    # _normalise + Timeline also accept Kilo legacy `say` events cleanly
    r = Run(id="r1", agent="kilocode", session_id="", workspace="", text="hi")
    evs = _normalise(
        "kilocode", {"type": "say", "say": "completion_result", "text": "Done cleanly."}, r
    )
    assert evs and evs[0].kind == "text" and r.output == "Done cleanly."
    tl = history(
        "kilocode",
        [
            {"type": "say", "say": "task", "text": "Ship it"},
            {"type": "say", "say": "completion_result", "text": "Done cleanly."},
        ],
        str.strip,
    )
    assert [x["text"] for x in tl] == ["Ship it", "Done cleanly."]

    # CodingAgents tool enum advertises both new agents
    assert CodingAgents(coding=SimpleNamespace()).parameters["properties"]["agent"]["enum"] == [
        "cursor",
        "codex",
        "claude",
        "dsh",
        "opencode",
        "kilocode",
    ]
