"""What the coding agents leave on disk, read without asking them.

Cursor
    IDE and CLI chats are transcribed to
    ``~/.cursor/projects/<slug>/agent-transcripts/<id>/<id>.jsonl`` (one JSON object a
    line: ``{"role": "user"|"assistant", "message": {"content": [{"type": "text", ...}]}}``,
    ``{"type": "turn_ended"}``); ``<slug>`` is the workspace path with ``/`` turned into
    ``-`` (on Windows ``C:\\Users\\me\\app`` becomes ``C-Users-me-app``). CLI chats also have ``~/.cursor/chats/<hash>/<id>/meta.json`` with the ``cwd``.
Codex
    ``~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl``: a ``session_meta`` line
    (id, cwd, originator), ``response_item`` messages (``payload.role`` user / assistant,
    ``payload.content[].text``) and ``event_msg`` lines (``task_started`` / ``task_complete``).
Claude Code
    ``~/.claude/projects/<slug>/<id>.jsonl``: ``{"type": "user"|"assistant", "message":
    {"role", "content"}, "timestamp", "cwd", "sessionId"}``.
dsh (DeepSeek Harness)
    ``~/.dsh/sessions/<slug>/<id>/session.v4.jsonl.zstd``: the harness's own store, one
    zstd-compressed JSON object a line. A ``session`` header (``{id, createdAt, cwd}``),
    ``user/message`` and ``assistant/message`` events, tools as ``tool/call`` +
    ``tool/result``, and ``<id>`` is the session id itself. The file is many zstd frames
    appended as the session is written, so it is read frame by frame.
OpenCode
    ``~/.local/share/opencode/`` (SQLite ``opencode.db`` or legacy ``storage/session/`` JSON)
    and ``~/.opencode/`` JSON/JSONL session transcripts.
Kilo Code
    ``~/.kilocode/`` and VS Code ``kilocode.kilo-code`` ``tasks/<id>/`` folders containing
    ``task_metadata.json``, ``api_conversation_history.json`` and ``ui_messages.json``, as
    well as ``~/.config/kilo/`` JSON/JSONL/SQLite sessions.

Everything here is read-only and best effort: a line that does not parse is skipped, a
missing directory is an agent with no sessions.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nanomuse.coding.timeline import history
from nanomuse.stdio import decode_output

# The agents Quanti knows how to read and drive; `bins` are tried in order.
AGENTS: dict[str, dict[str, Any]] = {
    "cursor": {
        "name": "Cursor",
        "bins": ("cursor-agent", "agent"),
        "process": ("cursor-agent", "cursor"),
    },
    "codex": {"name": "Codex", "bins": ("codex",), "process": ("codex",)},
    "claude": {"name": "Claude Code", "bins": ("claude",), "process": ("claude",)},
    "dsh": {"name": "DeepSeek Harness", "bins": ("dsh",), "process": ("dsh",)},
    "opencode": {"name": "OpenCode", "bins": ("opencode",), "process": ("opencode",)},
    "kilocode": {
        "name": "Kilo Code",
        "bins": ("kilocode", "kilo"),
        "process": ("kilocode", "kilo"),
    },
}

# A session whose transcript changed this recently is "active" (the agent is working or
# the person is typing); newer than RUNNING_S with an open turn is "running".
ACTIVE_S = 180
RUNNING_S = 45
TAG_RE = re.compile(
    r"<(timestamp|system_reminder|system-reminder|attached_files|user_info|git_status|environment_context|app-context|multi_agent_role|permissions[^>]*)>.*?</\1>",
    re.S,
)
USER_QUERY_RE = re.compile(r"<user_query>(.*?)</user_query>", re.S)


@dataclass
class AgentInfo:
    id: str
    name: str
    installed: bool
    cli: str | None
    version: str = ""
    sessions_root: str = ""
    running: int = 0  # processes alive right now

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "installed": self.installed,
            "cli": self.cli,
            "version": self.version,
            "sessions_root": self.sessions_root,
            "running": self.running,
        }


@dataclass
class Session:
    agent: str
    id: str
    title: str
    workspace: str
    path: str
    created_at: float
    updated_at: float
    messages: int = 0
    status: str = "idle"  # idle | active | running
    last_user: str = ""
    last_assistant: str = ""
    source: str = ""  # cursor: ide | cli; codex: originator; claude: -
    resumable: bool = True
    transcript: list[dict[str, Any]] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self, with_transcript: bool = False) -> dict[str, Any]:
        d = {
            "agent": self.agent,
            "id": self.id,
            "title": self.title,
            "workspace": self.workspace,
            "path": self.path,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "messages": self.messages,
            "status": self.status,
            "last_user": self.last_user,
            "last_assistant": self.last_assistant,
            "source": self.source,
            "resumable": self.resumable,
        }
        if with_transcript:
            d["transcript"] = self.transcript
            d["timeline"] = self.timeline
        return d


# ---------------------------------------------------------------------- detection
def home() -> Path:
    return Path(os.environ.get("NANOMUSE_CODING_HOME") or Path.home())


def which(agent: str) -> str | None:
    for b in AGENTS[agent]["bins"]:
        p = shutil.which(b)
        if p:
            return p
    return None


def version_of(cli: str) -> str:
    try:
        out = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (out.stdout or out.stderr or "").strip().splitlines()
    return text[0][:60] if text else ""


def running_processes(agent: str) -> int:
    """How many processes of that agent are alive right now. Linux reads /proc; macOS asks
    `ps` once for every process; Windows `tasklist` (and, for the node-bundled Cursor CLI,
    the command lines of node.exe). Never `pgrep -f`, whose match would include our own
    command line. The process table is read once per call for all agents and kept two
    seconds, since the apps ask about the three agents together."""
    return _process_table().get(agent, 0)


_PROCESS_CACHE: tuple[float, dict[str, int]] = (0.0, {})


def _process_table() -> dict[str, int]:
    global _PROCESS_CACHE
    at, counts = _PROCESS_CACHE
    if time.time() - at < 2.0:
        return counts
    counts = {aid: 0 for aid in AGENTS}
    for comm, argv in _processes():
        base = os.path.basename(comm).lower()
        if base.endswith(".exe"):
            base = base[:-4]
        for aid, spec in AGENTS.items():
            if base in spec["process"]:
                counts[aid] += 1
                break
        else:
            # Node-bundled CLIs report "node" as their comm name; check command arguments.
            if base in ("node", "node.exe"):
                lower_argv = argv.lower()
                if "cursor-agent" in lower_argv:
                    counts["cursor"] += 1
                elif "opencode" in lower_argv:
                    counts["opencode"] += 1
                elif "kilocode" in lower_argv:
                    counts["kilocode"] += 1
    _PROCESS_CACHE = (time.time(), counts)
    return counts


def _processes() -> list[tuple[str, str]]:
    """(executable name, first arguments) of every process, the platform's way."""
    plat = sys.platform  # through a name: mypy would otherwise drop the other platforms' branches
    if plat.startswith("linux"):
        out: list[tuple[str, str]] = []
        proc = Path("/proc")
        if not proc.is_dir():
            return out
        for p in proc.iterdir():
            if not p.name.isdigit():
                continue
            try:
                comm = (p / "comm").read_text().strip()
                argv = b" ".join((p / "cmdline").read_bytes().split(b"\0")[:3]).decode(
                    "utf-8", "replace"
                )
            except (OSError, UnicodeDecodeError):
                continue
            out.append((comm, argv))
        return out
    if plat == "darwin":
        try:
            ps = subprocess.run(
                ["ps", "-axo", "comm=,args="],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=8,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        rows = []
        for line in ps.stdout.splitlines():
            parts = line.strip().split(None, 1)
            if parts:
                rows.append((parts[0], " ".join(parts[1].split()[:3]) if len(parts) > 1 else ""))
        return rows
    if plat == "win32":
        try:
            tl = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            return []
        rows = []
        node_lines: list[str] | None = None
        for line in decode_output(tl.stdout).splitlines():
            name = line.split('","', 1)[0].strip('" ')
            if not name:
                continue
            argv = ""
            if name.lower() == "node.exe":
                if node_lines is None:
                    node_lines = _windows_node_command_lines()
                argv = node_lines.pop(0) if node_lines else ""
            rows.append((name, argv))
        return rows
    return []


def _windows_node_command_lines() -> list[str]:
    """The command lines of the node.exe processes (tasklist has none); one PowerShell call."""
    try:
        ps = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | ForEach-Object { $_.CommandLine }",
            ],
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in decode_output(ps.stdout).splitlines() if line.strip()]


