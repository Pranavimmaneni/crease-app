"""Search (F2): players (names and nicknames), teams and venues, by trigram word similarity.

Players who share a name are told apart by their main team and their first and last season.
Note: '<%%' in the SQL is the pg_trgm operator '<%' (the % is doubled because the query has parameters).
"""
import threading

from psycopg import Connection

from app.stats.duck import DuckPages
from app.stats.trigram import Index

PLAYERS = """
WITH alias_hits AS (
    SELECT player_id, word_similarity(%(q)s, alias) AS score
    FROM player_aliases WHERE %(q)s <%% alias
),
name_hits AS (
    SELECT player_id, GREATEST(word_similarity(%(q)s, full_name), word_similarity(%(q)s, scorecard_name),
                               word_similarity(%(q)s, COALESCE(unique_name, ''))) AS score
    FROM players
    WHERE %(q)s <%% full_name OR %(q)s <%% scorecard_name OR %(q)s <%% unique_name
),
hits AS (
    SELECT player_id, MAX(score) AS score
    FROM (SELECT * FROM alias_hits UNION ALL SELECT * FROM name_hits) x
    GROUP BY player_id
    ORDER BY score DESC
    LIMIT 50
)
SELECT h.player_id, p.full_name, p.scorecard_name, ROUND(h.score::numeric, 3)::float AS score,
       (SELECT a.alias FROM player_aliases a WHERE a.player_id = h.player_id
        ORDER BY word_similarity(%(q)s, a.alias) DESC LIMIT 1) AS alias,
       EXISTS (SELECT 1 FROM players p2 WHERE p2.full_name = p.full_name AND p2.player_id <> p.player_id)
           AS has_namesake,
       s.matches, s.first_season, s.last_season,
       (SELECT t.name FROM match_players mp JOIN teams t ON t.team_id = mp.team_id
        WHERE mp.player_id = h.player_id GROUP BY t.name ORDER BY COUNT(*) DESC, t.name LIMIT 1) AS main_team
FROM hits h
JOIN players p ON p.player_id = h.player_id
CROSS JOIN LATERAL (
    SELECT COUNT(*) AS matches, MIN(m.season) AS first_season, MAX(m.season) AS last_season
    FROM match_players mp JOIN matches m ON m.match_id = mp.match_id
    WHERE mp.player_id = h.player_id
) s
ORDER BY h.score DESC, s.matches DESC, h.player_id
LIMIT %(limit)s
"""

TEAMS = """
SELECT team_id, name, is_international, canonical_team_id,
       ROUND(word_similarity(%(q)s, name)::numeric, 3)::float AS score
FROM teams WHERE %(q)s <%% name
ORDER BY score DESC, name
LIMIT %(limit)s
"""

VENUES = """
SELECT v.venue_id, v.name, v.city, v.country,
       ROUND(GREATEST(word_similarity(%(q)s, v.name),
                      COALESCE((SELECT MAX(word_similarity(%(q)s, a.alias)) FROM venue_aliases a
                                WHERE a.venue_id = v.venue_id), 0))::numeric, 3)::float AS score,
       (SELECT COUNT(*) FROM matches m WHERE m.venue_id = v.venue_id) AS matches
FROM venues v
WHERE %(q)s <%% v.name OR v.venue_id IN (SELECT venue_id FROM venue_aliases WHERE %(q)s <%% alias)
ORDER BY score DESC, matches DESC
LIMIT %(limit)s
"""


def search(conn: Connection, q: str, limit: int = 10) -> dict:
    if isinstance(conn, DuckPages):
        return search_duck(conn, q, limit)
    params = {"q": q, "limit": limit}
    return {
        "q": q,
        "players": conn.execute(PLAYERS, params).fetchall(),
        "teams": conn.execute(TEAMS, {**params, "limit": 5}).fetchall(),
        "venues": conn.execute(VENUES, {**params, "limit": 5}).fetchall(),
    }


# ---------------------------------------------------------------- DuckDB warehouse (no pg_trgm): Python trigrams

PLAYER_DETAIL = """
SELECT p.player_id, p.full_name, p.scorecard_name,
       EXISTS (SELECT 1 FROM players p2 WHERE p2.full_name = p.full_name AND p2.player_id <> p.player_id)
           AS has_namesake,
       (SELECT COUNT(*) FROM match_players mp WHERE mp.player_id = p.player_id) AS matches,
       (SELECT MIN(m.season) FROM match_players mp JOIN matches m ON m.match_id = mp.match_id
        WHERE mp.player_id = p.player_id) AS first_season,
       (SELECT MAX(m.season) FROM match_players mp JOIN matches m ON m.match_id = mp.match_id
        WHERE mp.player_id = p.player_id) AS last_season,
       (SELECT t.name FROM match_players mp JOIN teams t ON t.team_id = mp.team_id
        WHERE mp.player_id = p.player_id GROUP BY t.name ORDER BY COUNT(*) DESC, t.name LIMIT 1) AS main_team
FROM players p WHERE p.player_id = ANY(%(ids)s)
"""

