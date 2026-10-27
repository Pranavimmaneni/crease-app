"""The 10 Ask templates (docs/PRD.md, "Templates"). Free: no model call, no quota.

Each template is fixed SQL with bound parameters. It runs as crease_ask like model SQL.
1. X's strike rate vs a bowling group      6. X vs bowler Y head to head
2. X's economy in a phase                  7. Chase win % at a venue
3. Best strike rate in a phase (min balls) 8. Average first-innings score at a venue
4. Best economy in a phase (min balls)     9. Most sixes in a season of a competition
5. Who gets X out most                    10. X's record at a venue
"""
import re
from dataclasses import dataclass, field

from app.ask.names import Parsed, normalize
from app.filters import Filters
from app.stats.rates import PHASES

DEFAULT_MIN_BALLS = 100  # leaderboards: shown in the answer, and the question can change it ("min 200 balls")
NOT_OUT_KINDS = "('retired hurt', 'retired not out')"
PHASE = "(%(phase)s::int IS NULL OR {a}phase = %(phase)s)"


@dataclass
class Template:
    id: int
    name: str
    sql: str
    params: dict
    big: str  # result column for the big number
    big_label: str
    title: str
    sentence: str  # filled from the first result row: {column} placeholders only
    compare: str | None = None  # result column shown next to the big number
    compare_label: str = ""
    breakdown: dict | None = None  # per-ball strip: who batted, and the filters
    extra_params: dict = field(default_factory=dict)


def _filters(p: Parsed) -> Filters:
    return Filters(p.comp, p.season_from, p.season_to)  # type: ignore[arg-type]


def _scope(p: Parsed) -> str:
    """'in IPL 2021-24', 'in the death overs' and so on, for titles and sentences."""
    bits = []
    if p.phase:
        bits.append(f"in the {PHASES[p.phase].lower()} overs" if p.phase != 3 else "at the death")
    if p.comp or p.season_from:
        comp = {"VB": "the T20 Blast", "T20I": "T20Is"}.get(p.comp or "", p.comp or "all T20")
        if p.season_from and p.season_to and p.season_from == p.season_to:
            years = str(p.season_from)
        elif p.season_from and p.season_to:
            years = f"{p.season_from}–{str(p.season_to)[2:]}"
        elif p.season_from:
            years = f"since {p.season_from}"
        else:
            years = ""
        bits.append(f"in {comp} {years}".strip())
    return " ".join(bits)


def _has(text: str, pattern: str) -> bool:
    return re.search(pattern, text) is not None


# Words that ask for something the "most sixes" template does not count: a rate, or a total that is not
# one season. Such questions go to the model instead of getting a wrong template answer.
RATE_WORDS = r"\b(per|every|rate|ratio|percent|percentage|average|avg|how often|frequency|fastest|quickest)\b|%"
NOT_ONE_SEASON = r"\b(innings|match|matches|game|games|career|ever|all time|history|overall|total|in a row)\b"


# ---------------------------------------------------------------- SQL

BATTER_VS_GROUP = f"""
SELECT SUM(runs) FILTER (WHERE bowling_group = ANY(%(groups)s)) AS runs,
       SUM(balls_faced) FILTER (WHERE bowling_group = ANY(%(groups)s)) AS balls,
       SUM(outs) FILTER (WHERE bowling_group = ANY(%(groups)s)) AS outs,
       ROUND(SUM(runs) FILTER (WHERE bowling_group = ANY(%(groups)s)) * 100.0
             / NULLIF(SUM(balls_faced) FILTER (WHERE bowling_group = ANY(%(groups)s)), 0), 1) AS strike_rate,
       ROUND(SUM(runs) * 100.0 / NULLIF(SUM(balls_faced), 0), 1) AS overall_strike_rate,
       SUM(balls_faced) AS overall_balls
FROM mv_batter_phase
WHERE batter_id = %(pid)s AND {Filters.where()} AND {PHASE.format(a='')}
"""

