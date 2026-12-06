"""The six stats tools (PRD v2 4.1; schemas from ARCHITECTURE.md 6.3).

resolve_entities, lookup_glossary, get_schema, check_coverage, run_sql, get_balls.
All SQL here is fixed text with `:name` parameters and runs on DuckDB and Postgres.
Model SQL (run_sql, get_balls) passes the SQL guard first.
"""
from __future__ import annotations

import re
import unicodedata

import sqlglot
from sqlglot import exp

from app.data import sqlguard
from app.tools import asof
from app.data.warehouse import QueryError, QueryTimeout
from app.tools.base import Tool, ToolContext

ESPN_MATCH_URL = "https://www.espncricinfo.com/matches/engine/match/{}.html"
COVERAGE_THRESHOLD = 90.0
LOW_SAMPLE_BALLS = 30


def norm(text: str) -> str:
    """Same normalisation as ref_aliases.alias_norm: lowercase, no accents, other characters -> space."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _in_params(prefix: str, values) -> tuple[str, dict]:
    """`:p0, :p1, ...` and their values, for an IN list (portable; no array parameters)."""
    values = list(values)
    names = [f"{prefix}{i}" for i in range(len(values))]
    return ", ".join(":" + n for n in names), dict(zip(names, values))


# ---------------------------------------------------------------- resolve_entities

COMPETITION_WORDS = {
    "ipl": "IPL", "indian premier league": "IPL", "bbl": "BBL", "big bash": "BBL", "big bash league": "BBL",
    "cpl": "CPL", "caribbean premier league": "CPL", "mlc": "MLC", "major league cricket": "MLC",
    "sa20": "SA20", "smat": "SMAT", "syed mushtaq ali": "SMAT", "mushtaq ali": "SMAT", "syed mushtaq ali trophy": "SMAT",
    "t20i": "T20I", "t20is": "T20I", "t20 internationals": "T20I", "it20": "IT20", "vb": "VB", "t20 blast": "VB",
    "vitality blast": "VB", "blast": "VB",
}


def resolve_entities(ctx: ToolContext, mentions: list[str], entity_types: list[str] | None = None) -> dict:
    types = set(entity_types or ["player", "team", "venue", "competition"])
    results = []
    comps = None
    for mention in mentions:
        key = norm(mention)
        found: list[dict] = []
        if not key:
            results.append({"mention": mention, "matches": []})
            continue
        if "competition" in types:
            if comps is None:
                comps = {r[0].upper(): (r[1], r[2]) for r in ctx.pages.query(
                    "SELECT short_name, competition_id, name FROM competitions").rows}
            short = COMPETITION_WORDS.get(key) or (key.upper() if key.upper() in comps else None)
            if short is None:
                short = next((s for s, (_, name) in comps.items() if norm(name) == key), None)
            if short and short in comps:
                found.append({"entity_type": "competition", "entity_id": comps[short][0], "name": comps[short][1],
                              "short_name": short, "score": 1.0, "ambiguous": False})
        alias_types = sorted(types & {"player", "team", "venue"})
        if alias_types:
            tlist, tparams = _in_params("t", alias_types)
            rows = ctx.pages.query(
                f"""
                SELECT entity_type, entity_id, canonical_name, alias_norm, ambiguous,
                       CASE WHEN alias_norm = :k THEN 1.0
                            WHEN alias_norm LIKE :k_prefix THEN 0.8
                            ELSE 0.6 END AS score
                FROM ref_aliases
                WHERE entity_type IN ({tlist})
                  AND (alias_norm = :k OR alias_norm LIKE :k_prefix OR alias_norm LIKE :k_word)
                """,
                {"k": key, "k_prefix": key + " %", "k_word": "% " + key + "%", **tparams},
                max_rows=400,
            ).dicts()
            exact = [r for r in rows if r["score"] == 1.0]
            rows = exact or rows  # an exact alias wins; partial matches only when nothing is exact
            best: dict[tuple, dict] = {}
            for r in rows:
                k2 = (r["entity_type"], r["entity_id"])
                if k2 not in best or r["score"] > best[k2]["score"]:
                    best[k2] = r
            found += _rank_aliases(ctx, list(best.values()))
        is_ambiguous = len([f for f in found if f["entity_type"] != "competition"]) > 1
        for f in found:
            if f["entity_type"] != "competition":
                f["ambiguous"] = bool(f["ambiguous"] or is_ambiguous)
        results.append({"mention": mention, "matches": found[:5]})
    return {"results": results, "source": "ref_aliases, competitions", "coverage_note": None,
            "note": "Use entity_id values in SQL, never names. If a mention is ambiguous, pick the most active "
                    "player only when the question context makes it clear; otherwise ask."}


def _rank_aliases(ctx: ToolContext, rows: list[dict]) -> list[dict]:
    out = []
    players = [r["entity_id"] for r in rows if r["entity_type"] == "player"]
    teams = [r["entity_id"] for r in rows if r["entity_type"] == "team"]
    pinfo, tinfo = {}, {}
    if players:
        plist, pp = _in_params("p", players[:50])
        if ctx.as_of:  # W-46: matches and last match before the match date only
            pp["as_of"] = asof.check_date(ctx.as_of)
            sql = (f"SELECT p.player_id, COUNT(DISTINCT pm.match_id) AS n_matches, MAX(pm.match_date) AS last_match_date, "
                   f"p.country FROM core_player p LEFT JOIN core_player_match pm ON pm.player_id = p.player_id "
                   f"AND pm.match_date < :as_of WHERE p.player_id IN ({plist}) GROUP BY p.player_id, p.country")
        else:
            sql = f"SELECT player_id, n_matches, last_match_date, country FROM core_player WHERE player_id IN ({plist})"
        for r in ctx.pages.query(sql, pp).dicts():
            pinfo[r["player_id"]] = r
    if teams:
        tl, tp = _in_params("t", teams[:50])
        for r in ctx.pages.query(f"SELECT team_id, canonical_team_id, is_international FROM teams WHERE team_id IN ({tl})",
                                 tp).dicts():
            tinfo[r["team_id"]] = r
    for r in rows:
        item = {"entity_type": r["entity_type"], "entity_id": r["entity_id"], "name": r["canonical_name"],
                "score": float(r["score"]), "ambiguous": bool(r["ambiguous"])}
        if r["entity_type"] == "player" and r["entity_id"] in pinfo:
            p = pinfo[r["entity_id"]]
            item.update(matches=p["n_matches"], last_match=p["last_match_date"], country=p["country"])
        if r["entity_type"] == "team" and r["entity_id"] in tinfo:
            item["canonical_team_id"] = tinfo[r["entity_id"]]["canonical_team_id"]
        out.append(item)
    out.sort(key=lambda x: (-x["score"], -(x.get("matches") or 0), x["entity_id"]))
    return out


# ---------------------------------------------------------------- lookup_glossary

def lookup_glossary(ctx: ToolContext, terms: list[str]) -> dict:
    rows = ctx.pages.query(
        "SELECT term, synonyms, definition, sql_filter_or_formula, kind, super_over_note, rule_clause "
        "FROM ref_glossary").dicts()
    index: dict[str, dict] = {}
    for r in rows:
        for s in [r["term"]] + [x for x in (r["synonyms"] or "").split(";")]:
            if norm(s):
                index.setdefault(norm(s), r)
    out, unmatched = [], []
    for term in terms:
        key = norm(term)
        r = index.get(key)
        if r is None:  # a longer phrase that contains a known term ("death overs economy")
            hits = [k for k in index if len(k) >= 4 and re.search(r"\b" + re.escape(k) + r"\b", key)]
            r = index[max(hits, key=len)] if hits else None
        if r is None:
            unmatched.append(term)
            continue
        # super_over_note is the same rule on every row; the prompt states it once.
        out.append({"query": term, "term": r["term"], "kind": r["kind"], "sql": r["sql_filter_or_formula"],
                    "definition": r["definition"], "rule_clause": r["rule_clause"] or None})
    return {"terms": out, "unmatched": unmatched, "source": "ref_glossary", "coverage_note": None,
            "note": "kind = 'unavailable' means the data cannot answer it: say so instead of guessing."}


# ---------------------------------------------------------------- get_schema

COLUMN_NOTES = {
    "phase": "0 = whole innings (marts only), 1 = powerplay overs 1-6, 2 = middle 7-15, 3 = death 16-20",
    "over_no": "0-based: over_no = 0 is the first over; the 20th over is over_no = 19",
    "ball_seq": "delivery number inside the over (restarts each over); order an innings by over_no, ball_seq",
    "season_key": "text, e.g. '2024' or '2024-25'; group seasons by this, not by season",
    "is_ball_faced": "batter ball faced: wides = 0 (no-balls count)",
    "is_legal": "bowler legal ball: not a wide and not a no-ball",
    "bowler_runs": "runs conceded by the bowler = runs_batter + wides + noballs",
    "bowler_wickets": "wickets credited to the bowler (wickets.bowler_credited)",
    "player_out_id": "the batter who was out (can be the non-striker)",
    "is_super_over": "true for super-over balls; leave them out of all stats",
    "match_date": "ISO date text YYYY-MM-DD",
    "bowl_kind": "right-arm pace, left-arm pace, off-spin, leg-spin, left-arm orthodox, left-arm wrist-spin, "
                 "spin (other), unknown",
    "competition_id": "1 T20I, 2 IPL, 3 SMAT, 4 BBL, 5 CPL, 6 VB (T20 Blast), 7 IT20, 8 MLC, 9 SA20",
    "winner_id": "winning team; for a tie decided by a super over use super_over_winner_id",
    "canonical_team_id": "groups renamed franchises; use it for 'same team' across seasons",
}
MAX_SCHEMA_TABLES = 8


def get_schema(ctx: ToolContext, tables: list[str]) -> dict:
    out, refused = [], []
    for name in tables[:MAX_SCHEMA_TABLES]:
        t = name.strip().lower()
        if t not in ctx.allowed:
            refused.append(t)
            continue
        meta = ctx.pages.query(
            "SELECT grain, primary_key, description, row_count FROM etl_table_catalog WHERE table_name = :t",
            {"t": t}).dicts()
        cols = ctx.pages.query(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = :t "
            "ORDER BY ordinal_position", {"t": t}).rows
        m = meta[0] if meta else {}
        out.append({"name": t, "grain": m.get("grain"), "key": m.get("primary_key"),
                    "description": m.get("description"), "rows": m.get("row_count"),
                    "columns": [{"name": c, "type": ty, **({"meaning": COLUMN_NOTES[c]} if c in COLUMN_NOTES else {})}
                                for c, ty in cols]})
    result = {"tables": out, "source": "etl_table_catalog, information_schema", "coverage_note": None}
    if refused:
        result["not_allowed"] = refused
    if len(tables) > MAX_SCHEMA_TABLES:
        result["note"] = f"Only the first {MAX_SCHEMA_TABLES} tables were returned."
    return result


# ---------------------------------------------------------------- check_coverage

COVERAGE_LAYERS = {
    "balls": ["core.deliveries"],
    "line_length": ["ball_locations.line_length"],
    "wagon": ["ball_locations.wagon"],
    "commentary": ["feat_ball_tags.balls_with_tagged_text"],
    "styles": ["core_ball.bowler_style_known"],
    "batting_hand": ["core_ball.batter_hand_known"],
    "weather": ["core_match_weather"],
    "start_time": ["core_match_context.start_time"],
    "captain_keeper": ["core_match_context.captain_both_sides", "core_match_context.keeper_both_sides"],
}


def check_coverage(ctx: ToolContext, layer: str, competition: str | None = None, season_key: str | None = None) -> dict:
    where = ["layer = :layer"]
    params: dict = {}
    scope = []
    if competition:
        short = COMPETITION_WORDS.get(norm(competition), competition.strip().upper())
        cid = ctx.pages.query("SELECT competition_id FROM competitions WHERE UPPER(short_name) = :s",
                              {"s": short}).scalar()
        if cid is None:
            return {"error": f"unknown competition '{competition}'. Use a short name such as IPL, BBL, T20I."}
        where.append("competition_id = :cid")
        params["cid"] = cid
        scope.append(short)
    if season_key:
        where.append("season_key = :season")
        params["season"] = str(season_key)
        scope.append(str(season_key))
    dated = ""
    if ctx.as_of:  # W-46: only whole seasons before the match date
        params["as_of"] = asof.check_date(ctx.as_of)
        dated = (" AND (m.competition_id, m.season_key) IN (SELECT s.competition_id, s.season_key FROM core_season s "
                 "WHERE s.last_match_date < :as_of)")
        scope.append(f"before {params['as_of']}")
    parts = []
    for name in COVERAGE_LAYERS[layer]:
        r = ctx.pages.query(
            f"SELECT SUM(numerator) AS num, SUM(denominator) AS den, MIN(unit) AS unit FROM mart_coverage m "
            f"WHERE {' AND '.join('m.' + w for w in where)}{dated}", {**params, "layer": name}).dicts()[0]
        low = ctx.pages.query(
            f"SELECT c.short_name, m.season_key, m.pct FROM mart_coverage m "
            f"JOIN competitions c ON c.competition_id = m.competition_id "
            f"WHERE {' AND '.join('m.' + w for w in where)}{dated} AND m.pct < :thr AND m.denominator > 0 "
            f"ORDER BY m.pct, c.short_name, m.season_key LIMIT 12",
            {**params, "layer": name, "thr": COVERAGE_THRESHOLD}).rows
        num, den = r["num"] or 0, r["den"] or 0
        parts.append({"layer": name, "numerator": num, "denominator": den, "unit": r["unit"],
                      "pct": round(100.0 * num / den, 1) if den else None,
                      "below_90": [{"competition": a, "season_key": b, "pct": round(c, 1)} for a, b, c in low]})
    pcts = [p["pct"] for p in parts if p["pct"] is not None]
    pct = min(pcts) if pcts else None
    scope_text = " ".join(scope) or "all competitions"
    if pct is None:
        note = f"No data for {layer.replace('_', ' ')} in {scope_text}."
    elif pct < COVERAGE_THRESHOLD:
        note = (f"Coverage note: {layer.replace('_', ' ')} data covers {pct:g}% of "
                f"{parts[0]['unit'] or 'the scope'} for {scope_text}. The answer uses only the covered part.")
    else:
        note = None
    return {"layer": layer, "scope": scope_text, "pct": pct, "parts": parts, "source": "mart_coverage",
            "coverage_note": note}


# ---------------------------------------------------------------- run_sql

def _sample_from_result(columns: list[str], rows: list[list]) -> dict | None:
    """balls and matches when the result states them in one row. Otherwise None: use get_balls."""
    if len(rows) != 1:
        return None
    lower = [c.lower() for c in columns]
    def pick(*names):
        for n in names:
            if n in lower:
                v = rows[0][lower.index(n)]
                return v if isinstance(v, (int, float)) else None
        return None
    balls = pick("balls", "balls_faced", "legal_balls", "balls_bowled", "ball_count")
    matches = pick("matches", "match_count", "innings")
    return {"balls": balls, "matches": matches} if balls is not None or matches is not None else None


def _dated(ctx: ToolContext, sql: str) -> str:
    """W-46: with ctx.as_of set, every table is a dated subquery (app/tools/asof.py). Raises asof.AsOfError."""
    return asof.scope(sql, ctx.as_of, ctx.warehouse, ctx.dialect) if ctx.as_of else sql


def run_sql(ctx: ToolContext, sql: str, purpose: str) -> dict:
    verdict = sqlguard.check(sql, allowed=ctx.allowed, dialect=ctx.dialect)
    if not verdict.ok:
        return {"error": verdict.reason}
    try:
        ran = _dated(ctx, verdict.sql)
    except asof.AsOfError as error:
        return {"error": str(error)}
    try:
        result = ctx.warehouse.query(ran, max_rows=sqlguard.MODEL_ROWS)
    except QueryTimeout as error:
        return {"error": f"{error} Use a mart table or a narrower filter."}
    except QueryError as error:
        return {"error": f"SQL error: {error}"}
    qid = ctx.new_query_id()
    ctx.queries[qid] = {"sql": ran, "purpose": purpose, "columns": result.columns, "rows": result.rows,
                        "tables": verdict.tables, "elapsed_ms": result.elapsed_ms}  # the time is logged here only
    # W-39 replay drift: no time in what the model sees, so the same query gives the same tool result (and the same
    # replay hash and prompt-cache prefix) on every run.
    out = {"query_id": qid, "columns": result.columns, "rows": result.rows, "row_count": result.row_count,
           "truncated": result.truncated,
           "sample": _sample_from_result(result.columns, result.rows), "source": ", ".join(verdict.tables),
           "coverage_note": None}
    from app.agents.answer_check import rule_problems  # local import: answer_check imports tools.base

    warnings = rule_problems(verdict.sql)
    if warnings:
        out["rule_warnings"] = warnings
    if result.row_count == 0:
        out["note"] = "Zero rows. Say so, and say why (scope, ids, coverage). Do not guess a number."
    if result.truncated:
        out["note"] = f"Only the first {sqlguard.MODEL_ROWS} rows are shown. Aggregate or add ORDER BY ... LIMIT."
    return out


# ---------------------------------------------------------------- get_balls

def _named_selects(sql: str) -> list[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    while isinstance(tree, exp.SetOperation):
        tree = tree.this
    return [n.lower() for n in tree.named_selects]


def get_balls(ctx: ToolContext, balls_sql: str, limit: int = 50) -> dict:
    verdict = sqlguard.check(balls_sql, allowed=ctx.allowed, dialect=ctx.dialect, row_cap=10_000_000)
    if not verdict.ok:
        return {"error": verdict.reason}
    if "delivery_id" not in _named_selects(verdict.sql):
        return {"error": "balls_sql must return a column named delivery_id"}
    try:
        inner = _dated(ctx, verdict.sql)
    except asof.AsOfError as error:
        return {"error": str(error)}
    try:
        counts = ctx.warehouse.query(
            f"SELECT COUNT(DISTINCT c.delivery_id) AS balls, COUNT(DISTINCT c.match_id) AS matches "
            f"FROM ({inner}) b JOIN core_ball c ON c.delivery_id = b.delivery_id").dicts()[0]
        rows = ctx.warehouse.query(
            f"""
            SELECT c.delivery_id, comp.short_name AS competition, c.season_key, c.match_date,
                   bt.name AS batting_team, bw.name AS bowling_team, c.innings_no, c.over_no, c.ball_in_over,
                   pb.full_name AS batter, pw.full_name AS bowler, c.runs_batter, c.runs_total, c.is_wicket,
                   c.wicket_kind, bl.pitch_line, bl.pitch_length, bl.wagon_zone, m.cricinfo_match_id
            FROM (SELECT DISTINCT delivery_id FROM ({inner}) b0) b
            JOIN core_ball c ON c.delivery_id = b.delivery_id
            JOIN matches m ON m.match_id = c.match_id
            JOIN competitions comp ON comp.competition_id = c.competition_id
            LEFT JOIN teams bt ON bt.team_id = c.batting_team_id
            LEFT JOIN teams bw ON bw.team_id = c.bowling_team_id
            LEFT JOIN players pb ON pb.player_id = c.batter_id
            LEFT JOIN players pw ON pw.player_id = c.bowler_id
            LEFT JOIN ball_locations bl ON bl.delivery_id = c.delivery_id
            ORDER BY c.match_date, c.match_id, c.innings_no, c.over_no, c.ball_in_over, c.delivery_id
            LIMIT :lim
            """, {"lim": int(limit)}).dicts()
    except QueryTimeout as error:
        return {"error": f"{error} Narrow the balls_sql filter."}
    except QueryError as error:
        return {"error": f"SQL error: {error}"}
    balls = []
    for r in rows:
        balls.append({
            "delivery_id": r["delivery_id"],
            "match": f"{r['competition']} {r['season_key']} · {r['batting_team']} v {r['bowling_team']}",
            "date": r["match_date"], "innings": r["innings_no"], "over": f"{r['over_no']}.{r['ball_in_over']}",
            "batter": r["batter"], "bowler": r["bowler"], "runs": r["runs_batter"], "runs_total": r["runs_total"],
            "wicket": bool(r["is_wicket"]), "wicket_kind": r["wicket_kind"],
            "line": r["pitch_line"], "length": r["pitch_length"], "wagon_zone": r["wagon_zone"],
            "espn_url": ESPN_MATCH_URL.format(r["cricinfo_match_id"]) if r["cricinfo_match_id"] else None,
        })
    qid = ctx.new_query_id()
    ctx.queries[qid] = {"sql": inner, "purpose": "balls", "ball_count": counts["balls"], "matches": counts["matches"],
                        "tables": verdict.tables, "balls_sql": True}
    sample = {"balls": counts["balls"], "matches": counts["matches"]}
    out = {"query_id": qid, "ball_count": counts["balls"], "sample": sample, "balls": balls,
           "shown": len(balls), "source": ", ".join(verdict.tables), "coverage_note": None}
    if (counts["balls"] or 0) < LOW_SAMPLE_BALLS:
        out["note"] = f"Low sample: fewer than {LOW_SAMPLE_BALLS} balls."
    return out


# ---------------------------------------------------------------- schemas

def _obj(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required, "properties": properties}


STATS_TOOLS: list[Tool] = [
    Tool("resolve_entities",
         "Turn names, nicknames and abbreviations of players, teams, venues and competitions into ids. "
         "Call it first for every name in the question. Use the returned ids in SQL, never names.",
         _obj({"mentions": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
               "entity_types": {"type": "array",
                                "items": {"type": "string", "enum": ["player", "team", "venue", "competition"]}}},
              ["mentions"]),
         resolve_entities),
    Tool("lookup_glossary",
         "Look up cricket terms (death overs, economy, strike rate, dot ball, ...) and get the exact SQL filter "
         "or formula and the definition. Use the formula exactly.",
         _obj({"terms": {"type": "array", "items": {"type": "string"}, "maxItems": 10}}, ["terms"]),
         lookup_glossary),
    Tool("get_schema",
         "Get the grain, key, description and columns of allowed tables (core_ball, matches, mart_* ...).",
         _obj({"tables": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_SCHEMA_TABLES}}, ["tables"]),
         get_schema),
    Tool("check_coverage",
         "How complete a data layer is for a competition and season. Call it when the question uses line, "
         "length, wagon wheel, commentary, bowling style, batting hand, weather, start time or captain/keeper. "
         "Put the coverage_note in the answer when it is not null.",
         _obj({"layer": {"type": "string", "enum": list(COVERAGE_LAYERS)},
               "competition": {"type": "string"}, "season_key": {"type": "string"}}, ["layer"]),
         check_coverage),
    Tool("run_sql",
         "Run one read-only SELECT (or WITH ... SELECT) on the allowed tables. Plain ANSI SQL. At most 200 rows "
         "come back. Use ids from resolve_entities, leave out super overs, and use the glossary formulas.",
         _obj({"sql": {"type": "string", "maxLength": 6000}, "purpose": {"type": "string", "maxLength": 300}},
              ["sql", "purpose"]),
         run_sql),
    Tool("get_balls",
         "Get the balls behind a number. balls_sql is a SELECT that returns delivery_id for exactly the balls "
         "in the stated sample. Returns ball_count (the sample) and up to `limit` balls.",
         _obj({"balls_sql": {"type": "string", "maxLength": 6000, "description": "SELECT that returns delivery_id"},
               "limit": {"type": "integer", "minimum": 1, "maximum": 500}}, ["balls_sql"]),
         get_balls),
]
TOOLS_BY_NAME = {t.name: t for t in STATS_TOOLS}