def _unique_paths(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _opencode_roots() -> list[Path]:
    h = home()
    roots = [
        h / ".local" / "share" / "opencode",
        h / ".opencode",
    ]
    if not os.environ.get("NANOMUSE_CODING_HOME"):
        for env_var in ("XDG_DATA_HOME", "LOCALAPPDATA"):
            raw = os.environ.get(env_var, "").strip()
            if raw:
                roots.append(Path(raw) / "opencode")
    return _unique_paths(roots)


def _kilocode_roots() -> list[Path]:
    h = home()
    ext = "kilocode.kilo-code"
    roots = [
        h / ".kilocode",
        h / ".config" / "kilo",
        h / ".local" / "share" / "kilo",
        h / ".config" / "Code" / "User" / "globalStorage" / ext,
        h / ".config" / "Code - Insiders" / "User" / "globalStorage" / ext,
        h / ".config" / "Cursor" / "User" / "globalStorage" / ext,
        h / "Library" / "Application Support" / "Code" / "User" / "globalStorage" / ext,
        h / "AppData" / "Roaming" / "Code" / "User" / "globalStorage" / ext,
        h / "AppData" / "Roaming" / "Code - Insiders" / "User" / "globalStorage" / ext,
        h / ".vscode-server" / "data" / "User" / "globalStorage" / ext,
        h / ".vscode-remote" / "data" / "User" / "globalStorage" / ext,
    ]
    if not os.environ.get("NANOMUSE_CODING_HOME"):
        for env_var, sub in (
            ("APPDATA", Path("Code") / "User" / "globalStorage" / ext),
            ("LOCALAPPDATA", Path("kilo")),
        ):
            raw = os.environ.get(env_var, "").strip()
            if raw:
                roots.append(Path(raw) / sub)
    return _unique_paths(roots)


def _agent_roots(agent: str) -> list[Path]:
    if agent == "opencode":
        return _opencode_roots()
    if agent == "kilocode":
        return _kilocode_roots()
    return [sessions_root(agent)]


def sessions_root(agent: str) -> Path:
    h = home()
    if agent == "opencode":
        return h / ".local" / "share" / "opencode"
    if agent == "kilocode":
        return h / ".kilocode"
    return {
        "cursor": h / ".cursor" / "projects",
        "codex": h / ".codex" / "sessions",
        "claude": h / ".claude" / "projects",
        "dsh": h / ".dsh" / "sessions",
    }[agent]


def detect(with_versions: bool = False) -> list[AgentInfo]:
    out = []
    for aid, spec in AGENTS.items():
        cli = which(aid)
        existing = next((r for r in _agent_roots(aid) if r.is_dir()), None)
        has_data = existing is not None
        info = AgentInfo(
            id=aid,
            name=spec["name"],
            installed=bool(cli) or has_data,
            cli=cli,
            version=version_of(cli) if (cli and with_versions) else "",
            sessions_root=str(existing) if existing is not None else "",
            running=running_processes(aid) if (cli or has_data) else 0,
        )
        out.append(info)
    return out


# ---------------------------------------------------------------------- transcripts
def _clean(text: str) -> str:
    """A user message as the person typed it: the IDE's wrapper tags stripped."""
    if not text:
        return ""
    m = USER_QUERY_RE.search(text)
    if m:
        text = m.group(1)
    text = TAG_RE.sub("", text)
    text = re.sub(r"<[a-z_-]+>\s*</[a-z_-]+>", "", text)
    return text.strip()


def _title(text: str, limit: int = 80) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _is_dir(path: str) -> bool:
    try:
        return os.path.isdir(path)
    except (OSError, ValueError):
        return False


def _slug_to_path(
    slug: str, platform: str | None = None, is_dir: Callable[[str], bool] = _is_dir
) -> str:
    """``ssd-code-appagent-openmuse`` → ``/ssd/code/appagent/openmuse`` when such a
    directory exists; hyphenated names are tried as one component when the split does not
    exist. Falls back to the slug itself.

    On Windows the slug starts with the drive: Cursor drops the colon (``C:\\Users\\me\\app``
    → ``C-Users-me-app``), Claude Code turns it into a dash too (``C--Users-me-app``), and
    either may lower-case the letter. Both read back as ``C:\\Users\\me\\app``. ``platform``
    and ``is_dir`` are taken so the tests can run both shapes on every OS."""
    platform = platform or sys.platform
    parts = slug.split("-")
    sep = "\\" if platform == "win32" else "/"
    path = ""
    i = 0
    if platform == "win32" and len(parts) > 1 and re.fullmatch(r"[A-Za-z]", parts[0]):
        path = parts[0].upper() + ":"
        i = 2 if parts[1] == "" else 1
    start = i
    while i < len(parts):
        # the longest run of parts (joined with "-") that is an existing directory
        chosen = None
        for j in range(len(parts), i, -1):
            candidate = path + sep + "-".join(parts[i:j])
            if is_dir(candidate):
                chosen = (candidate, j)
                break
        if chosen is None:
            return path + sep + "-".join(parts[i:]) if i > start else slug
        path, i = chosen
    return path if i > start else slug


def _status(updated_at: float, open_turn: bool) -> str:
    age = time.time() - updated_at
    if open_turn and age < RUNNING_S * 4:
        return "running"
    if age < ACTIVE_S:
        return "active"
    return "idle"


def _read_lines(path: Path, limit_bytes: int = 64 * 1024 * 1024) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        if path.stat().st_size > limit_bytes:
            return out
        with path.open("rb") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        pass
    return out


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, dict):
                if c.get("type") in ("text", "input_text", "output_text") and c.get("text"):
                    parts.append(str(c["text"]))
                elif c.get("type") == "tool_use":
                    parts.append(f"[tool: {c.get('name', '')}]")
        return "\n".join(parts)
    return ""


# -- Cursor --------------------------------------------------------------------------------
def _cursor_sessions(limit: int, workspace: str | None) -> list[Session]:
    root = sessions_root("cursor")
    if not root.is_dir():
        return []
    files: list[tuple[float, Path, str]] = []
    for project in root.iterdir():
        tdir = project / "agent-transcripts"
        if not tdir.is_dir():
            continue
        ws = _slug_to_path(project.name)
        if workspace and os.path.realpath(ws) != os.path.realpath(workspace):
            continue
        for sdir in tdir.iterdir():
            f = sdir / f"{sdir.name}.jsonl" if sdir.is_dir() else sdir
            if f.suffix == ".jsonl" and f.is_file():
                try:
                    files.append((f.stat().st_mtime, f, ws))
                except OSError:
                    continue
    files.sort(key=lambda t: -t[0])
    cli_meta = _cursor_cli_meta()
    out = []
    for _mtime, f, ws in files[:limit]:
        s = _cursor_session(f, ws, cli_meta, full=False)
        if s is not None:
            out.append(s)
    return out