BOWLER_ECONOMY = f"""
SELECT SUM(legal_balls) FILTER (WHERE {PHASE.format(a='')}) AS balls,
       SUM(runs_conceded) FILTER (WHERE {PHASE.format(a='')}) AS runs_conceded,
       SUM(wickets) FILTER (WHERE {PHASE.format(a='')}) AS wickets,
       ROUND(SUM(runs_conceded) FILTER (WHERE {PHASE.format(a='')}) * 6.0
             / NULLIF(SUM(legal_balls) FILTER (WHERE {PHASE.format(a='')}), 0), 2) AS economy,
       ROUND(SUM(runs_conceded) * 6.0 / NULLIF(SUM(legal_balls), 0), 2) AS overall_economy
FROM mv_bowler_phase
WHERE bowler_id = %(pid)s AND {Filters.where()}
"""

BEST_STRIKE_RATE = f"""
SELECT p.full_name AS player, x.batter_id AS player_id, x.balls, x.runs,
       ROUND(x.runs * 100.0 / x.balls, 1) AS strike_rate
FROM (SELECT batter_id, SUM(balls_faced) AS balls, SUM(runs) AS runs
      FROM mv_batter_phase WHERE {Filters.where()} AND {PHASE.format(a='')}
      GROUP BY batter_id HAVING SUM(balls_faced) >= %(min_balls)s) x
JOIN players p ON p.player_id = x.batter_id
ORDER BY strike_rate DESC, x.balls DESC
LIMIT 20
"""

BEST_ECONOMY = f"""
SELECT p.full_name AS player, x.bowler_id AS player_id, x.balls, x.runs_conceded, x.wickets,
       ROUND(x.runs_conceded * 6.0 / x.balls, 2) AS economy
FROM (SELECT bowler_id, SUM(legal_balls) AS balls, SUM(runs_conceded) AS runs_conceded, SUM(wickets) AS wickets
      FROM mv_bowler_phase WHERE {Filters.where()} AND {PHASE.format(a='')}
      GROUP BY bowler_id HAVING SUM(legal_balls) >= %(min_balls)s) x
JOIN players p ON p.player_id = x.bowler_id
ORDER BY economy ASC, x.balls DESC
LIMIT 20
"""

WHO_GETS_OUT = f"""
WITH faced AS (
    SELECT d.bowler_id, SUM((d.wides = 0)::int) AS balls, SUM(d.runs_batter) AS runs, COUNT(w.delivery_id) AS dismissals
    FROM deliveries d
    JOIN innings i ON i.innings_id = d.innings_id
    LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.bowler_credited AND w.player_out_id = d.batter_id
    WHERE d.batter_id = %(pid)s AND NOT i.is_super_over AND {Filters.where('d.')} AND {PHASE.format(a='d.')}
    GROUP BY d.bowler_id
)
SELECT p.full_name AS bowler, f.bowler_id AS player_id, f.dismissals, f.balls, f.runs,
       ROUND(f.runs * 100.0 / NULLIF(f.balls, 0), 1) AS strike_rate
FROM faced f JOIN players p ON p.player_id = f.bowler_id
WHERE f.dismissals > 0
ORDER BY f.dismissals DESC, f.balls ASC
LIMIT 20
"""

HEAD_TO_HEAD = f"""
SELECT SUM((d.wides = 0)::int) AS balls, SUM(d.runs_batter) AS runs, COUNT(w.delivery_id) AS outs,
       ROUND(SUM(d.runs_batter) * 100.0 / NULLIF(SUM((d.wides = 0)::int), 0), 1) AS strike_rate,
       SUM(d.is_four::int) AS fours, SUM(d.is_six::int) AS sixes,
       SUM((d.wides = 0 AND d.runs_batter = 0)::int) AS dots
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.bowler_credited AND w.player_out_id = d.batter_id
WHERE d.batter_id = %(batter)s AND d.bowler_id = %(bowler)s AND NOT i.is_super_over
  AND {Filters.where('d.')} AND {PHASE.format(a='d.')}
"""

