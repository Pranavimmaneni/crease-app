"""Competition and season filters shared by every page (PRD F10).

Query string: ?comp=IPL&from=2021&to=2024. No comp means all competitions. No season means all seasons.
The SQL fragment is constant text. The values go in as bound parameters.
"""
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException, Query

Competition = Literal["T20I", "IPL", "SMAT", "BBL", "CPL", "VB", "IT20", "MLC", "SA20"]
FIRST_SEASON, LAST_SEASON = 2000, 2100


@dataclass(frozen=True)
class Filters:
    comp: Competition | None = None
    season_from: int | None = None
    season_to: int | None = None

    def params(self) -> dict:
        return {
            "comp": self.comp,
            "season_from": self.season_from or FIRST_SEASON,
            "season_to": self.season_to or LAST_SEASON,
        }

    @staticmethod
    def where(alias: str = "") -> str:
        """SQL for a table with competition_id and season columns. alias is a constant like 'd.'."""
        return (
            f"(%(comp)s::text IS NULL OR {alias}competition_id = "
            f"(SELECT competition_id FROM competitions WHERE short_name = %(comp)s)) "
            f"AND {alias}season BETWEEN %(season_from)s AND %(season_to)s"
        )

    def label(self) -> dict:
        return {"comp": self.comp, "from": self.season_from, "to": self.season_to}


def get_filters(
    comp: Competition | None = Query(None, description="T20I, IPL, SMAT, BBL, CPL, VB (T20 Blast), IT20, MLC or SA20"),
    season_from: int | None = Query(None, alias="from", ge=FIRST_SEASON, le=LAST_SEASON),
    season_to: int | None = Query(None, alias="to", ge=FIRST_SEASON, le=LAST_SEASON),
) -> Filters:
    if season_from and season_to and season_from > season_to:
        raise HTTPException(status_code=422, detail="'from' season is after 'to' season")
    return Filters(comp, season_from, season_to)