_index_lock = threading.Lock()
_indexes: dict | None = None
_indexes_for: DuckPages | None = None


def _load_indexes(conn: DuckPages) -> dict:
    """Name indexes, built once for each pages connection (about 36,000 short texts, about 0.5 s)."""
    global _indexes, _indexes_for
    if _indexes is None or _indexes_for is not conn:
        with _index_lock:
            if _indexes is None or _indexes_for is not conn:
                names = [(r["player_id"], r[c]) for r in conn.execute(
                    "SELECT player_id, full_name, scorecard_name, unique_name FROM players").fetchall()
                    for c in ("full_name", "scorecard_name", "unique_name")]
                aliases = [(r["entity_id"], r["alias"]) for r in conn.execute(
                    "SELECT entity_id, alias FROM ref_aliases WHERE entity_type = 'player' AND NOT ambiguous "
                    "AND entity_id IN (SELECT player_id FROM players)").fetchall()]
                teams = conn.execute("SELECT team_id, name, is_international, canonical_team_id FROM teams").fetchall()
                venues = conn.execute(
                    "SELECT v.venue_id, v.name, v.city, v.country, "
                    "(SELECT COUNT(*) FROM matches m WHERE m.venue_id = v.venue_id) AS matches FROM venues v").fetchall()
                venue_texts = [(v["venue_id"], v["name"]) for v in venues] + [
                    (r["venue_id"], r["alias"]) for r in conn.execute("SELECT venue_id, alias FROM venue_aliases").fetchall()]
                _indexes = {
                    "names": Index(names), "aliases": Index(aliases),
                    "teams": Index([(t["team_id"], t["name"]) for t in teams]), "team_rows": {t["team_id"]: t for t in teams},
                    "venues": Index(venue_texts), "venue_rows": {v["venue_id"]: v for v in venues},
                }
                _indexes_for = conn
    return _indexes


def search_duck(conn: DuckPages, q: str, limit: int = 10) -> dict:
    """The same result shape as the Postgres search. Scores come from app/stats/trigram.py."""
    ix = _load_indexes(conn)
    by_name, by_alias = ix["names"].find(q), ix["aliases"].find(q)
    scores = {pid: max(by_name.get(pid, (0.0, ""))[0], by_alias.get(pid, (0.0, ""))[0])
              for pid in set(by_name) | set(by_alias)}
    top = sorted(scores, key=lambda pid: (-scores[pid], pid))[:50]
    players = []
    if top:
        for r in conn.execute(PLAYER_DETAIL, {"ids": top}).fetchall():
            pid = r["player_id"]
            alias = by_alias.get(pid, (0.0, None))[1]
            shown = {str(r[c]).lower() for c in ("full_name", "scorecard_name") if r[c]}
            players.append({
                "player_id": pid, "full_name": r["full_name"], "scorecard_name": r["scorecard_name"],
                "score": round(scores[pid], 3),
                # the alias shows only when it found the player and it is not one of his 2 shown names
                "alias": alias if alias and alias.lower() not in shown and by_alias[pid][0] > by_name.get(pid, (0.0, ""))[0] else None,
                "has_namesake": r["has_namesake"], "matches": r["matches"], "first_season": r["first_season"],
                "last_season": r["last_season"], "main_team": r["main_team"],
            })
        players.sort(key=lambda p: (-p["score"], -p["matches"], p["player_id"]))
    teams = [{**ix["team_rows"][tid], "score": round(score, 3)} for tid, (score, _) in ix["teams"].find(q).items()]
    teams.sort(key=lambda t: (-t["score"], t["name"]))
    venues = [{**{k: v for k, v in ix["venue_rows"][vid].items() if k != "matches"}, "score": round(score, 3),
               "matches": ix["venue_rows"][vid]["matches"]}
              for vid, (score, _) in ix["venues"].find(q).items() if vid in ix["venue_rows"]]
    venues.sort(key=lambda v: (-v["score"], -v["matches"]))
    return {"q": q, "players": players[:limit], "teams": teams[:5], "venues": venues[:5]}
