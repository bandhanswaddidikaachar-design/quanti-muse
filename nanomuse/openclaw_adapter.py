# SPDX-License-Identifier: MIT
"""Clean-room OpenClaw notification router: anti-fatigue tiers + spawn guard.

Independent implementation of the documented OpenClaw behaviour. No upstream
OpenClaw source is imported, copied or wrapped.

Three tiers decide what may interrupt a person:

``ROUTINE``
    Logged, never pushed. The person can read the log later.
``DIGEST``
    Queued and delivered as one batched flush; many events, one notification.
``URGENT_APPROVAL``
    Pushed immediately — the only tier allowed to interrupt.

Subagents are bounded by ``max_depth = 2`` and may never request a tool their
parent did not already hold (no escalation). Violations raise ``PermissionError``.

Pure Python standard library.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

ROUTINE = "ROUTINE"
DIGEST = "DIGEST"
URGENT_APPROVAL = "URGENT_APPROVAL"
TIERS = (ROUTINE, DIGEST, URGENT_APPROVAL)
MAX_DEPTH = 2


def _tier(tier: str) -> str:
    value = str(tier or "").strip().upper()
    if value not in TIERS:
        raise ValueError(f"unknown notification tier: {tier!r} (expected one of {', '.join(TIERS)})")
    return value


@dataclass(slots=True)
class Notification:
    """One emitted notification."""

    id: str
    owner_id: str
    tier: str
    title: str
    summary: str
    created_at: float
    pushed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner_id": self.owner_id,
            "tier": self.tier,
            "title": self.title,
            "summary": self.summary,
            "created_at": self.created_at,
            "pushed": self.pushed,
        }


@dataclass
class _OwnerState:
    counts: dict[str, int] = field(
        default_factory=lambda: {ROUTINE: 0, DIGEST: 0, URGENT_APPROVAL: 0}
    )
    pending_digest: list[Notification] = field(default_factory=list)
    pushes: list[Notification] = field(default_factory=list)
    routine_log: list[Notification] = field(default_factory=list)
    suppressed: int = 0
    flushed_batches: int = 0


class OpenClawRouter:
    """Anti-fatigue router with a hard subagent depth/tool guard."""

    def __init__(
        self,
        max_depth: int = MAX_DEPTH,
        clock: Callable[[], float] | None = None,
    ) -> None:
        depth = int(max_depth)
        if depth < 1:
            raise ValueError("max_depth must be at least 1")
        self.max_depth = depth
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._owners: dict[str, _OwnerState] = {}
        self._counter = 0
        self._spawns = 0

    # ------------------------------------------------------------- internals
    @staticmethod
    def _owner(owner_id: str) -> str:
        owner = str(owner_id or "").strip()
        if not owner:
            raise ValueError("owner_id must not be empty")
        return owner

    def _state(self, owner_id: str) -> _OwnerState:
        return self._owners.setdefault(owner_id, _OwnerState())

    def _notification(
        self, owner_id: str, tier: str, title: str, summary: str, pushed: bool
    ) -> Notification:
        self._counter += 1
        digest = hashlib.sha256(
            f"{owner_id}\x00{tier}\x00{title}\x00{self._counter}".encode()
        ).hexdigest()
        return Notification(
            id=f"ntf_{digest[:12]}",
            owner_id=owner_id,
            tier=tier,
            title=title,
            summary=summary,
            created_at=float(self._clock()),
            pushed=pushed,
        )

    # ------------------------------------------------------------- emit
    def emit(
        self,
        owner_id: str,
        tier: str,
        title: str,
        summary: str = "",
    ) -> dict[str, Any]:
        """Emit one notification; the tier decides whether it may push."""
        owner = self._owner(owner_id)
        normalized = _tier(tier)
        heading = str(title or "").strip()
        if not heading:
            raise ValueError("title must not be empty")
        body = str(summary or "").strip()

        with self._lock:
            state = self._state(owner)
            state.counts[normalized] += 1

            if normalized == ROUTINE:
                note = self._notification(owner, normalized, heading, body, pushed=False)
                state.routine_log.append(note)
                state.suppressed += 1
                return {
                    "notification": note.to_dict(),
                    "tier": normalized,
                    "pushed": False,
                    "push": None,
                    "queued": len(state.pending_digest),
                    "suppressed": True,
                }

            if normalized == DIGEST:
                note = self._notification(owner, normalized, heading, body, pushed=False)
                state.pending_digest.append(note)
                return {
                    "notification": note.to_dict(),
                    "tier": normalized,
                    "pushed": False,
                    "push": None,
                    "queued": len(state.pending_digest),
                    "suppressed": False,
                }

            note = self._notification(owner, normalized, heading, body, pushed=True)
            state.pushes.append(note)
            return {
                "notification": note.to_dict(),
                "tier": normalized,
                "pushed": True,
                "push": note.to_dict(),
                "queued": len(state.pending_digest),
                "suppressed": False,
            }

    # ------------------------------------------------------------- digest
    def pending_digest(self, owner_id: str) -> int:
        owner = self._owner(owner_id)
        with self._lock:
            return len(self._state(owner).pending_digest)

    def flush_digest(self, owner_id: str) -> dict[str, Any]:
        """Deliver every queued DIGEST notification as exactly one push."""
        owner = self._owner(owner_id)
        with self._lock:
            state = self._state(owner)
            if not state.pending_digest:
                return {"pushed": False, "count": 0, "notification": None, "items": []}
            items = state.pending_digest
            state.pending_digest = []
            titles = [f"{n.title}: {n.summary}" if n.summary else n.title for n in items]
            count = len(items)
            heading = f"{count} update" + ("" if count == 1 else "s")
            note = self._notification(
                owner, DIGEST, heading, " · ".join(titles), pushed=False
            )
            note.pushed = True
            state.pushes.append(note)
            state.flushed_batches += 1
            return {
                "pushed": True,
                "count": count,
                "notification": note.to_dict(),
                "items": [n.to_dict() for n in items],
            }

    # ------------------------------------------------------------- reads
    def push_log(self, owner_id: str) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        with self._lock:
            return [n.to_dict() for n in self._state(owner).pushes]

    def routine_log(self, owner_id: str) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        with self._lock:
            return [n.to_dict() for n in self._state(owner).routine_log]

    # ------------------------------------------------------------- spawn guard
    def spawn_subagent(
        self,
        parent_depth: int,
        allowed_tools: Iterable[str],
        requested_tools: Iterable[str],
    ) -> dict[str, Any]:
        """Authorise a child subagent, or raise ``PermissionError``.

        * ``parent_depth`` must be below ``max_depth`` (2 by default);
        * the requested tools must be a subset of the parent's tools.
        """
        try:
            depth = int(parent_depth)
        except (TypeError, ValueError) as exc:
            raise ValueError("parent_depth must be an integer") from exc
        if depth < 0:
            raise ValueError("parent_depth must not be negative")

        parent_tools = {str(t) for t in allowed_tools}
        requested = {str(t) for t in requested_tools}

        if depth >= self.max_depth:
            raise PermissionError(
                f"subagent depth limit reached: parent depth {depth} is not below max_depth {self.max_depth}"
            )
        escalated = sorted(requested - parent_tools)
        if escalated:
            raise PermissionError(
                "subagent tool escalation refused: " + ", ".join(escalated)
            )

        with self._lock:
            self._spawns += 1
            child_depth = depth + 1
            return {
                "allowed": True,
                "child_depth": child_depth,
                "max_depth": self.max_depth,
                "tools": sorted(requested),
                "escalated": [],
                "spawns": self._spawns,
            }

    # ------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        with self._lock:
            owners: dict[str, Any] = {}
            for owner, state in self._owners.items():
                owners[owner] = {
                    "emitted": dict(state.counts),
                    "pushed": len(state.pushes),
                    "pending_digest": len(state.pending_digest),
                    "routine_suppressed": state.suppressed,
                    "flushed_batches": state.flushed_batches,
                }
            spawns = self._spawns
        return {
            "max_depth": self.max_depth,
            "tiers": list(TIERS),
            "engine": "openclaw-cleanroom-v1",
            "owners": owners,
            "spawns": spawns,
        }


__all__ = [
    "DIGEST",
    "MAX_DEPTH",
    "Notification",
    "OpenClawRouter",
    "ROUTINE",
    "TIERS",
    "URGENT_APPROVAL",
]
