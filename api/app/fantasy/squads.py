"""The announced squads: only from the mapped squad file of session L (W-4), `squads_upcoming_mapped.csv`.

Every row is kept. A row with no player_id gets the label "no data in our sources" and is never picked.
The file path comes from SQUADS_MAPPED_CSV, else the default place in the data folder.
"""
from __future__ import annotations

import csv
import os
from pathlib import Path

from app.config import settings

NO_SOURCE = "no data in our sources"


class SquadFileMissing(RuntimeError):
    pass


def squad_file() -> Path:
    s = settings()
    if s.get("SQUADS_MAPPED_CSV"):
        return Path(s["SQUADS_MAPPED_CSV"])
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "Downloads" / "crease-data" / "phase2" / "out" / "collect_20261205" / "squads_upcoming_mapped.csv"


def _player_id(raw: str | None) -> int | None:
    raw = (raw or "").strip()
    if raw in ("", "nan", "None"):
        return None
    return int(float(raw))


def load_squads(league: str, path: Path | None = None) -> dict[str, list[dict]]:
    """team name -> rows (player, player_id or None, is_captain, label), in file order, no repeated player."""
    path = path or squad_file()
    if not path.exists():
        raise SquadFileMissing(f"The squad file {path.name} is not there.")
    teams: dict[str, list[dict]] = {}
    seen: set = set()
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if (r.get("league") or "").strip().lower() != league.lower():
                continue
            team = (r.get("team") or "").strip()
            name = (r.get("player") or "").strip()
            pid = _player_id(r.get("player_id"))
            key = (team, pid if pid is not None else name.lower())
            if not team or not name or key in seen:
                continue
            seen.add(key)
            teams.setdefault(team, []).append({
                "player": name, "player_id": pid,
                "is_captain": (r.get("is_captain") or "").strip().lower() == "yes",
                "label": NO_SOURCE if pid is None else None,
            })
    return teams


def file_stamp(path: Path | None = None) -> str:
    """Name and change time of the squad file, for cache keys."""
    path = path or squad_file()
    return f"{path.name}:{path.stat().st_mtime_ns}" if path.exists() else f"{path.name}:missing"
