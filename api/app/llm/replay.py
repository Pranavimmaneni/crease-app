"""Record and replay of model turns (plan v3, W-6).

LLM_REPLAY = off (default) | record | replay.
- record: the real provider runs. Each model turn is also written to a file in LLM_REPLAY_DIR.
- replay: no model is called and no key is needed. Each turn comes from a file. A missing file is a
  ModelError (kind 'replay_missing'). It never falls back to a real model.
REPLAY_DELAY_S (seconds, default 0) is a wait before each replayed turn. Use it for load tests (W-24, W-37).

Key of a chat = sha256 of (role, system blocks, tool specs, user text). The file keeps the turns in order.
In the key only, "Today is YYYY-MM-DD." in the user text becomes "Today is <date>." (stats and text agents put
today's date there), so a recording made on one day replays on another day (W-39 demo). The model still gets the
real date when it records.
Turn N of a replayed chat is turn N of the recorded chat. Each turn also keeps a hash of the tool results
that came before it. When the hash differs in replay (other data), the app logs a warning and still replays;
the code checks every number, so a wrong number is not shown.
Key of a structured call = sha256 of (role, system blocks, user text, schema).

Recordings stay outside git (default %LOCALAPPDATA%\\crease\\replay). They keep the model text, the tool
calls, token counts and the model name. They do not keep tool results (only a hash), so no data rows and no
report text go into a recording. A replayed turn costs $0.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from app.config import settings
from app.llm.base import ModelError, ModelReply, RoleConfig, ToolCallRequest, ToolResult, Usage

log = logging.getLogger("crease.llm.replay")
MODES = ("off", "record", "replay")
_write_lock = threading.Lock()


def replay_mode() -> str:
    mode = (settings().get("LLM_REPLAY") or "off").strip().lower()
    if mode not in MODES:
        raise ModelError(f"LLM_REPLAY must be off, record or replay, not '{mode}'", kind="config")
    return mode


def replay_dir() -> Path:
    raw = (settings().get("LLM_REPLAY_DIR") or "").strip()
    if raw:
        return Path(raw)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "crease" / "replay"


def replay_delay() -> float:
    try:
        return max(0.0, float(settings().get("REPLAY_DELAY_S") or 0))
    except ValueError:
        return 0.0


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


_TODAY = re.compile(r"Today is \d{4}-\d{2}-\d{2}\.")


def key_text(user: str) -> str:
    """The user text as the key sees it: today's date is replaced, all else stays."""
    return _TODAY.sub("Today is <date>.", user)


def chat_key(role: str, system: list[str], tools: list[dict], user: str) -> str:
    return "chat-" + _hash(["chat", role, list(system), list(tools), key_text(user)])[:32]


def structured_key(role: str, system: list[str], user: str, schema: dict) -> str:
    return "structured-" + _hash(["structured", role, list(system), key_text(user), schema])[:32]


def results_hash(results: list[ToolResult]) -> str:
    return _hash([[r.name, r.output, r.is_error] for r in results])[:16]


def reply_to_dict(reply: ModelReply) -> dict:
    u = reply.usage
    return {"stop": reply.stop, "text": reply.text,
            "tool_calls": [{"id": c.id, "name": c.name, "input": c.input} for c in reply.tool_calls],
            "usage": [u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens],
            "model": reply.model, "refusal_category": reply.refusal_category, "cost_usd": reply.cost_usd}


def reply_from_dict(d: dict) -> ModelReply:
    """A replayed turn: same text, tool calls and token counts; cost $0 (no model ran)."""
    return ModelReply(d["stop"], d.get("text", ""),
                      [ToolCallRequest(c["id"], c["name"], c["input"]) for c in d.get("tool_calls", [])],
                      Usage(*d.get("usage", [0, 0, 0, 0])), d.get("model", ""), d.get("refusal_category"),
                      "replay", 0.0)


def _path(key: str) -> Path:
    return replay_dir() / f"{key}.json"


def _write(key: str, data: dict) -> None:
    folder = replay_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with _write_lock:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _path(key))


def _read(key: str) -> dict:
    path = _path(key)
    if not path.exists():
        raise ModelError(f"no recording for this request (replay mode; key {key})", kind="replay_missing")
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _wait() -> None:
    delay = replay_delay()
    if delay:
        time.sleep(delay)


class RecordingChat:
    """Runs the real chat and writes every turn to the recording file."""

    def __init__(self, inner, key: str, role: str, user: str):
        self._inner, self.key = inner, key
        self._data = {"kind": "chat", "role": role, "user": user[:200], "turns": []}
        self._before = results_hash([])

    def step(self) -> ModelReply:
        reply = self._inner.step()
        self._data["turns"].append({"results_before": self._before, "reply": reply_to_dict(reply)})
        _write(self.key, self._data)
        return reply

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self._before = results_hash(results)
        self._inner.add_tool_results(results)


class ReplayChat:
    """Gives the recorded turns in order. It never calls a model."""

    def __init__(self, key: str):
        self.key = key
        self._turns = _read(key)["turns"]  # a missing recording fails when the chat starts
        self._next = 0
        self._before = results_hash([])

    def step(self) -> ModelReply:
        if self._next >= len(self._turns):
            raise ModelError(f"recording has only {len(self._turns)} turns (replay mode; key {self.key})",
                             kind="replay_missing")
        turn = self._turns[self._next]
        self._next += 1
        if turn.get("results_before") != self._before:
            log.warning("replay %s turn %d: tool results differ from the recording", self.key, self._next)
        _wait()
        return reply_from_dict(turn["reply"])

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self._before = results_hash(results)


class ReplayProvider:
    """Wraps a provider. mode 'record' needs the real provider; mode 'replay' needs none."""

    def __init__(self, mode: str, inner=None, roles=None):
        if mode not in ("record", "replay"):
            raise ValueError(mode)
        if mode == "record" and inner is None:
            raise ValueError("record mode needs the real provider")
        self.mode, self._inner, self._roles = mode, inner, roles or inner
        self.name = f"{getattr(inner, 'name', 'MODEL')}+record" if mode == "record" else "REPLAY"

    def role(self, role: str) -> RoleConfig:
        return self._roles.role(role)

    def chat(self, role: str, *, system: list[str], tools: list[dict], user: str):
        key = chat_key(role, system, tools, user)
        if self.mode == "replay":
            return ReplayChat(key)
        return RecordingChat(self._inner.chat(role, system=system, tools=tools, user=user), key, role, user)

    def structured(self, role: str, *, system: list[str], user: str, schema: dict) -> tuple[dict, ModelReply]:
        key = structured_key(role, system, user, schema)
        if self.mode == "replay":
            data = _read(key)
            _wait()
            return data["data"], reply_from_dict(data["reply"])
        data, reply = self._inner.structured(role, system=system, user=user, schema=schema)
        _write(key, {"kind": "structured", "role": role, "user": user[:200], "data": data,
                     "reply": reply_to_dict(reply)})
        return data, reply