VENUE_CHASE = f"""
SELECT SUM(matches) AS matches, SUM(results) AS results, SUM(chase_wins) AS chase_wins,
       ROUND(SUM(chase_wins) * 100.0 / NULLIF(SUM(results), 0), 1) AS chase_win_percent,
       (SELECT ROUND(SUM(chase_wins) * 100.0 / NULLIF(SUM(results), 0), 1)
        FROM mv_venue_season WHERE {Filters.where()}) AS all_grounds_percent
FROM mv_venue_season
WHERE venue_id = %(vid)s AND {Filters.where()}
"""

VENUE_FIRST_INNINGS = f"""
SELECT SUM(first_inns_count) AS innings, SUM(first_inns_runs) AS runs,
       ROUND(SUM(first_inns_runs) * 1.0 / NULLIF(SUM(first_inns_count), 0), 1) AS average_first_innings,
       (SELECT ROUND(SUM(first_inns_runs) * 1.0 / NULLIF(SUM(first_inns_count), 0), 1)
        FROM mv_venue_season WHERE {Filters.where()}) AS all_grounds_average
FROM mv_venue_season
WHERE venue_id = %(vid)s AND {Filters.where()}
"""

MOST_SIXES = f"""
SELECT p.full_name AS player, x.batter_id AS player_id, c.short_name AS competition, x.season, x.sixes, x.balls
FROM (SELECT batter_id, competition_id, season, SUM(sixes) AS sixes, SUM(balls_faced) AS balls
      FROM mv_batter_phase WHERE {Filters.where()} AND {PHASE.format(a='')}
      GROUP BY batter_id, competition_id, season) x
JOIN players p ON p.player_id = x.batter_id
JOIN competitions c ON c.competition_id = x.competition_id
ORDER BY x.sixes DESC, x.balls ASC
LIMIT 20
"""

BATTER_AT_VENUE = f"""
SELECT SUM(runs) FILTER (WHERE venue_id = %(vid)s) AS runs,
       SUM(balls_faced) FILTER (WHERE venue_id = %(vid)s) AS balls,
       SUM(outs) FILTER (WHERE venue_id = %(vid)s) AS outs,
       ROUND(SUM(runs) FILTER (WHERE venue_id = %(vid)s) * 100.0
             / NULLIF(SUM(balls_faced) FILTER (WHERE venue_id = %(vid)s), 0), 1) AS strike_rate,
       ROUND(SUM(runs) FILTER (WHERE venue_id = %(vid)s) * 1.0
             / NULLIF(SUM(outs) FILTER (WHERE venue_id = %(vid)s), 0), 1) AS average,
       ROUND(SUM(runs) FILTER (WHERE venue_id <> %(vid)s) * 100.0
             / NULLIF(SUM(balls_faced) FILTER (WHERE venue_id <> %(vid)s), 0), 1) AS strike_rate_elsewhere
FROM mv_batter_venue
WHERE batter_id = %(pid)s AND {Filters.where()}
"""

BOWLER_AT_VENUE = f"""
SELECT SUM(d.is_legal::int) AS balls, SUM(d.runs_batter + d.wides + d.noballs) AS runs_conceded,
       COUNT(w.delivery_id) AS wickets,
       ROUND(SUM(d.runs_batter + d.wides + d.noballs) * 6.0 / NULLIF(SUM(d.is_legal::int), 0), 2) AS economy
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
LEFT JOIN wickets w ON w.delivery_id = d.delivery_id AND w.bowler_credited
WHERE d.bowler_id = %(pid)s AND d.venue_id = %(vid)s AND NOT i.is_super_over AND {Filters.where('d.')}
"""

# Every ball the batter faced under the same filters, in order (the "ball breakdown strip").
BREAKDOWN = f"""
SELECT d.innings_id, d.runs_batter, d.is_four, d.is_six,
       EXISTS (SELECT 1 FROM wickets w WHERE w.delivery_id = d.delivery_id AND w.player_out_id = d.batter_id
               AND w.kind NOT IN {NOT_OUT_KINDS}) AS out
FROM deliveries d
JOIN innings i ON i.innings_id = d.innings_id
JOIN players bw ON bw.player_id = d.bowler_id
LEFT JOIN bowling_groups g ON g.style_id = bw.style_id
WHERE d.batter_id = %(batter)s AND d.wides = 0 AND NOT i.is_super_over
  AND {Filters.where('d.')} AND {PHASE.format(a='d.')}
  AND (%(groups)s::text[] IS NULL OR COALESCE(g.bowling_group, 'Unknown') = ANY(%(groups)s))
  AND (%(bowler)s::int IS NULL OR d.bowler_id = %(bowler)s)
  AND (%(vid)s::int IS NULL OR d.venue_id = %(vid)s)
ORDER BY d.delivery_id
"""


