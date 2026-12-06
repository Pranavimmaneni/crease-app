"""Saved results of model runs (plan v3 W-23). A repeat of the same request on the same data costs $0 and no quota.

Key = sha256 of (kind, the request, data version). Kinds: "ask_text" (Ask text answers), "game_plan",
"player_plan", "auction_assistant". Only a result that passed its checks is saved (the caller decides).
Where: memory (the newest MAX_MEMORY results) and files in RUNCACHE_DIR (default %LOCALAPPDATA%\\crease\\runcache,
outside git and outside Postgres, because a text answer or a plan can hold a short report quote; rule 8).
A new data version gives new keys, so an old result is never served for new data.

    hit = runcache.get("game_plan", {"opponent": 5, "venue": 12, "date": "2026-12-22"})
    if hit is None:
        result = ...  # model run
        runcache.put("game_plan", {...}, result)
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

from app.config import settings

log = logging.getLogger("crease.runcache")
KINDS = ("ask_text", "game_plan", "player_plan", "auction_assistant")
MAX_MEMORY = 256
_mem: OrderedDict[str, dict] = OrderedDict()
_lock = threading.Lock()


def cache_dir() -> Path:
    raw = (settings().get("RUNCACHE_DIR") or "").strip()
    if raw:
        return Path(raw)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "crease" / "runcache"


def enabled() -> bool:
    return (settings().get("RUNCACHE") or "on").strip().lower() != "off"


def normalize_text(text: str) -> str:
    return " ".join(str(text).lower().split())


def key(kind: str, request, version: str | None = None) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown run cache kind: {kind}")
    if version is None:
        from app.data.version import data_version

        version = data_version()
    if isinstance(request, str):
        request = normalize_text(request)
    body = json.dumps([kind, request, version], sort_keys=True, default=str, separators=(",", ":"))
    return f"{kind}-{hashlib.sha256(body.encode()).hexdigest()[:40]}"


def get(kind: str, request, version: str | None = None) -> dict | None:
    """The saved result, or None."""
    if not enabled():
        return None
    k = key(kind, request, version)
    with _lock:
        if k in _mem:
            _mem.move_to_end(k)
            return _mem[k]["result"]
    path = cache_dir() / f"{k}.json"
    try:
        with path.open(encoding="utf-8") as f:
            entry = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning("run cache file %s cannot be read: ignored", path.name)
        return None
    _remember(k, entry)
    return entry["result"]


def put(kind: str, request, result: dict, version: str | None = None) -> None:
    """Save a checked result. A failure to write is logged, never raised."""
    if not enabled():
        return
    k = key(kind, request, version)
    entry = {"kind": kind, "saved_at": time.time(), "result": result}
    _remember(k, entry)
    try:
        folder = cache_dir()
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False, default=str)
        os.replace(tmp, folder / f"{k}.json")
    except OSError:
        log.exception("run cache: could not write %s", k)


def clear_memory() -> None:
    with _lock:
        _mem.clear()


def _remember(k: str, entry: dict) -> None:
    with _lock:
        _mem[k] = entry
        _mem.move_to_end(k)
        while len(_mem) > MAX_MEMORY:
            _mem.popitem(last=False)
