"""Search (F2): players (names and nicknames), teams and venues, by trigram word similarity.

Players who share a name are told apart by their main team and their first and last season.
Note: '<%%' in the SQL is the pg_trgm operator '<%' (the % is doubled because the query has parameters).
"""
from psycopg import Connection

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
    params = {"q": q, "limit": limit}
    return {
        "q": q,
        "players": conn.execute(PLAYERS, params).fetchall(),
        "teams": conn.execute(TEAMS, {**params, "limit": 5}).fetchall(),
        "venues": conn.execute(VENUES, {**params, "limit": 5}).fetchall(),
    }