# ---------------------------------------------------------------- matching

def match(p: Parsed, roles: dict[int, str] | None = None) -> Template | None:
    """Pick a template for the question, or None. roles maps player_id to 'batter' or 'bowler'."""
    text = normalize(p.question)
    roles = roles or {}
    f = _filters(p)
    base = {**f.params(), "phase": p.phase}
    scope = _scope(p)
    players, venues = p.players, p.venues

    # 6. X vs Y head to head
    if len(players) == 2 and _has(text, r"\b(vs|v|versus|against|head to head|h2h|face|faced|facing)\b"):
        a, b = players
        batter, bowler = (a, b) if roles.get(b.id) != "batter" or roles.get(a.id) == "batter" else (b, a)
        return Template(
            6, "head_to_head", HEAD_TO_HEAD, {**base, "batter": batter.id, "bowler": bowler.id},
            big="strike_rate", big_label="strike rate",
            title=f"{batter.name} vs {bowler.name}",
            sentence=f"{batter.name} has scored {{runs}} runs off {{balls}} balls against {bowler.name}"
                     f"{' ' + scope if scope else ''}, out {{outs}} times. Strike rate {{strike_rate}}.",
            breakdown={"batter": batter.id, "bowler": bowler.id},
        )

    # 5. Who gets X out most
    if len(players) == 1 and _has(text, r"\b(gets? .*out|dismiss(es|ed)?|nemesis|trouble[sd]?|bunny)\b"):
        x = players[0]
        return Template(
            5, "who_gets_out", WHO_GETS_OUT, {**base, "pid": x.id},
            big="dismissals", big_label="dismissals",
            title=f"Who gets {x.name} out",
            sentence=f"{{bowler}} has dismissed {x.name} {{dismissals}} times in {{balls}} balls{' ' + scope if scope else ''}.",
        )

    # 7 and 8. Venue questions
    if len(venues) == 1 and not players:
        v = venues[0]
        if _has(text, r"\b(first innings|average (score|total)|par|batting first|bat first|score|total)\b") and not _has(text, r"\bchas"):
            return Template(
                8, "venue_first_innings", VENUE_FIRST_INNINGS, {**base, "vid": v.id},
                big="average_first_innings", big_label="average first innings",
                title=f"First innings at {v.name}",
                sentence=f"The average first-innings score at {v.name}{' ' + scope if scope else ''} is "
                         "{average_first_innings} from {innings} innings. All grounds: {all_grounds_average}.",
                compare="all_grounds_average", compare_label="all grounds",
            )
        if _has(text, r"\b(chas\w*|toss|win|wins|bowl first|field first)\b"):
            return Template(
                7, "venue_chase", VENUE_CHASE, {**base, "vid": v.id},
                big="chase_win_percent", big_label="chasing side wins (%)",
                title=f"Chasing at {v.name}",
                sentence=f"Chasing sides won {{chase_wins}} of {{results}} results at {v.name}"
                         f"{' ' + scope if scope else ''} ({{chase_win_percent}}%). All grounds: {{all_grounds_percent}}%.",
                compare="all_grounds_percent", compare_label="all grounds (%)",
            )

    # 10. X's record at a venue
    if len(players) == 1 and len(venues) == 1:
        x, v = players[0], venues[0]
        if roles.get(x.id) == "bowler":
            return Template(
                10, "record_at_venue", BOWLER_AT_VENUE, {**base, "pid": x.id, "vid": v.id},
                big="economy", big_label="economy",
                title=f"{x.name} at {v.name}",
                sentence=f"{x.name} has taken {{wickets}} wickets at {v.name}{' ' + scope if scope else ''}, "
                         "economy {economy} from {balls} balls.",
            )
        return Template(
            10, "record_at_venue", BATTER_AT_VENUE, {**base, "pid": x.id, "vid": v.id},
            big="strike_rate", big_label="strike rate",
            title=f"{x.name} at {v.name}",
            sentence=f"{x.name} has {{runs}} runs off {{balls}} balls at {v.name}{' ' + scope if scope else ''}, "
                     "strike rate {strike_rate}, average {average}. Elsewhere: {strike_rate_elsewhere}.",
            compare="strike_rate_elsewhere", compare_label="elsewhere",
            breakdown={"batter": x.id, "vid": v.id},
        )

    # 1. X's strike rate vs a bowling group
    if len(players) == 1 and p.groups:
        x = players[0]
        return Template(
            1, "batter_vs_group", BATTER_VS_GROUP, {**base, "pid": x.id, "groups": p.groups},
            big="strike_rate", big_label="strike rate",
            title=f"{x.name} vs {p.group_words}",
            sentence=f"{x.name} scores at {{strike_rate}} against {p.group_words}{' ' + scope if scope else ''} "
                     "({balls} balls, {outs} outs). Against everyone: {overall_strike_rate}.",
            compare="overall_strike_rate", compare_label="vs everyone",
            breakdown={"batter": x.id, "groups": p.groups},
        )

    # 2. X's economy in a phase
    if len(players) == 1 and _has(text, r"\b(economy|econ|runs (an|per) over|expensive|economical)\b"):
        x = players[0]
        return Template(
            2, "bowler_economy", BOWLER_ECONOMY, {**base, "pid": x.id},
            big="economy", big_label="runs per over",
            title=f"{x.name}{' ' + scope if scope else ''}",
            sentence=f"{x.name} goes at {{economy}} an over{' ' + scope if scope else ''} "
                     "({balls} balls, {wickets} wickets). All phases: {overall_economy}.",
            compare="overall_economy", compare_label="all phases",
        )

    min_balls = p.min_balls or DEFAULT_MIN_BALLS
    if not players and not venues:
        # 9. Most sixes in a season
        if _has(text, r"\bmost sixes\b") and not _has(text, RATE_WORDS) and not _has(text, NOT_ONE_SEASON):
            return Template(
                9, "most_sixes", MOST_SIXES, base,
                big="sixes", big_label="sixes",
                title=f"Most sixes in a season{' ' + scope if scope else ''}",
                sentence="{player} hit {sixes} sixes in {competition} {season}, the most in one season"
                         f"{' ' + scope if scope else ''}.",
            )
        # 3. Best strike rate in a phase
        if _has(text, r"\b(fastest|quickest|best strike rate|highest strike rate|scores? fastest)\b"):
            return Template(
                3, "best_strike_rate", BEST_STRIKE_RATE, {**base, "min_balls": min_balls},
                big="strike_rate", big_label="strike rate",
                title=f"Fastest scorers{' ' + scope if scope else ''}",
                sentence=f"{{player}} scores fastest{' ' + scope if scope else ''}: strike rate {{strike_rate}} "
                         f"from {{balls}} balls (min {min_balls} balls).",
            )
        # 4. Best economy in a phase
        if _has(text, r"\b(best economy|most economical|cheapest|lowest economy|tightest)\b"):
            return Template(
                4, "best_economy", BEST_ECONOMY, {**base, "min_balls": min_balls},
                big="economy", big_label="runs per over",
                title=f"Best economy{' ' + scope if scope else ''}",
                sentence=f"{{player}} is the most economical{' ' + scope if scope else ''}: {{economy}} an over "
                         f"from {{balls}} balls (min {min_balls} balls).",
            )
    return None


def breakdown_params(t: Template, p: Parsed) -> dict:
    b = t.breakdown or {}
    return {**_filters(p).params(), "phase": p.phase, "batter": b["batter"], "groups": b.get("groups"),
            "bowler": b.get("bowler"), "vid": b.get("vid")}
