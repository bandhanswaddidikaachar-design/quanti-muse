# SPDX-License-Identifier: MIT
"""Clean-room Hermes Agent memory bridge: tenant-isolated hybrid recall.

This module is an independent implementation of a small, deterministic memory
service. It does not import, copy or wrap any upstream Hermes Agent code; it only
implements the documented behaviour: per-tenant storage with topic supersede,
hybrid TF-IDF + recency recall, and Markdown/procedural skill matching.

Isolation rules (the whole point of the adapter):

* every record is owned by exactly one ``owner_id``;
* the document frequencies used for IDF are counted **inside that owner's**
  corpus only, so a weight never depends on another tenant's data;
* ``recall`` filters by ``owner_id`` before scoring and never returns ids,
  snippets or scores belonging to another owner.

Pure Python standard library. No network, no disk writes, no threads beyond the
in-process lock.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_CONTENT_CHARS = 20_000
MAX_QUERY_CHARS = 2_000
DEFAULT_HALF_LIFE_S = 7 * 24 * 3600.0
_W_LEXICAL = 0.72
_W_RECENCY = 0.18
_W_IMPORTANCE = 0.10

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u0900-\u097f]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "do",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "hai",
        "he",
        "ho",
        "ka",
        "ke",
        "ki",
        "ko",
        "kya",
        "me",
        "mein",
        "na",
        "par",
        "se",
        "tha",
        "the",
        "ye",
        "yeh",
    }
)


def tokenize(text: str) -> list[str]:
    """Lower-case terms, Latin words/numbers and Devanagari runs, stopwords removed."""
    if not text:
        return []
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


def _idf_map(df: dict[str, int], total: int) -> dict[str, float]:
    """Smoothed IDF for one corpus; a term absent from it is simply not weighted."""
    return {term: math.log((total + 1.0) / (count + 1.0)) + 1.0 for term, count in df.items()}


def _vector(tokens: Sequence[str], idf: dict[str, float]) -> dict[str, float]:
    """TF-IDF vector, L2-normalised; unknown terms contribute nothing."""
    if not tokens:
        return {}
    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    total = float(len(tokens))
    vec: dict[str, float] = {}
    for token, count in counts.items():
        weight = idf.get(token)
        if weight is None:
            continue
        vec[token] = (count / total) * weight
    norm = math.sqrt(sum(value * value for value in vec.values()))
    if norm <= 0.0:
        return {}
    return {token: value / norm for token, value in vec.items()}


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(value * b.get(token, 0.0) for token, value in a.items())


@dataclass(slots=True)
class MemoryRecord:
    """One memory, owned by one tenant."""

    id: str
    owner_id: str
    content: str
    category: str
    topic_key: str | None
    importance: float
    created_at: float
    tokens: tuple[str, ...]
    superseded_by: str | None = None

    def to_dict(self, score: float | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "owner_id": self.owner_id,
            "content": self.content,
            "category": self.category,
            "topic_key": self.topic_key,
            "importance": self.importance,
            "created_at": self.created_at,
            "superseded_by": self.superseded_by,
        }
        if score is not None:
            out["score"] = round(score, 6)
        return out


@dataclass(slots=True)
class SkillRecord:
    """One procedural (Markdown) skill; shared library, not tenant data."""

    name: str
    description: str
    content: str
    tags: tuple[str, ...] = ()
    tokens: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self, score: float | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "tags": list(self.tags),
            "excerpt": self.content[:280],
        }
        if score is not None:
            out["score"] = round(score, 6)
        return out


class HermesMemoryBridge:
    """Tenant-isolated hybrid memory + procedural skill matcher.

    ``clock`` is injectable so tests (and replays) are deterministic.
    """

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._records: dict[str, list[MemoryRecord]] = {}
        self._skills: list[SkillRecord] = []
        self._counter = 0

    # ------------------------------------------------------------- internals
    def _next_id(self, owner_id: str, content: str) -> str:
        self._counter += 1
        digest = hashlib.sha256(f"{owner_id}\x00{content}\x00{self._counter}".encode()).hexdigest()
        return f"mem_{digest[:16]}"

    @staticmethod
    def _owner(owner_id: str) -> str:
        owner = str(owner_id or "").strip()
        if not owner:
            raise ValueError("owner_id must not be empty")
        return owner

    def _owner_records(self, owner_id: str) -> list[MemoryRecord]:
        self._owner(owner_id)
        return self._records.get(owner_id, [])

    # ------------------------------------------------------------- remember
    def remember(
        self,
        owner_id: str,
        content: str,
        category: str = "fact",
        topic_key: str | None = None,
        importance: float = 0.6,
    ) -> dict[str, Any]:
        """Store a memory for ``owner_id``.

        A non-empty ``topic_key`` supersedes that owner's previous active memory
        with the same key; the old record is kept for history but never recalled.
        """
        owner = self._owner(owner_id)
        text = str(content or "").strip()
        if not text:
            raise ValueError("content must not be empty")
        text = text[:MAX_CONTENT_CHARS]
        cat = str(category or "fact").strip() or "fact"
        topic = str(topic_key).strip() if topic_key else None
        weight = float(importance)
        if not math.isfinite(weight):
            raise ValueError("importance must be a finite number")
        weight = max(0.0, min(1.0, weight))

        with self._lock:
            record = MemoryRecord(
                id=self._next_id(owner, text),
                owner_id=owner,
                content=text,
                category=cat,
                topic_key=topic,
                importance=weight,
                created_at=float(self._clock()),
                tokens=tuple(tokenize(text)),
            )
            superseded: list[str] = []
            if topic:
                for old in self._records.get(owner, []):
                    if old.topic_key == topic and old.superseded_by is None:
                        old.superseded_by = record.id
                        superseded.append(old.id)
            self._records.setdefault(owner, []).append(record)
            out = record.to_dict()
            out["superseded"] = superseded
            return out

    # ------------------------------------------------------------- recall
    def recall(self, owner_id: str, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Hybrid TF-IDF + recency recall, strictly inside one tenant."""
        owner = self._owner(owner_id)
        q = str(query or "")[:MAX_QUERY_CHARS]
        try:
            top = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            top = 8

        with self._lock:
            records = [r for r in self._records.get(owner, []) if r.superseded_by is None]
            if not records:
                return []
            now = float(self._clock())

            # Document frequencies come from THIS owner's corpus only: no IDF leakage.
            df: dict[str, int] = {}
            for record in records:
                for term in set(record.tokens):
                    df[term] = df.get(term, 0) + 1
            idf = _idf_map(df, len(records))
            query_vec = _vector(tokenize(q), idf)

            scored: list[tuple[float, MemoryRecord]] = []
            for record in records:
                lexical = _cosine(query_vec, _vector(record.tokens, idf)) if query_vec else 0.0
                age = now - record.created_at
                if age < 0:
                    age = 0.0
                recency = 0.5 ** (age / DEFAULT_HALF_LIFE_S)
                score = (
                    _W_LEXICAL * lexical
                    + _W_RECENCY * recency
                    + _W_IMPORTANCE * record.importance
                )
                if query_vec and lexical <= 0.0:
                    # Nothing in common with the question: a recency hit only.
                    score *= 0.25
                scored.append((score, record))

            scored.sort(key=lambda pair: (pair[0], pair[1].created_at), reverse=True)
            return [record.to_dict(score) for score, record in scored[:top]]

    def history(self, owner_id: str, topic_key: str | None = None) -> list[dict[str, Any]]:
        """Every record for an owner (superseded ones included), oldest first."""
        owner = self._owner(owner_id)
        with self._lock:
            rows = list(self._records.get(owner, []))
        if topic_key is not None:
            rows = [r for r in rows if r.topic_key == topic_key]
        rows.sort(key=lambda r: r.created_at)
        return [r.to_dict() for r in rows]

    def forget(self, owner_id: str, memory_id: str) -> bool:
        owner = self._owner(owner_id)
        with self._lock:
            rows = self._records.get(owner, [])
            for index, record in enumerate(rows):
                if record.id == memory_id:
                    rows.pop(index)
                    return True
        return False

    def count(self, owner_id: str, *, active_only: bool = True) -> int:
        owner = self._owner(owner_id)
        with self._lock:
            rows = self._records.get(owner, [])
            if active_only:
                rows = [r for r in rows if r.superseded_by is None]
            return len(rows)

    # ------------------------------------------------------------- skills
    def register_skill(
        self,
        name: str,
        content: str,
        description: str = "",
        tags: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Add or replace a procedural skill (Markdown body is expected)."""
        skill_name = str(name or "").strip()
        body = str(content or "").strip()
        if not skill_name:
            raise ValueError("skill name must not be empty")
        if not body:
            raise ValueError("skill content must not be empty")
        tag_tuple = tuple(str(t).strip() for t in tags if str(t).strip())
        skill = SkillRecord(
            name=skill_name,
            description=str(description or "").strip(),
            content=body[:MAX_CONTENT_CHARS],
            tags=tag_tuple,
            tokens=tuple(
                tokenize(
                    " ".join([skill_name, str(description or ""), body, " ".join(tag_tuple)])
                )
            ),
        )
        with self._lock:
            self._skills = [s for s in self._skills if s.name != skill_name]
            self._skills.append(skill)
        return skill.to_dict()

    def load_skills_from_dir(self, directory: str | Path) -> int:
        """Register every ``*.md`` file in a folder (first heading is its name)."""
        root = Path(directory)
        if not root.is_dir():
            return 0
        loaded = 0
        for path in sorted(root.glob("*.md")):
            try:
                text = path.read_text("utf-8", "replace")
            except OSError:
                continue
            first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), path.stem)
            name = first_line.lstrip("#").strip() or path.stem
            self.register_skill(name=name or path.stem, content=text)
            loaded += 1
        return loaded

    def match_skills(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Match the query against registered skills (global library, not tenant data)."""
        q = str(query or "")[:MAX_QUERY_CHARS]
        try:
            top = max(1, min(int(limit), 50))
        except (TypeError, ValueError):
            top = 5
        with self._lock:
            skills = list(self._skills)
        if not skills:
            return []

        df: dict[str, int] = {}
        for skill in skills:
            for term in set(skill.tokens):
                df[term] = df.get(term, 0) + 1
        idf = _idf_map(df, len(skills))
        query_vec = _vector(tokenize(q), idf)

        scored: list[tuple[float, SkillRecord]] = []
        for skill in skills:
            lexical = _cosine(query_vec, _vector(skill.tokens, idf)) if query_vec else 0.0
            if query_vec and lexical <= 0.0:
                continue
            scored.append((lexical, skill))
        scored.sort(key=lambda pair: (pair[0], pair[1].name), reverse=True)
        return [skill.to_dict(score) for score, skill in scored[:top]]

    # ------------------------------------------------------------- stats
    def stats(self) -> dict[str, Any]:
        with self._lock:
            owners = {
                owner: {
                    "total": len(rows),
                    "active": sum(1 for r in rows if r.superseded_by is None),
                }
                for owner, rows in self._records.items()
            }
            skills = len(self._skills)
        return {
            "owners": owners,
            "owner_count": len(owners),
            "skills": skills,
            "engine": "hermes-cleanroom-v1",
        }

    def clear(self, owner_id: str | None = None) -> None:
        with self._lock:
            if owner_id is None:
                self._records.clear()
            else:
                self._records.pop(self._owner(owner_id), None)


__all__ = [
    "HermesMemoryBridge",
    "MemoryRecord",
    "SkillRecord",
    "tokenize",
]
