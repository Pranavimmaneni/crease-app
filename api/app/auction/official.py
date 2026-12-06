"""The official IPL 2027 auction list as the auction pool (W-19).

Input: `phase2/out/auction2027/official_list_2027.csv` in the data folder (282 rows from the official PDF, with
`set_no`, `set_code`, `list_sr_no`). When session L's link file `official_list_2027_linked.csv` exists (W-5), its
`player_id` values replace the list's own, matched by `list_sr_no`. Only these checked links are used: no extra
link by name. A link whose India/overseas flag does not agree with the data is dropped, unless its match_method
says a date of birth agrees ("dob"): then the list's overseas flag is used with the link.

    python -m app.auction.official                 (from api/) build, check, write the engine-test state file
    python -m app.auction.official --execute --admin-email <email>
                                                   also store the pool in auction_pools and make it active

The state file goes next to the warehouse snapshot (never into git); web/tests/engine.test.ts reads it with
AUCTION_STATE=<path>.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
from pathlib import Path

from app.auction import plans as plans_mod
from app.auction import pool as pool_mod

DATA_DIR = Path(os.environ.get("CREASE_DATA_DIR", Path.home() / "Downloads" / "crease-data"))
LIST_DIR = DATA_DIR / "phase2" / "out" / "auction2027"
OFFICIAL_CSV = LIST_DIR / "official_list_2027.csv"
LINKED_CSV = LIST_DIR / "official_list_2027_linked.csv"
LABEL = "Official IPL 2027 auction list (iplt20.com, 3 Dec 2026)"


def read_rows(official: Path = OFFICIAL_CSV, linked: Path | None = LINKED_CSV) -> tuple[list[dict], dict]:
    """Parse the official list; apply the W-5 links when the file exists. Returns (rows, facts about the links)."""
    text = official.read_text(encoding="utf-8-sig")
    facts = {"official_file": official.name, "linked_file": None, "links_from_list": 0, "links_from_w5": 0,
             "dob_links": []}
    rows = pool_mod.parse_upload(text)
    facts["links_from_list"] = sum(r["player_id"] is not None for r in rows)
    if linked is not None and linked.exists():
        links = {}
        for r in csv.DictReader(io.StringIO(linked.read_text(encoding="utf-8-sig"))):
            if r.get("list_sr_no") and r.get("player_id"):
                links[int(r["list_sr_no"])] = int(float(r["player_id"]))
                if "dob" in (r.get("match_method") or "").lower():
                    facts["dob_links"].append(links[int(r["list_sr_no"])])
        by_sr = {r["list_sr_no"]: r for r in rows}
        unknown = set(links) - set(by_sr)
        if unknown:
            raise pool_mod.PoolError(f"The link file has list_sr_no values that are not on the list: {sorted(unknown)[:5]}")
        for sr, pid in links.items():
            by_sr[sr]["player_id"] = pid
        ids = [r["player_id"] for r in rows if r["player_id"] is not None]
        if len(ids) != len(set(ids)):
            raise pool_mod.PoolError("The link file gives one player_id to two rows.")
        facts["linked_file"] = linked.name
        facts["links_from_w5"] = len(links)
    return rows, facts


def check(players: list[dict], rows: list[dict]) -> list[str]:
    """The W-19 checks. Returns the problems (empty = pass)."""
    problems = []
    names = {r["name"] for r in rows}
    if len(players) != len(rows):
        problems.append(f"{len(players)} players in the pool, {len(rows)} rows on the list")
    outside = [p["name"] for p in players if p["name"] not in names]
    if outside:
        problems.append(f"{len(outside)} players are not on the official list: {outside[:5]}")
    no_set = [p["name"] for p in players if p.get("set_no") is None or not p.get("set_code")]
    if no_set:
        problems.append(f"{len(no_set)} players have no set_no or set_code: {no_set[:5]}")
    ids = [p["id"] for p in players]
    if len(ids) != len(set(ids)):
        problems.append("two players have the same id")
    return problems


def build(official: Path = OFFICIAL_CSV, linked: Path | None = LINKED_CSV) -> dict:
    rows, facts = read_rows(official, linked)
    unlinked = pool_mod.link_upload(rows, by_name=False, trusted=set(facts.pop("dob_links")))
    players = pool_mod.build_from_upload(rows)
    problems = check(players, rows)
    if problems:
        raise pool_mod.PoolError("; ".join(problems))
    facts.update(players=len(players), linked=len(players) - len(unlinked), unlinked=len(unlinked),
                 sets=len({p["set_no"] for p in players}))
    return {"label": f"{LABEL}, {facts['linked']} of {len(players)} linked", "players": players,
            "card": pool_mod.upload_card(players), "unlinked": unlinked, "facts": facts}


def write_state(players: list[dict], version: int = 0) -> Path:
    """The state the browser gets (all 10 rules plans), for web/tests/engine.test.ts (AUCTION_STATE=<path>)."""
    pool = {"pool_version": version, "players": players, "source": "upload"}
    plans = plans_mod.make_all(pool)
    teams = [{**t, "plan": plans[t["team"]]} for t in pool_mod.team_state()]
    out = pool_mod.cache_dir() / "state_official.json"
    out.write_text(json.dumps({"players": players, "teams": teams, "rules": pool_mod.rules()}), encoding="utf-8")
    return out


def store(built: dict, admin_email: str) -> int:
    from app.db import connection

    with connection() as conn:
        if not pool_mod.appsettings.table_exists(conn, "auction_pools"):
            raise SystemExit("auction_pools is not there: run db/migrate.py --execute on this database first.")
        row = conn.execute("SELECT user_id FROM users WHERE email = %(e)s AND role = 'admin'",
                           {"e": admin_email}).fetchone()
        if not row:
            raise SystemExit("No admin account with that email.")
        return pool_mod.store_pool(conn, built["label"], "upload", built["players"], built["card"], row["user_id"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--official", type=Path, default=OFFICIAL_CSV)
    ap.add_argument("--linked", type=Path, default=LINKED_CSV)
    ap.add_argument("--execute", action="store_true", help="store the pool in auction_pools and make it active")
    ap.add_argument("--admin-email", help="the admin account named as the uploader (with --execute)")
    a = ap.parse_args()
    built = build(a.official, a.linked)
    print(json.dumps(built["facts"], indent=1))
    print(f"Unlinked ({len(built['unlinked'])}): {', '.join(built['unlinked'][:12])} ...")
    print(f"Engine-test state: {write_state(built['players'])}")
    if a.execute:
        if not a.admin_email:
            raise SystemExit("--execute needs --admin-email.")
        print(f"Stored and active: pool_version {store(built, a.admin_email)}")
    else:
        print("Dry run: nothing stored. Add --execute --admin-email <email> to store the pool.")


if __name__ == "__main__":
    main()
