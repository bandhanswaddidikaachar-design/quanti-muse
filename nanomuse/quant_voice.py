# SPDX-License-Identifier: Apache-2.0
"""Clean-room QuantVoice: duplex voice sessions with permissive engines only.

Independent implementation of the QuantVoice session contract. No upstream voice
product source is imported, copied or wrapped.

Policy enforced here (not by configuration):

* **Permissive engines only.** ASR may be ``qwen3-asr`` or ``browser-native``;
  TTS may be ``qwen3-tts``, ``voxcpm``, ``ming-3.0-tts`` or ``browser-native``.
  Non-commercial / ``NOASSERTION`` engines (``fish-speech``, ``omnivoice``,
  ``index-tts``) and anything else outside the allowlist raise ``ValueError``.
* **Strict privacy.** ``retain_mic_audio`` is ``False`` by default and this
  manager never stores microphone audio. Only the transcript of a turn is kept.
* **No unauthorised voice cloning.** ``register_consent`` refuses
  ``is_public_figure=True`` for every voice id, the built-in ``preset:*`` voices
  included. Only the curated presets exist; a cloned voice needs explicit consent.
* **Provenance.** Every assistant spoken turn carries a deterministic
  ``quantvoice:v1:<sha256>`` watermark derived from the session, voice and text.

Pure Python standard library.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

ASR_ENGINES = ("qwen3-asr", "browser-native")
TTS_ENGINES = ("qwen3-tts", "voxcpm", "ming-3.0-tts", "browser-native")
DENIED_ENGINES = frozenset({"fish-speech", "omnivoice", "index-tts"})
CURATED_PRESETS = frozenset({"preset:nova", "preset:aria", "preset:rohan", "preset:priya"})
WATERMARK_PREFIX = "quantvoice:v1:"
DEFAULT_VOICE = "preset:nova"
MAX_TEXT_CHARS = 8_000

# Devices, in the words English, Hindi and Hinglish actually use.
_DEVICE_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "phone",
        ("phone", "mobile", "cell", "smartphone", "फोन", "फ़ोन", "मोबाइल", "सेल"),
    ),
    (
        "pc",
        (
            "pc",
            "laptop",
            "desktop",
            "computer",
            "mac",
            "macbook",
            "windows",
            "कंप्यूटर",
            "लैपटॉप",
            "कम्प्यूटर",
        ),
    ),
    ("tablet", ("tablet", "ipad", "टैबलेट")),
)

# Actions, longest phrase first so "check karo" wins over "check".
_ACTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("open", ("open", "kholo", "khol", "kholna", "launch", "खोलो", "खोल", "खोलिए", "start")),
    (
        "check",
        ("check karo", "check", "dekho", "dekh", "status", "show", "batao", "देखो", "देख", "बताओ"),
    ),
    ("send", ("send", "bhejo", "bhej", "भेजो", "भेज", "milao", "मिलाओ")),
    ("play", ("play", "bajao", "बजाओ", "चलाओ", "chalao")),
    ("search", ("search", "dhoondo", "dhoond", "find", "khoj", "ढूंढो", "खोजो")),
    ("call", ("call", "dial", "कॉल")),
    ("close", ("close", "band", "बंद", "stop", "ruko", "रुको")),
)

# Targets, longest key first so "quantmail" is not read as "mail".
_TARGETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("quantmail", ("quantmail", "quant mail", "मेल", "mail")),
    ("quantgit", ("quantgit", "quant git", "github", "git")),
    ("quantzing", ("quantzing", "quant zing")),
    ("quantnote", ("quantnote", "quant note")),
    ("quanter", ("quanter",)),
    ("calendar", ("calendar", "कैलेंडर")),
    ("whatsapp", ("whatsapp", "व्हाट्सएप")),
    ("music", ("music", "gana", "gaana", "song", "गाना", "संगीत")),
    ("youtube", ("youtube", "यूट्यूब")),
    ("camera", ("camera", "कैमरा")),
    ("settings", ("settings", "setting", "सेटिंग", "सेटिंग्स")),
)

_TARGET_NAMES = {
    "quantmail": "QuantMail",
    "quantgit": "QuantGit",
    "quantzing": "QuantZing",
    "quantnote": "QuantNote",
    "quanter": "Quanter",
    "calendar": "Calendar",
    "whatsapp": "WhatsApp",
    "music": "music",
    "youtube": "YouTube",
    "camera": "Camera",
    "settings": "Settings",
}
_ACTION_PHRASES = {
    "open": "Opening",
    "check": "Checking",
    "send": "Sending that through",
    "play": "Playing",
    "search": "Searching",
    "call": "Calling",
    "close": "Closing",
}
_DEVICE_NAMES = {"phone": "phone", "pc": "PC", "tablet": "tablet"}


def detect_device_intent(text: str) -> dict[str, Any]:
    """Detect a voice-to-device intent in English, Hindi or Hinglish.

    ``"phone pe QuantMail kholo"`` and ``"@PC check git"`` both resolve to a
    device, an action and a target. Anything else is not a device intent.
    """
    raw = str(text or "").strip()
    lowered = raw.lower()
    # "@PC" style addressing: the at-sign is not part of any keyword.
    haystack = lowered.replace("@", " ").replace("पर", " ")

    device: str | None = None
    device_hits: list[str] = []
    for name, words in _DEVICE_WORDS:
        for word in words:
            if re.search(
                rf"(?<![a-z0-9\u0900-\u097f]){re.escape(word)}(?![a-z0-9\u0900-\u097f])", haystack
            ):
                device = device or name
                device_hits.append(word)
                break

    action: str | None = None
    action_hit = ""
    for name, words in _ACTIONS:
        for word in words:
            if word in haystack:
                action = name
                action_hit = word
                break
        if action:
            break

    target: str | None = None
    target_hit = ""
    for name, words in _TARGETS:
        for word in words:
            if word in haystack:
                target = name
                target_hit = word
                break
        if target:
            break

    addressed = raw.startswith("@") and bool(device)
    is_intent = bool(device) and (bool(action) or bool(target) or addressed)

    confidence = 0.0
    if device:
        confidence += 0.4
    if action:
        confidence += 0.3
    if target:
        confidence += 0.3
    if addressed and not (action or target):
        confidence += 0.1
    confidence = round(min(1.0, confidence), 2) if is_intent else 0.0

    return {
        "is_device_intent": is_intent,
        "device": device,
        "action": action,
        "target": target,
        "matched": {
            "device": device_hits[0] if device_hits else "",
            "action": action_hit,
            "target": target_hit,
        },
        "confidence": confidence,
        "language": (
            "hi"
            if re.search(r"[\u0900-\u097f]", raw)
            else (
                "hinglish"
                if re.search(r"\b(kholo|dekho|bhejo|bajao|dhoondo|karo|pe|par)\b", lowered)
                else "en"
            )
        ),
        "text": raw,
    }


def _engine(kind: str, value: str, allowlist: Sequence[str]) -> str:
    engine = str(value or "").strip().lower()
    if not engine:
        raise ValueError(f"{kind} engine must not be empty")
    if engine in DENIED_ENGINES:
        raise ValueError(
            f"{kind} engine {engine!r} is non-commercial / NOASSERTION and is not permitted; "
            f"use one of {', '.join(allowlist)}"
        )
    if engine not in allowlist:
        raise ValueError(
            f"{kind} engine {engine!r} is not in the permissive allowlist ({', '.join(allowlist)})"
        )
    return engine


@dataclass(slots=True)
class ConsentRecord:
    owner_id: str
    voice_id: str
    scope: str
    is_public_figure: bool
    granted_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "voice_id": self.voice_id,
            "scope": self.scope,
            "is_public_figure": self.is_public_figure,
            "granted_at": self.granted_at,
        }


@dataclass
class _Turn:
    role: str
    text: str
    index: int
    created_at: float
    watermark: str = ""
    interrupted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "text": self.text,
            "index": self.index,
            "created_at": self.created_at,
            "watermark": self.watermark,
            "interrupted": self.interrupted,
        }


@dataclass
class _Session:
    id: str
    owner_id: str
    voice_id: str
    asr_engine: str
    tts_engine: str
    retain_mic_audio: bool
    created_at: float
    turns: list[_Turn] = field(default_factory=list)
    barge_ins: int = 0
    interrupted_at: int | None = None
    closed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.id,
            "owner_id": self.owner_id,
            "voice_id": self.voice_id,
            "asr_engine": self.asr_engine,
            "tts_engine": self.tts_engine,
            "retain_mic_audio": self.retain_mic_audio,
            "audio_bytes_stored": 0,
            "created_at": self.created_at,
            "turn_count": len(self.turns),
            "barge_ins": self.barge_ins,
            "interrupted_at": self.interrupted_at,
            "closed": self.closed,
            "duplex": True,
        }


class QuantVoiceManager:
    """Duplex voice session manager with deterministic provenance."""

    def __init__(
        self,
        *,
        asr_engine: str = "qwen3-asr",
        tts_engine: str = "qwen3-tts",
        retain_mic_audio: bool = False,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._sessions: dict[str, _Session] = {}
        self._consents: dict[tuple[str, str], ConsentRecord] = {}
        self._counter = 0
        self.retain_mic_audio = bool(retain_mic_audio)
        # Validated at construction: a manager can never hold a denied engine.
        self.asr_engine = _engine("asr", asr_engine, ASR_ENGINES)
        self.tts_engine = _engine("tts", tts_engine, TTS_ENGINES)

    # ------------------------------------------------------------- internals
    @staticmethod
    def _owner(owner_id: str) -> str:
        owner = str(owner_id or "").strip()
        if not owner:
            raise ValueError("owner_id must not be empty")
        return owner

    def _next_session_id(self, owner_id: str) -> str:
        self._counter += 1
        digest = hashlib.sha256(f"{owner_id}\x00{self._counter}\x00{self._clock()}".encode())
        return f"qvs_{digest.hexdigest()[:16]}"

    def _session(self, session_id: str) -> _Session:
        session = self._sessions.get(str(session_id or ""))
        if session is None:
            raise KeyError(f"no such voice session: {session_id!r}")
        return session

    # ------------------------------------------------------------- consent
    def register_consent(
        self,
        owner_id: str,
        voice_id: str,
        scope: str,
        is_public_figure: bool = False,
    ) -> dict[str, Any]:
        """Record a voice-use consent, refusing public-figure cloning outright."""
        owner = self._owner(owner_id)
        voice = str(voice_id or "").strip()
        if not voice:
            raise ValueError("voice_id must not be empty")
        grant_scope = str(scope or "").strip()
        if not grant_scope:
            raise ValueError("scope must not be empty")

        if is_public_figure:
            raise PermissionError(
                f"voice cloning of a public figure is refused for {voice!r} "
                "(this includes every preset:* voice)"
            )
        if voice.startswith("preset:") and voice not in CURATED_PRESETS:
            raise ValueError(
                f"unknown preset voice {voice!r}; the curated presets are "
                + ", ".join(sorted(CURATED_PRESETS))
            )

        record = ConsentRecord(
            owner_id=owner,
            voice_id=voice,
            scope=grant_scope[:120],
            is_public_figure=False,
            granted_at=float(self._clock()),
        )
        with self._lock:
            self._consents[(owner, voice)] = record
        return record.to_dict()

    def has_consent(self, owner_id: str, voice_id: str) -> bool:
        owner = self._owner(owner_id)
        with self._lock:
            return (owner, str(voice_id or "").strip()) in self._consents

    def consent(self, owner_id: str, voice_id: str) -> dict[str, Any] | None:
        owner = self._owner(owner_id)
        with self._lock:
            record = self._consents.get((owner, str(voice_id or "").strip()))
        return record.to_dict() if record else None

    # ------------------------------------------------------------- sessions
    def start_session(
        self,
        owner_id: str,
        voice_id: str = DEFAULT_VOICE,
        *,
        asr_engine: str | None = None,
        tts_engine: str | None = None,
        retain_mic_audio: bool | None = None,
    ) -> dict[str, Any]:
        """Open a duplex session; engines are validated, audio is never retained."""
        owner = self._owner(owner_id)
        voice = str(voice_id or DEFAULT_VOICE).strip() or DEFAULT_VOICE
        asr = _engine("asr", asr_engine or self.asr_engine, ASR_ENGINES)
        tts = _engine("tts", tts_engine or self.tts_engine, TTS_ENGINES)

        with self._lock:
            if voice.startswith("preset:"):
                if voice not in CURATED_PRESETS:
                    raise ValueError(
                        f"unknown preset voice {voice!r}; the curated presets are "
                        + ", ".join(sorted(CURATED_PRESETS))
                    )
            elif (owner, voice) not in self._consents:
                raise PermissionError(
                    f"voice {voice!r} needs an explicit consent before it can speak "
                    "(register_consent first)"
                )
            retain = False
            session = _Session(
                id=self._next_session_id(owner),
                owner_id=owner,
                voice_id=voice,
                asr_engine=asr,
                tts_engine=tts,
                retain_mic_audio=retain,
                created_at=float(self._clock()),
            )
            self._sessions[session.id] = session
            return session.to_dict()

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            session = self._sessions.get(str(session_id or ""))
            if session is None:
                return None
            data = session.to_dict()
            data["turns"] = [t.to_dict() for t in session.turns][-40:]
        return data

    def close_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._session(session_id)
            session.closed = True
            return session.to_dict()

    # ------------------------------------------------------------- watermark
    def watermark(
        self,
        owner_id: str,
        voice_id: str,
        session_id: str,
        turn_index: int,
        text: str,
    ) -> str:
        """Deterministic provenance string for one assistant spoken turn."""
        payload = "\x00".join(
            [
                str(owner_id),
                str(voice_id),
                str(session_id),
                str(int(turn_index)),
                str(text or ""),
            ]
        )
        return WATERMARK_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:40]

    # ------------------------------------------------------------- turns
    def submit_turn(
        self,
        session_id: str,
        text: str,
        *,
        expected_owner: str | None = None,
        context: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Record the person's utterance and answer it in one duplex exchange.

        ``context`` is optional recalled memory text (from the Hermes bridge); it
        shapes the reply and is echoed back in ``context_used``.
        """
        utterance = str(text or "").strip()
        if not utterance:
            raise ValueError("text must not be empty")
        utterance = utterance[:MAX_TEXT_CHARS]

        with self._lock:
            session = self._session(session_id)
            if expected_owner is not None and session.owner_id != self._owner(expected_owner):
                raise PermissionError("voice session owner mismatch")
            if session.closed:
                raise ValueError("this voice session is closed")
            intent = detect_device_intent(utterance)
            recalled = [str(c).strip() for c in (context or []) if str(c).strip()][:3]
            reply = self._compose_reply(intent, recalled)

            turn_index = len(session.turns) // 2
            session.turns.append(
                _Turn(
                    role="user",
                    text=utterance,
                    index=turn_index,
                    created_at=float(self._clock()),
                )
            )
            mark = self.watermark(session.owner_id, session.voice_id, session.id, turn_index, reply)
            session.turns.append(
                _Turn(
                    role="assistant",
                    text=reply,
                    index=turn_index,
                    created_at=float(self._clock()),
                    watermark=mark,
                )
            )
            return {
                "session_id": session.id,
                "owner_id": session.owner_id,
                "voice_id": session.voice_id,
                "asr_engine": session.asr_engine,
                "tts_engine": session.tts_engine,
                "turn_index": turn_index,
                "reply": reply,
                "intent": intent,
                "watermark": mark,
                "context_used": recalled,
                "audio_bytes_stored": 0,
            }

    # ------------------------------------------------------------- interrupt
    def interrupt_session(
        self, session_id: str, *, expected_owner: str | None = None
    ) -> dict[str, Any]:
        """Instant barge-in: stop the assistant at the current turn."""
        with self._lock:
            session = self._session(session_id)
            if expected_owner is not None and session.owner_id != self._owner(expected_owner):
                raise PermissionError("voice session owner mismatch")
            pending = [t for t in session.turns if t.role == "assistant"][-1:]
            for turn in pending:
                turn.interrupted = True
            session.barge_ins += 1
            session.interrupted_at = len(session.turns) // 2
            return {
                "session_id": session.id,
                "interrupted": True,
                "barge_ins": session.barge_ins,
                "interrupted_at": session.interrupted_at,
                "active": not session.closed,
            }

    # ------------------------------------------------------------- reply text
    @staticmethod
    def _compose_reply(intent: dict[str, Any], recalled: list[str]) -> str:
        if intent.get("is_device_intent"):
            action = intent.get("action")
            target = intent.get("target")
            device = intent.get("device")
            target_name = _TARGET_NAMES.get(str(target or ""), "that")
            device_name = _DEVICE_NAMES.get(str(device or ""), "device")
            if action and target:
                phrase = _ACTION_PHRASES.get(str(action), "Working on")
                return f"{phrase} {target_name} on your {device_name}."
            if action:
                phrase = _ACTION_PHRASES.get(str(action), "Working on")
                return f"{phrase} it on your {device_name}."
            return f"On your {device_name}: {target_name}."
        if recalled:
            lead = recalled[0]
            if len(lead) > 180:
                lead = lead[:177] + "…"
            extra = f" (+{len(recalled) - 1} more)" if len(recalled) > 1 else ""
            return f"Here's what I remember: {lead}{extra}"
        return (
            "I'm listening. Speak in English, Hindi or Hinglish and I'll route it "
            "to the right device."
        )

    # ------------------------------------------------------------- stats
    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "engine": "quantvoice-cleanroom-v1",
                "sessions": len(self._sessions),
                "consents": len(self._consents),
                "asr_engines": list(ASR_ENGINES),
                "tts_engines": list(TTS_ENGINES),
                "denied_engines": sorted(DENIED_ENGINES),
                "curated_presets": sorted(CURATED_PRESETS),
                "retain_mic_audio": self.retain_mic_audio,
                "watermark_prefix": WATERMARK_PREFIX,
            }


__all__ = [
    "ASR_ENGINES",
    "CURATED_PRESETS",
    "DEFAULT_VOICE",
    "DENIED_ENGINES",
    "QuantVoiceManager",
    "TTS_ENGINES",
    "WATERMARK_PREFIX",
    "detect_device_intent",
]