def _cursor_cli_meta() -> dict[str, dict[str, Any]]:
    """CLI chats by id: their cwd and times (`~/.cursor/chats/<hash>/<id>/meta.json`)."""
    root = home() / ".cursor" / "chats"
    out: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return out
    for h in root.iterdir():
        if not h.is_dir():
            continue
        for c in h.iterdir():
            meta = c / "meta.json"
            if meta.is_file():
                try:
                    out[c.name] = json.loads(meta.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
    return out


def _cursor_session(
    f: Path, ws: str, cli_meta: dict[str, dict[str, Any]], full: bool
) -> Session | None:
    lines = _read_lines(f)
    sid = f.stem
    try:
        st = f.stat()
    except OSError:
        return None
    transcript: list[dict[str, Any]] = []
    first_user = ""
    last_user = last_assistant = ""
    open_turn = False
    n = 0
    for obj in lines:
        role = obj.get("role")
        if role in ("user", "assistant"):
            msg = obj.get("message") or {}
            text = _text_of(msg.get("content")) if isinstance(msg, dict) else ""
            if role == "user":
                text = _clean(text)
                if not text:
                    continue
                first_user = first_user or text
                last_user = text
                open_turn = True
            else:
                text = text.strip()
                if not text:
                    continue
                last_assistant = text
            n += 1
            if full:
                transcript.append({"role": role, "text": text})
        elif obj.get("type") == "turn_ended":
            open_turn = False
    meta = cli_meta.get(sid) or {}
    created = float(meta.get("createdAtMs", 0) or 0) / 1000 or st.st_ctime
    workspace = str(meta.get("cwd") or ws)
    if full:
        transcript = transcript[-400:]
    return Session(
        agent="cursor",
        id=sid,
        title=_title(first_user) or "Untitled chat",
        workspace=workspace,
        path=str(f),
        created_at=created,
        updated_at=st.st_mtime,
        messages=n,
        status=_status(st.st_mtime, open_turn),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        source="cli" if sid in cli_meta else "ide",
        # the CLI resumes its own chats by id. An IDE chat it cannot reopen: a message sent
        # there starts a fresh CLI chat in the same workspace with the last exchange quoted
        # (the runner does this at once rather than trying and failing first)
        resumable=sid in cli_meta,
        transcript=transcript,
        timeline=history("cursor", lines, _clean) if full else [],
    )


# -- Codex -------------------------------------------------------------------------------
def _codex_files(limit: int, workspace: str | None = None) -> list[Path]:
    root = sessions_root("codex")
    if not root.is_dir():
        return []
    files: list[tuple[float, Path]] = []
    for f in root.rglob("rollout-*.jsonl"):
        try:
            files.append((f.stat().st_mtime, f))
        except OSError:
            continue
    files.sort(key=lambda t: -t[0])
    # A filtered list may need to pass many newer transcripts from other workspaces.
    # The session reader below uses the transcript's cwd before counting toward limit.
    candidates = files if workspace else files[: max(limit * 3, 30)]
    return [f for _, f in candidates]


def _clean_codex_user(text: str) -> str:
    value = _clean(text)
    if re.match(r"^# AGENTS?\.md instructions(?: for|\s|$)", value, re.I):
        return ""
    return value


def _codex_titles() -> dict[str, str]:
    root = sessions_root("codex").parent
    index_names = {
        row["id"]: row["thread_name"].strip()
        for row in _read_lines(root / "session_index.jsonl")
        if isinstance(row.get("id"), str)
        and isinstance(row.get("thread_name"), str)
        and row["thread_name"].strip()
    }
    titles: dict[str, str] = {}
    databases = sorted(
        (f for f in root.glob("state_*.sqlite") if re.fullmatch(r"state_\d+\.sqlite", f.name)),
        key=lambda f: int(f.stem.split("_")[1]),
        reverse=True,
    )
    for path in databases:
        try:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
            try:
                has_name = any(row[1] == "name" for row in db.execute("PRAGMA table_info(threads)"))
                query = "SELECT id, title, " + ("name" if has_name else "NULL") + " FROM threads"
                for sid, stored, name in db.execute(query):
                    if not isinstance(sid, str):
                        continue
                    value = (
                        (name.strip() if isinstance(name, str) else "")
                        or index_names.get(sid, "")
                        or (_clean_codex_user(stored) if isinstance(stored, str) else "")
                    )
                    if value:
                        titles[sid] = value
            finally:
                db.close()
            break
        except (OSError, sqlite3.Error):
            continue
    for sid, name in index_names.items():
        titles.setdefault(sid, name)
    return titles


def _codex_session(f: Path, full: bool, titles: dict[str, str] | None = None) -> Session | None:
    lines = _read_lines(f)
    try:
        st = f.stat()
    except OSError:
        return None
    sid = ""
    cwd = ""
    originator = ""
    created = st.st_ctime
    first_user = last_user = last_assistant = ""
    open_turn = False
    n = 0
    transcript: list[dict[str, Any]] = []
    for obj in lines:
        t = obj.get("type")
        payload = obj.get("payload") or {}
        if t == "session_meta" and isinstance(payload, dict):
            sid = str(payload.get("id") or payload.get("session_id") or "")
            cwd = str(payload.get("cwd") or "")
            originator = str(payload.get("originator") or payload.get("source") or "")
            ts = payload.get("timestamp")
            if isinstance(ts, str):
                created = _iso_to_ts(ts) or created
        elif (
            t == "response_item" and isinstance(payload, dict) and payload.get("type") == "message"
        ):
            role = payload.get("role")
            text = _text_of(payload.get("content"))
            if role == "user":
                text = _clean_codex_user(text)
                if not text or text.startswith("<"):
                    continue
                first_user = first_user or text
                last_user = text
            elif role == "assistant":
                text = text.strip()
                if not text:
                    continue
                last_assistant = text
            else:
                continue
            n += 1
            if full:
                transcript.append({"role": role, "text": text})
        elif t == "event_msg" and isinstance(payload, dict):
            k = payload.get("type")
            if k == "task_started":
                open_turn = True
            elif k in ("task_complete", "turn_aborted", "error"):
                open_turn = False
            elif k == "agent_message" and full and payload.get("message"):
                # newer rollouts carry the assistant's final text here too; keep one copy
                pass
    if not sid:
        m = re.search(r"-([0-9a-f-]{36})\.jsonl$", f.name)
        sid = m.group(1) if m else f.stem
    if full:
        transcript = transcript[-400:]
    return Session(
        agent="codex",
        id=sid,
        title=(titles if titles is not None else _codex_titles()).get(sid)
        or _title(first_user)
        or "Untitled thread",
        workspace=cwd,
        path=str(f),
        created_at=created,
        updated_at=st.st_mtime,
        messages=n,
        status=_status(st.st_mtime, open_turn),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        source=originator,
        transcript=transcript,
        timeline=history("codex", lines, _clean_codex_user) if full else [],
    )


def _codex_sessions(limit: int, workspace: str | None) -> list[Session]:
    out = []
    titles = _codex_titles()
    for f in _codex_files(limit, workspace):
        s = _codex_session(f, full=False, titles=titles)
        if s is None or (
            workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
        ):
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


# -- Claude Code ------------------------------------------------------------------------------
def _claude_sessions(limit: int, workspace: str | None) -> list[Session]:
    root = sessions_root("claude")
    if not root.is_dir():
        return []
    files: list[tuple[float, Path]] = []
    for project in root.iterdir():
        if not project.is_dir():
            continue
        for f in project.glob("*.jsonl"):
            try:
                files.append((f.stat().st_mtime, f))
            except OSError:
                continue
    files.sort(key=lambda t: -t[0])
    out = []
    # Directory slugs are lossy: repo-tools and repo/tools can share a slug. Only
    # the transcript's cwd below can decide whether it belongs to this workspace.
    candidates = files if workspace else files[: max(limit * 2, 20)]
    for _, f in candidates:
        s = _claude_session(f, full=False)
        if s is None or (
            workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
        ):
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


def _claude_session(f: Path, full: bool) -> Session | None:
    lines = _read_lines(f)
    try:
        st = f.stat()
    except OSError:
        return None
    cwd = ""
    sid = f.stem
    first_user = last_user = last_assistant = ""
    created = st.st_ctime
    n = 0
    transcript: list[dict[str, Any]] = []
    last_role = ""
    for obj in lines:
        t = obj.get("type")
        if t not in ("user", "assistant"):
            continue
        cwd = cwd or str(obj.get("cwd") or "")
        sid = str(obj.get("sessionId") or sid)
        msg = obj.get("message") or {}
        text = _text_of(msg.get("content")) if isinstance(msg, dict) else ""
        if t == "user":
            text = _clean(text)
            if not text or text.startswith("<") or obj.get("isMeta"):
                continue
            if not first_user:
                first_user = text
                ts = obj.get("timestamp")
                if isinstance(ts, str):
                    created = _iso_to_ts(ts) or created
            last_user = text
        else:
            text = text.strip()
            if not text:
                continue
            last_assistant = text
        last_role = t
        n += 1
        if full:
            transcript.append({"role": t, "text": text})
    if full:
        transcript = transcript[-400:]
    return Session(
        agent="claude",
        id=sid,
        title=_title(first_user) or "Untitled session",
        workspace=cwd or _slug_to_path(f.parent.name.lstrip("-")),
        path=str(f),
        created_at=created,
        updated_at=st.st_mtime,
        messages=n,
        status=_status(st.st_mtime, last_role == "user"),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        transcript=transcript,
        timeline=history("claude", lines, _clean) if full else [],
    )


def _iso_to_ts(s: str) -> float:
    try:
        from datetime import datetime

        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


# -- dsh (DeepSeek Harness) -------------------------------------------------------------------
DSH_SESSION_FILE = "session.v4.jsonl.zstd"
# The zstd frame magic (RFC 8878): the store appends one frame per write.
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _decompress_zstd_frames(buf: bytes) -> str:
    """Decompress a dsh session file, which is many zstd frames appended as it is written.

    A single decompression stops at the end of the first frame, so a long chat would lose
    everything after its opening lines; ``stream_reader`` follows the frames to the end.
    ``zstandard`` is imported here rather than at the top so that a machine without it
    reads dsh as an agent with no sessions instead of failing to import the module.
    """
    try:
        import zstandard
    except ImportError:
        return ""
    chunks: list[bytes] = []
    try:
        with zstandard.ZstdDecompressor().stream_reader(
            io.BytesIO(buf), read_across_frames=True
        ) as reader:
            while chunk := reader.read(1 << 16):
                chunks.append(chunk)
    except Exception:
        # a last frame cut short (a write in progress) keeps the frames before it; a broken
        # last line is then skipped like any other line that does not parse
        pass
    return b"".join(chunks).decode("utf-8", "replace")


def _read_zstd_lines(path: Path, limit_bytes: int = 64 * 1024 * 1024) -> list[dict[str, Any]]:
    """The JSON objects of a dsh session file: zstd-compressed JSONL, one object a line."""
    out: list[dict[str, Any]] = []
    try:
        if path.stat().st_size > limit_bytes:
            return out
        text = _decompress_zstd_frames(path.read_bytes())
    except OSError:
        return out
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _dsh_text_of(content: Any) -> str:
    """The words of a dsh content array: `text` parts only (reasoning is not the answer)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(c.get("text"))
            for c in content
            if isinstance(c, dict) and c.get("type") == "text" and c.get("text")
        )
    return ""


def _dsh_session(f: Path, full: bool) -> Session | None:
    lines = _read_lines(f) if f.name == "session.jsonl" else _read_zstd_lines(f)
    try:
        st = f.stat()
    except OSError:
        return None
    sid = f.parent.name
    cwd = ""
    created = st.st_ctime
    stored_title = ""
    first_user = last_user = last_assistant = ""
    open_turn = False
    n = 0
    transcript: list[dict[str, Any]] = []
    for obj in lines:
        t = obj.get("type")
        raw_data = obj.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        if t == "session":
            # a subagent (or a forked session) is the harness's own working session, not a
            # chat the person had: it has no place in the apps' list
            if obj.get("origin") == "subagent" or obj.get("parentSession") is not None:
                return None
            sid = str(obj.get("id") or sid)
            cwd = cwd or str(obj.get("cwd") or "")
            ms = obj.get("createdAt")
            if isinstance(ms, (int, float)) and ms:
                created = float(ms) / 1000
        elif t == "session/title":
            stored_title = stored_title or str(data.get("title") or "")
        elif t == "user/message":
            # only what the person typed: the store also carries runtime context, the skill
            # catalog and background-job notices as user messages, with `source.kind` naming them
            raw_source = data.get("source")
            source: dict[str, Any] = raw_source if isinstance(raw_source, dict) else {}
            if source.get("kind") != "user":
                continue
            text = _clean(_dsh_text_of(data.get("content")))
            if not text:
                continue
            first_user = first_user or text
            last_user = text
            open_turn = True
            n += 1
            if full:
                transcript.append({"role": "user", "text": text})
        elif t == "assistant/message":
            raw_msg = data.get("message")
            msg: dict[str, Any] = raw_msg if isinstance(raw_msg, dict) else {}
            text = _dsh_text_of(msg.get("content")).strip()
            if not text:
                continue
            last_assistant = text
            n += 1
            if full:
                transcript.append({"role": "assistant", "text": text})
        elif t == "turn/end":
            open_turn = False
    if full:
        transcript = transcript[-400:]
    slug = f.parent.parent.name.strip("-")
    return Session(
        agent="dsh",
        id=sid,
        title=_title(stored_title or first_user) or "Untitled session",
        workspace=cwd or _slug_to_path(slug),
        path=str(f),
        created_at=created,
        updated_at=st.st_mtime,
        messages=n,
        status=_status(st.st_mtime, open_turn),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        # `dsh headless --session-id` adopts a session of this store, so a chat read here continues
        resumable=True,
        transcript=transcript,
        timeline=history("dsh", lines, _clean) if full else [],
    )


def _dsh_sessions(limit: int, workspace: str | None) -> list[Session]:
    root = sessions_root("dsh")
    if not root.is_dir():
        return []
    files: list[tuple[float, Path]] = []
    for project in root.iterdir():
        if not project.is_dir():
            continue
        for sdir in project.iterdir():
            if not sdir.is_dir():
                continue
            f = sdir / DSH_SESSION_FILE
            if not f.is_file():
                f = sdir / "session.jsonl"
            try:
                files.append((f.stat().st_mtime, f))
            except OSError:
                continue
    files.sort(key=lambda t: -t[0])
    out = []
    # Directory slugs are lossy: repo-tools and repo/tools can share a slug. Only
    # the transcript's cwd below can decide whether it belongs to this workspace.
    candidates = files if workspace else files[: max(limit * 2, 20)]
    for _, f in candidates:
        s = _dsh_session(f, full=False)
        if s is None or (
            workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
        ):
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


# -- OpenCode & Kilo Code ---------------------------------------------------------------------
_CONFIG_JSON_NAMES = {
    "package.json",
    "package-lock.json",
    "opencode.json",
    "opencode.jsonc",
    "kilocode.json",
    "kilo.json",
    "settings.json",
    "config.json",
    "auth.json",
    "models.json",
}
_KILO_TASK_BLOCK_RE = re.compile(
    r"<(environment_details|folder_context|files|explicit_instructions[^>]*)>.*?</\1>",
    re.S,
)
_KILO_CWD_INLINE_RE = re.compile(r"#\s*Current Working Directory\s*\(([^)\r\n]+)\)")
_KILO_CWD_BLOCK_RE = re.compile(r"#\s*Current Working Directory\s*[\r\n]+\s*([^\r\n#]+)")


def _clean_kilo(text: str) -> str:
    """Strip Kilo Code/Cline IDE wrapper tags while keeping the user's task prompt."""
    if not text:
        return ""
    text = _KILO_TASK_BLOCK_RE.sub("", text)
    text = re.sub(r"<task>\s*(.*?)\s*</task>", r"\1", text, flags=re.S)
    return _clean(text)


def _extract_kilo_cwd(text: str) -> str:
    if not text:
        return ""
    m = _KILO_CWD_INLINE_RE.search(text)
    if m:
        return m.group(1).strip()
    m = _KILO_CWD_BLOCK_RE.search(text)
    if m:
        return m.group(1).strip()
    return ""


def _ts_seconds(val: Any, fallback: float = 0.0) -> float:
    if val is None or isinstance(val, bool) or val == "":
        return fallback
    if isinstance(val, (int, float)):
        f = float(val)
        return f / 1000.0 if abs(f) >= 1e11 else f
    s = str(val).strip()
    if s.isdigit():
        f = float(s)
        return f / 1000.0 if abs(f) >= 1e11 else f
    return _iso_to_ts(s) or fallback


def _safe_json(path: Path, limit_bytes: int = 32 * 1024 * 1024) -> Any:
    try:
        if path.stat().st_size > limit_bytes:
            return None
        return json.loads(path.read_text("utf-8", "replace"))
    except (OSError, ValueError):
        return None


def _open_ro_sqlite(db_path: Path) -> sqlite3.Connection | None:
    try:
        return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return None


def _table_columns(cur: sqlite3.Cursor, table: str) -> set[str]:
    try:
        rows = cur.execute(f'PRAGMA table_info("{table}")').fetchall()
        return {str(r[1]) for r in rows}
    except sqlite3.Error:
        return set()


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            return {}
    return {}


def _parts_text(parts: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for p in parts:
        if p.get("type") == "text" and isinstance(p.get("text"), str) and p["text"].strip():
            chunks.append(p["text"].strip())
    return "\n".join(chunks)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text"))
            for b in content
            if isinstance(b, dict)
            and b.get("type") in ("text", "input_text", "output_text")
            and b.get("text")
        )
    return ""


def _sqlite_sessions(
    db_path: Path,
    agent: str,
    limit: int,
    workspace: str | None,
    session_id: str | None = None,
    full: bool = False,
) -> list[Session]:
    """Read OpenCode / Kilo CLI SQLite session stores cleanly and read-only."""
    conn = _open_ro_sqlite(db_path)
    if conn is None:
        return []
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        tables = {
            str(r[0]).lower(): str(r[0])
            for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        sess_tbl = next(
            (tables[t] for t in ("session", "sessions", "session_v2") if t in tables), None
        )
        if not sess_tbl:
            return []
        scols = _table_columns(cur, sess_tbl)
        if "id" not in scols:
            return []

        projects: dict[str, str] = {}
        proj_tbl = next((tables[t] for t in ("project", "projects") if t in tables), None)
        if proj_tbl:
            pcols = _table_columns(cur, proj_tbl)
            path_col = next(
                (c for c in ("worktree", "directory", "path", "cwd") if c in pcols), None
            )
            if "id" in pcols and path_col:
                for pr in cur.execute(
                    f'SELECT id, "{path_col}" AS wp FROM "{proj_tbl}"'
                ).fetchall():
                    if pr["wp"]:
                        projects[str(pr["id"])] = str(pr["wp"])

        order_col = next(
            (
                c
                for c in (
                    "time_updated",
                    "updated_at",
                    "updatedAt",
                    "time_created",
                    "created_at",
                    "createdAt",
                )
                if c in scols
            ),
            "rowid",
        )
        if session_id:
            srows = cur.execute(
                f'SELECT * FROM "{sess_tbl}" WHERE id = ?', (session_id,)
            ).fetchall()
        elif workspace:
            srows = cur.execute(
                f'SELECT * FROM "{sess_tbl}" ORDER BY "{order_col}" DESC'
            ).fetchall()
        else:
            srows = cur.execute(
                f'SELECT * FROM "{sess_tbl}" ORDER BY "{order_col}" DESC LIMIT ?',
                (max(limit * 3, 60),),
            ).fetchall()
        if not srows:
            return []

        msg_tbl = next(
            (tables[t] for t in ("message", "messages", "session_message") if t in tables), None
        )
        part_tbl = next((tables[t] for t in ("part", "parts", "session_part") if t in tables), None)
        mcols = _table_columns(cur, msg_tbl) if msg_tbl else set()
        pcols = _table_columns(cur, part_tbl) if part_tbl else set()
        db_stat_mtime = db_path.stat().st_mtime

        out: list[Session] = []
        for sr in srows:
            sdict = dict(sr)
            sdata = _parse_json_obj(sdict.get("data"))
            parent = (
                sdict.get("parent_id")
                or sdict.get("parentID")
                or sdata.get("parentID")
                or sdata.get("parent_id")
            )
            if parent:
                continue
            sid = str(sdict.get("id") or "")
            if not sid:
                continue
            proj_id = str(
                sdict.get("project_id") or sdict.get("projectID") or sdata.get("projectID") or ""
            )
            ws = str(
                sdict.get("directory")
                or sdict.get("workspace")
                or sdict.get("cwd")
                or sdata.get("directory")
                or sdata.get("cwd")
                or projects.get(proj_id)
                or ""
            )
            if workspace and os.path.realpath(ws or "") != os.path.realpath(workspace):
                continue

            time_obj = sdata.get("time") if isinstance(sdata.get("time"), dict) else {}
            created_at = _ts_seconds(
                sdict.get("time_created")
                or sdict.get("created_at")
                or sdict.get("createdAt")
                or time_obj.get("created"),
                fallback=db_stat_mtime,
            )
            updated_at = _ts_seconds(
                sdict.get("time_updated")
                or sdict.get("updated_at")
                or sdict.get("updatedAt")
                or time_obj.get("updated"),
                fallback=created_at,
            )
            stored_title = str(sdict.get("title") or sdata.get("title") or "")

            parts_by_msg: dict[str, list[dict[str, Any]]] = {}
            if part_tbl and "message_id" in pcols:
                p_order = next(
                    (c for c in ("time_created", "created_at", "id", "rowid") if c in pcols),
                    "rowid",
                )
                if "session_id" in pcols:
                    prows = cur.execute(
                        f'SELECT * FROM "{part_tbl}" WHERE session_id = ? ORDER BY "{p_order}" ASC',
                        (sid,),
                    ).fetchall()
                else:
                    prows = []
                for pr in prows:
                    pd = dict(pr)
                    mid = str(pd.get("message_id") or "")
                    pdata = _parse_json_obj(pd.get("data"))
                    merged = {**pd, **pdata}
                    parts_by_msg.setdefault(mid, []).append(merged)

            raw_msgs: list[dict[str, Any]] = []
            if msg_tbl and "session_id" in mcols:
                m_order = next(
                    (c for c in ("time_created", "created_at", "id", "rowid") if c in mcols),
                    "rowid",
                )
                mrows = cur.execute(
                    f'SELECT * FROM "{msg_tbl}" WHERE session_id = ? ORDER BY "{m_order}" ASC',
                    (sid,),
                ).fetchall()
                for mr in mrows:
                    md = dict(mr)
                    mdata = _parse_json_obj(md.get("data") or md.get("info"))
                    mid = str(md.get("id") or "")
                    if (
                        part_tbl
                        and mid not in parts_by_msg
                        and "message_id" in pcols
                        and "session_id" not in pcols
                    ):
                        p_order = next(
                            (
                                c
                                for c in ("time_created", "created_at", "id", "rowid")
                                if c in pcols
                            ),
                            "rowid",
                        )
                        for pr in cur.execute(
                            f'SELECT * FROM "{part_tbl}" WHERE message_id = ? ORDER BY "{p_order}" ASC',
                            (mid,),
                        ).fetchall():
                            pd = dict(pr)
                            parts_by_msg.setdefault(mid, []).append(
                                {**pd, **_parse_json_obj(pd.get("data"))}
                            )
                    role = str(md.get("role") or mdata.get("role") or "")
                    parts = parts_by_msg.get(mid, [])
                    raw_msgs.append(
                        {
                            "type": "opencode_message",
                            "id": mid,
                            "role": role,
                            "content": md.get("content") or mdata.get("content"),
                            "text": _parts_text(parts)
                            or _content_text(md.get("content") or mdata.get("content")),
                            "parts": parts,
                        }
                    )

            first_user = last_user = last_assistant = last_role = ""
            n = 0
            transcript: list[dict[str, Any]] = []
            for rm in raw_msgs:
                role = rm.get("role") or ""
                if role == "user":
                    txt = _clean(str(rm.get("text") or ""))
                    if not txt:
                        continue
                    first_user = first_user or txt
                    last_user = txt
                    last_role = "user"
                    n += 1
                    if full:
                        transcript.append({"role": "user", "text": txt})
                elif role == "assistant":
                    txt = str(rm.get("text") or "").strip()
                    if not txt:
                        continue
                    last_assistant = txt
                    last_role = "assistant"
                    n += 1
                    if full:
                        transcript.append({"role": "assistant", "text": txt})
            if full:
                transcript = transcript[-400:]

            out.append(
                Session(
                    agent=agent,
                    id=sid,
                    title=_title(stored_title or first_user) or "Untitled session",
                    workspace=ws,
                    path=str(db_path),
                    created_at=created_at,
                    updated_at=updated_at,
                    messages=n,
                    status=_status(updated_at, last_role == "user"),
                    last_user=_title(last_user, 160),
                    last_assistant=_title(last_assistant, 160),
                    source="cli",
                    resumable=True,
                    transcript=transcript,
                    timeline=history(agent, raw_msgs, _clean) if full else [],
                )
            )
            if not workspace and len(out) >= limit:
                break
        return out
    except (sqlite3.Error, OSError, ValueError):
        return []
    finally:
        conn.close()


def _opencode_legacy_session(
    sfile: Path,
    storage_dir: Path,
    projects: dict[str, str],
    full: bool,
) -> Session | None:
    meta = _safe_json(sfile)
    if not isinstance(meta, dict):
        return None
    if meta.get("parentID") or meta.get("parent_id"):
        return None
    try:
        st = sfile.stat()
    except OSError:
        return None
    sid = str(meta.get("id") or sfile.stem)
    pid = str(meta.get("projectID") or meta.get("project_id") or "")
    ws = str(
        meta.get("directory") or meta.get("cwd") or meta.get("workspace") or projects.get(pid) or ""
    )
    time_obj = meta.get("time") if isinstance(meta.get("time"), dict) else {}
    created_at = _ts_seconds(time_obj.get("created") or meta.get("createdAt"), st.st_ctime)
    updated_at = _ts_seconds(time_obj.get("updated") or meta.get("updatedAt"), st.st_mtime)

    msg_dir = storage_dir / "message" / sid
    raw_msgs: list[dict[str, Any]] = []
    if msg_dir.is_dir():
        msg_files: list[tuple[float, Path, dict[str, Any]]] = []
        for mf in msg_dir.glob("*.json"):
            mdata = _safe_json(mf)
            if not isinstance(mdata, dict):
                continue
            mtime_obj = mdata.get("time") if isinstance(mdata.get("time"), dict) else {}
            ts = _ts_seconds(mtime_obj.get("created") or mdata.get("createdAt"), mf.stat().st_mtime)
            msg_files.append((ts, mf, mdata))
        msg_files.sort(key=lambda t: (t[0], t[1].name))
        for _, mf, mdata in msg_files:
            mid = str(mdata.get("id") or mf.stem)
            part_dir = storage_dir / "part" / mid
            parts: list[dict[str, Any]] = []
            if part_dir.is_dir():
                for pf in sorted(part_dir.glob("*.json")):
                    pdata = _safe_json(pf)
                    if isinstance(pdata, dict):
                        parts.append(pdata)
            role = str(mdata.get("role") or "")
            raw_msgs.append(
                {
                    "type": "opencode_message",
                    "id": mid,
                    "role": role,
                    "content": mdata.get("content"),
                    "text": _parts_text(parts) or _content_text(mdata.get("content")),
                    "parts": parts,
                }
            )

    first_user = last_user = last_assistant = last_role = ""
    n = 0
    transcript: list[dict[str, Any]] = []
    for rm in raw_msgs:
        role = rm.get("role") or ""
        if role == "user":
            txt = _clean(str(rm.get("text") or ""))
            if not txt:
                continue
            first_user = first_user or txt
            last_user = txt
            last_role = "user"
            n += 1
            if full:
                transcript.append({"role": "user", "text": txt})
        elif role == "assistant":
            txt = str(rm.get("text") or "").strip()
            if not txt:
                continue
            last_assistant = txt
            last_role = "assistant"
            n += 1
            if full:
                transcript.append({"role": "assistant", "text": txt})
    if full:
        transcript = transcript[-400:]

    return Session(
        agent="opencode",
        id=sid,
        title=_title(str(meta.get("title") or "") or first_user) or "Untitled session",
        workspace=ws,
        path=str(sfile),
        created_at=created_at,
        updated_at=updated_at,
        messages=n,
        status=_status(updated_at, last_role == "user"),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        source="cli",
        resumable=True,
        transcript=transcript,
        timeline=history("opencode", raw_msgs, _clean) if full else [],
    )


def _json_or_jsonl_session(f: Path, agent: str, full: bool) -> Session | None:
    """Read exported/CLI JSON or JSONL session transcripts for OpenCode or Kilo Code."""
    if f.name.lower() in _CONFIG_JSON_NAMES:
        return None
    try:
        st = f.stat()
    except OSError:
        return None

    sid = f.stem
    ws = ""
    stored_title = ""
    created_at = st.st_ctime
    updated_at = st.st_mtime
    rows: list[dict[str, Any]] = []

    if f.suffix.lower() == ".jsonl":
        lines = _read_lines(f)
        if not lines:
            return None
        for obj in lines:
            sid_val = obj.get("sessionID") or obj.get("session_id") or obj.get("taskId")
            if isinstance(sid_val, str) and sid_val:
                sid = sid_val
            cwd_val = obj.get("directory") or obj.get("workspace") or obj.get("cwd")
            if isinstance(cwd_val, str) and cwd_val and not ws:
                ws = cwd_val
            t_val = obj.get("title")
            if isinstance(t_val, str) and t_val and not stored_title:
                stored_title = t_val
            ts_val = obj.get("timestamp") or obj.get("created_at") or obj.get("createdAt")
            if ts_val and created_at == st.st_ctime:
                created_at = _ts_seconds(ts_val, created_at)
        rows = lines
    else:
        data = _safe_json(f)
        if isinstance(data, dict):
            msg_list = (
                data.get("messages")
                or data.get("turns")
                or data.get("history")
                or data.get("items")
                or data.get("transcript")
            )
            if not isinstance(msg_list, list) and not (
                data.get("sessionID") or data.get("session_id") or data.get("id")
            ):
                return None
            sid = str(data.get("id") or data.get("sessionID") or data.get("session_id") or sid)
            ws = str(data.get("directory") or data.get("workspace") or data.get("cwd") or "")
            stored_title = str(data.get("title") or data.get("task") or "")
            created_at = _ts_seconds(data.get("createdAt") or data.get("created_at"), created_at)
            updated_at = _ts_seconds(data.get("updatedAt") or data.get("updated_at"), updated_at)
            if isinstance(msg_list, list):
                rows = [m for m in msg_list if isinstance(m, dict)]
        else:
            return None

    cleaner = _clean_kilo if agent == "kilocode" else _clean
    first_user = last_user = last_assistant = last_role = ""
    n = 0
    transcript: list[dict[str, Any]] = []
    for obj in rows:
        t = str(obj.get("type") or "")
        role = str(obj.get("role") or "")
        if role == "user" or t == "user":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            raw_txt = _content_text(
                obj.get("text")
                if obj.get("text") is not None
                else obj.get("content", msg.get("content"))
            )
            if not ws:
                ws = _extract_kilo_cwd(raw_txt) if agent == "kilocode" else ws
            txt = cleaner(raw_txt)
            if not txt:
                continue
            first_user = first_user or txt
            last_user = txt
            last_role = "user"
            n += 1
            if full:
                transcript.append({"role": "user", "text": txt})
        elif role == "assistant" or t == "assistant":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            txt = _content_text(
                obj.get("text")
                if obj.get("text") is not None
                else obj.get("content", msg.get("content"))
            ).strip()
            if not txt:
                continue
            last_assistant = txt
            last_role = "assistant"
            n += 1
            if full:
                transcript.append({"role": "assistant", "text": txt})
        elif t == "text":
            part = obj.get("part") if isinstance(obj.get("part"), dict) else {}
            txt = str(part.get("text") or obj.get("text") or "").strip()
            if not txt:
                continue
            last_assistant = txt
            last_role = "assistant"
            n += 1
            if full:
                transcript.append({"role": "assistant", "text": txt})
        elif t == "say":
            sk = str(obj.get("say") or "")
            body = str(
                obj.get("content") if obj.get("content") is not None else obj.get("text") or ""
            )
            if sk in ("user_feedback", "task"):
                txt = cleaner(body)
                if txt:
                    first_user = first_user or txt
                    last_user = txt
                    last_role = "user"
                    n += 1
                    if full:
                        transcript.append({"role": "user", "text": txt})
            elif sk in ("text", "completion_result") and body.strip():
                last_assistant = body.strip()
                last_role = "assistant"
                n += 1
                if full:
                    transcript.append({"role": "assistant", "text": last_assistant})

    if full:
        transcript = transcript[-400:]

    return Session(
        agent=agent,
        id=sid,
        title=_title(stored_title or first_user) or "Untitled session",
        workspace=ws,
        path=str(f),
        created_at=created_at,
        updated_at=updated_at,
        messages=n,
        status=_status(updated_at, last_role == "user"),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        source="cli",
        resumable=True,
        transcript=transcript,
        timeline=history(agent, rows, cleaner) if full else [],
    )


def _iter_flat_session_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for candidate_dir in (root / "sessions", root / "transcripts", root):
        if not candidate_dir.is_dir():
            continue
        for pat in ("*.jsonl", "*.json"):
            for f in candidate_dir.glob(pat):
                if f.is_file() and f.name.lower() not in _CONFIG_JSON_NAMES:
                    files.append(f)
    return _unique_paths(files)


def _merge_unique_sessions(items: list[Session], limit: int) -> list[Session]:
    by_id: dict[str, Session] = {}
    for s in items:
        cur = by_id.get(s.id)
        if cur is None or (s.updated_at, s.messages) > (cur.updated_at, cur.messages):
            by_id[s.id] = s
    out = sorted(by_id.values(), key=lambda s: -s.updated_at)
    return out[:limit]


def _opencode_sessions(limit: int, workspace: str | None) -> list[Session]:
    found: list[Session] = []
    for root in _opencode_roots():
        if not root.is_dir():
            continue
        for db_name in ("opencode.db",):
            db = root / db_name
            if db.is_file():
                found.extend(_sqlite_sessions(db, "opencode", limit, workspace, full=False))
        for db in root.glob("*.db"):
            if db.name != "opencode.db":
                found.extend(_sqlite_sessions(db, "opencode", limit, workspace, full=False))
        storage = root / "storage"
        sess_root = storage / "session"
        if sess_root.is_dir():
            projects: dict[str, str] = {}
            if (storage / "project").is_dir():
                for pf in (storage / "project").glob("*.json"):
                    pd = _safe_json(pf)
                    if isinstance(pd, dict) and pd.get("id") and pd.get("worktree"):
                        projects[str(pd["id"])] = str(pd["worktree"])
            sfiles = list(sess_root.rglob("*.json"))
            sfiles.sort(key=lambda p: -p.stat().st_mtime)
            candidates = sfiles if workspace else sfiles[: max(limit * 2, 20)]
            for sf in candidates:
                s = _opencode_legacy_session(sf, storage, projects, full=False)
                if s is None or (
                    workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
                ):
                    continue
                found.append(s)
        flat = _iter_flat_session_files(root)
        flat.sort(key=lambda p: -p.stat().st_mtime)
        for ff in flat if workspace else flat[: max(limit * 2, 20)]:
            s = _json_or_jsonl_session(ff, "opencode", full=False)
            if s is None or (
                workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
            ):
                continue
            found.append(s)
    return _merge_unique_sessions(found, limit)


def _opencode_read_session(session_id: str) -> Session | None:
    for root in _opencode_roots():
        if not root.is_dir():
            continue
        for db in [
            root / "opencode.db",
            *[p for p in root.glob("*.db") if p.name != "opencode.db"],
        ]:
            if db.is_file():
                rows = _sqlite_sessions(db, "opencode", 1, None, session_id=session_id, full=True)
                if rows:
                    return rows[0]
        storage = root / "storage"
        sess_root = storage / "session"
        if sess_root.is_dir():
            projects: dict[str, str] = {}
            if (storage / "project").is_dir():
                for pf in (storage / "project").glob("*.json"):
                    pd = _safe_json(pf)
                    if isinstance(pd, dict) and pd.get("id") and pd.get("worktree"):
                        projects[str(pd["id"])] = str(pd["worktree"])
            for sf in sess_root.rglob(f"{session_id}.json"):
                if sf.is_file():
                    return _opencode_legacy_session(sf, storage, projects, full=True)
            for sf in sess_root.rglob("*.json"):
                meta = _safe_json(sf)
                if isinstance(meta, dict) and str(meta.get("id") or "") == session_id:
                    return _opencode_legacy_session(sf, storage, projects, full=True)
        for ff in _iter_flat_session_files(root):
            s = _json_or_jsonl_session(ff, "opencode", full=True)
            if s is not None and s.id == session_id:
                return s
    return None


def _kilocode_task_session(task_dir: Path, full: bool) -> Session | None:
    meta_file = task_dir / "task_metadata.json"
    api_file = task_dir / "api_conversation_history.json"
    ui_file = task_dir / "ui_messages.json"
    if not any(f.is_file() for f in (api_file, ui_file, meta_file)):
        return None

    mtimes: list[float] = []
    ctimes: list[float] = []
    for f in (meta_file, api_file, ui_file):
        if f.is_file():
            try:
                st = f.stat()
                mtimes.append(st.st_mtime)
                ctimes.append(st.st_ctime)
            except OSError:
                pass
    if not mtimes:
        return None

    meta = _safe_json(meta_file) if meta_file.is_file() else {}
    if not isinstance(meta, dict):
        meta = {}
    api_msgs = _safe_json(api_file) if api_file.is_file() else []
    if not isinstance(api_msgs, list):
        api_msgs = []
    ui_msgs = _safe_json(ui_file) if ui_file.is_file() else []
    if not isinstance(ui_msgs, list):
        ui_msgs = []

    sid = str(meta.get("id") or meta.get("taskId") or task_dir.name)
    ws = str(meta.get("workspace") or meta.get("cwd") or meta.get("directory") or "")
    stored_title = str(meta.get("title") or meta.get("task") or "")
    created_at = _ts_seconds(meta.get("createdAt") or meta.get("ts"), min(ctimes))
    updated_at = _ts_seconds(meta.get("updatedAt"), max(mtimes))

    first_user = last_user = last_assistant = last_role = ""
    n = 0
    transcript: list[dict[str, Any]] = []
    timeline_rows: list[dict[str, Any]] = []

    for msg in api_msgs:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        timeline_rows.append(msg)
        content = msg.get("content")
        raw_text = _content_text(content)
        if role == "user":
            if not ws:
                ws = _extract_kilo_cwd(raw_text)
            cleaned = _clean_kilo(raw_text)
            if not cleaned:
                continue
            first_user = first_user or cleaned
            last_user = cleaned
            last_role = "user"
            n += 1
            if full:
                transcript.append({"role": "user", "text": cleaned})
        else:
            txt = raw_text.strip()
            if not txt:
                continue
            last_assistant = txt
            last_role = "assistant"
            n += 1
            if full:
                transcript.append({"role": "assistant", "text": txt})

    if ui_msgs:
        ui_ts = [
            _ts_seconds(u.get("ts"), 0.0)
            for u in ui_msgs
            if isinstance(u, dict) and u.get("ts") is not None
        ]
        if ui_ts:
            created_at = min([t for t in ui_ts if t > 0] or [created_at])
        if not api_msgs:
            for u in ui_msgs:
                if not isinstance(u, dict):
                    continue
                say_kind = str(u.get("say") or "")
                body = str(u.get("text") or u.get("content") or "")
                if not body.strip():
                    continue
                if say_kind in ("task", "user_feedback"):
                    if not ws:
                        ws = _extract_kilo_cwd(body)
                    cleaned = _clean_kilo(body)
                    if cleaned:
                        timeline_rows.append({"type": "say", "say": say_kind, "text": body})
                        first_user = first_user or cleaned
                        last_user = cleaned
                        last_role = "user"
                        n += 1
                        if full:
                            transcript.append({"role": "user", "text": cleaned})
                elif say_kind in ("text", "completion_result"):
                    timeline_rows.append({"type": "say", "say": say_kind, "text": body})
                    last_assistant = body.strip()
                    last_role = "assistant"
                    n += 1
                    if full:
                        transcript.append({"role": "assistant", "text": last_assistant})

    if full:
        transcript = transcript[-400:]

    source = (
        "vscode"
        if "kilocode.kilo-code" in task_dir.parts or "globalStorage" in task_dir.parts
        else "cli"
    )
    return Session(
        agent="kilocode",
        id=sid,
        title=_title(stored_title or first_user) or "Untitled session",
        workspace=ws,
        path=str(task_dir),
        created_at=created_at,
        updated_at=updated_at,
        messages=n,
        status=_status(updated_at, last_role == "user"),
        last_user=_title(last_user, 160),
        last_assistant=_title(last_assistant, 160),
        source=source,
        resumable=True,
        transcript=transcript,
        timeline=history("kilocode", timeline_rows, _clean_kilo) if full else [],
    )


def _kilocode_task_dirs(root: Path) -> list[Path]:
    dirs: list[Path] = []
    direct = root / "tasks"
    if direct.is_dir():
        dirs.extend(p for p in direct.iterdir() if p.is_dir())
    projects = root / "projects"
    if projects.is_dir():
        for proj in projects.iterdir():
            if (proj / "tasks").is_dir():
                dirs.extend(p for p in (proj / "tasks").iterdir() if p.is_dir())
    return dirs


def _kilocode_sessions(limit: int, workspace: str | None) -> list[Session]:
    found: list[Session] = []
    for root in _kilocode_roots():
        if not root.is_dir():
            continue
        tdirs = _kilocode_task_dirs(root)
        tdirs.sort(key=lambda p: -p.stat().st_mtime)
        for td in tdirs if workspace else tdirs[: max(limit * 2, 20)]:
            s = _kilocode_task_session(td, full=False)
            if s is None or (
                workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
            ):
                continue
            found.append(s)
        for db in root.glob("*.db"):
            found.extend(_sqlite_sessions(db, "kilocode", limit, workspace, full=False))
        flat = _iter_flat_session_files(root)
        flat.sort(key=lambda p: -p.stat().st_mtime)
        for ff in flat if workspace else flat[: max(limit * 2, 20)]:
            s = _json_or_jsonl_session(ff, "kilocode", full=False)
            if s is None or (
                workspace and os.path.realpath(s.workspace or "") != os.path.realpath(workspace)
            ):
                continue
            found.append(s)
    return _merge_unique_sessions(found, limit)


def _kilocode_read_session(session_id: str) -> Session | None:
    for root in _kilocode_roots():
        if not root.is_dir():
            continue
        for td in _kilocode_task_dirs(root):
            if td.name == session_id:
                s = _kilocode_task_session(td, full=True)
                if s is not None:
                    return s
        for db in root.glob("*.db"):
            rows = _sqlite_sessions(db, "kilocode", 1, None, session_id=session_id, full=True)
            if rows:
                return rows[0]
        for ff in _iter_flat_session_files(root):
            s = _json_or_jsonl_session(ff, "kilocode", full=True)
            if s is not None and s.id == session_id:
                return s
    return None


# ---------------------------------------------------------------------- the public readers
def sessions(
    agent: str | None = None, limit: int = 30, workspace: str | None = None
) -> list[Session]:
    """Newest first, across the agents asked for (all when ``agent`` is None)."""
    limit = max(1, min(limit, 200))
    readers = {
        "cursor": _cursor_sessions,
        "codex": _codex_sessions,
        "claude": _claude_sessions,
        "dsh": _dsh_sessions,
        "opencode": _opencode_sessions,
        "kilocode": _kilocode_sessions,
    }
    picked = [agent] if agent else list(readers)
    out: list[Session] = []
    for a in picked:
        if a in readers:
            out.extend(readers[a](limit, workspace))
    out.sort(key=lambda s: -s.updated_at)
    return out[:limit]


def read_session(agent: str, session_id: str) -> Session | None:
    """One session with its transcript (the last 400 messages)."""
    session_id = session_id.strip()
    if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id:
        return None
    if agent == "cursor":
        root = sessions_root("cursor")
        if root.is_dir():
            for project in root.iterdir():
                f = project / "agent-transcripts" / session_id / f"{session_id}.jsonl"
                if f.is_file():
                    return _cursor_session(
                        f, _slug_to_path(project.name), _cursor_cli_meta(), full=True
                    )
    elif agent == "codex":
        root = sessions_root("codex")
        if root.is_dir():
            for f in root.rglob(f"rollout-*{session_id}.jsonl"):
                return _codex_session(f, full=True)
    elif agent == "claude":
        root = sessions_root("claude")
        if root.is_dir():
            for f in root.rglob(f"{session_id}.jsonl"):
                return _claude_session(f, full=True)
    elif agent == "dsh":
        # the session's own directory is named after its id: <slug>/<id>/session.v4.jsonl.zstd
        root = sessions_root("dsh")
        if root.is_dir():
            for project in root.iterdir():
                sdir = project / session_id
                for name in (DSH_SESSION_FILE, "session.jsonl"):
                    f = sdir / name
                    if f.is_file():
                        return _dsh_session(f, full=True)
    elif agent == "opencode":
        return _opencode_read_session(session_id)
    elif agent == "kilocode":
        return _kilocode_read_session(session_id)
    return None


__all__ = [
    "AGENTS",
    "AgentInfo",
    "Session",
    "detect",
    "read_session",
    "sessions",
    "sessions_root",
    "which",
]
