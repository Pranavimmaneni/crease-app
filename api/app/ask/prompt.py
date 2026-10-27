"""Build the prompt for a new question (docs/PRD.md, Ask step 3).

It holds: the rules, the schema of the tables and views this question needs, the IDs of matched names,
and 3 to 5 close examples. Never data rows.
"""
import re

from app.ask.names import Parsed, normalize

RULES = """You write one PostgreSQL SELECT that answers a question about men's T20 cricket.
Reply with JSON only: {"refuse": bool, "reason": str, "sql": str, "answer_template": str, "big_number": str, "unit": str}.
- If the question is not about men's T20 cricket stats in these tables, set refuse true, give a short reason, and leave sql empty.
- Never refuse a men's T20 cricket stats question. "All T20 cricket" means all competitions: no competition filter.
- One SELECT. WITH and UNION are fine. Use only the tables below. No schema prefixes.
- Functions: count, sum, avg, min, max, round, coalesce, nullif, cast (::), case, extract, date_trunc, lower, upper, length, concat, substring, trim, greatest, least, abs, floor, ceil, row_number, rank, dense_rank, string_agg. Nothing else.
- Use the player_id, venue_id and team_id values given under "Matched names". Do not match names with LIKE.
- Prefer the mv_* views: they hold sums and counts per season, so add them up. They already leave out super overs.
- When you use deliveries, join innings and add NOT innings.is_super_over.
- Strike rate = runs * 100.0 / balls faced. Economy = runs conceded * 6.0 / legal balls. Average = runs / outs (NULLIF(outs, 0)).
- Batter balls faced = deliveries with wides = 0 (no-balls count). Bowler legal balls = is_legal. Runs conceded = runs_batter + wides + noballs.
- Batter outs: wickets.player_out_id (the non-striker can be out). 'retired hurt' and 'retired not out' are not outs. Bowler wickets: wickets.bowler_credited.
- Phases: 1 = powerplay (overs 1-6), 2 = middle (7-15), 3 = death (16-20). Use the phase column.
  In mv_innings_totals there is no phase column: a phase uses runs_p1/balls_p1, runs_p2/balls_p2 or runs_p3/balls_p3.
- Average first-innings score = SUM(first_inns_runs) / SUM(first_inns_count) from mv_venue_season (it leaves out no-result and D/L matches).
- Chase win % = SUM(chase_wins) * 100.0 / SUM(results) from mv_venue_season.
- Innings scores (fifties, hundreds, ducks, highest score) need one row per batter innings: SUM(runs_batter) from deliveries GROUP BY innings_id. A duck = out in that innings with 0 runs (he may have faced no ball, so start from his dismissals).
- Round rates with round(x, 1) for strike rate and average, round(x, 2) for economy. Give columns short snake_case names.
- For "best", "most" or "top" questions, set a sensible minimum of balls (say 100) and ORDER BY with LIMIT 20.
- "Per ball", "per over", "per innings", "how often", "rate" or "percentage" asks for a ratio, not a total. Rank by the ratio (sixes per ball = SUM(sixes) * 1.0 / SUM(balls_faced)), keep the minimum of balls, and return the counts too. The big_number is the ratio.
- Put names in the result (join players.full_name) so the answer can use them.
- answer_template: one plain sentence that uses {column_name} placeholders for result columns of the first row only. No other braces.
- big_number: the result column that holds the main number. unit: a few words, like "strike rate" or "runs per over"."""

SCHEMA = {
    "players": "players(player_id, full_name, scorecard_name, batting_hand 'R'/'L'/NULL, style_id)",
    "competitions": "competitions(competition_id, short_name: T20I=1, IPL=2, SMAT=3, BBL=4, CPL=5, VB=6 (T20 Blast), name)",
    "bowling_groups": "bowling_groups(style_id, bowling_group: 'Right-arm pace','Left-arm pace','Off-spin','Leg-spin','Left-arm orthodox','Left-arm wrist-spin'); a player with no style is 'Unknown'",
    "mv_batter_phase": "mv_batter_phase(batter_id, competition_id, season, phase, bowling_group, balls_faced, runs, outs, fours, sixes, dots) -- bowling_group of the bowler, 'Unknown' when not known",
    "mv_bowler_phase": "mv_bowler_phase(bowler_id, competition_id, season, phase, batter_hand 'R'/'L'/'U', legal_balls, runs_conceded, wickets, dots)",
    "mv_pitch_map": "mv_pitch_map(bowler_id, competition_id, season, pitch_length, pitch_line, legal_balls, runs_conceded, wickets) -- pitch_length: FULL_TOSS, YORKER, FULL, GOOD_LENGTH, SHORT_OF_A_GOOD_LENGTH, SHORT; pitch_line: WIDE_OUTSIDE_OFFSTUMP, OUTSIDE_OFFSTUMP, ON_THE_STUMPS, DOWN_LEG, WIDE_DOWN_LEG; only balls with location data",
    "mv_batter_venue": "mv_batter_venue(batter_id, venue_id, competition_id, season, balls_faced, runs, outs)",
    "mv_venue_season": "mv_venue_season(venue_id, competition_id, season, matches, results, chase_wins, first_inns_runs, first_inns_count, pace_wickets, spin_wickets, unknown_style_wickets) -- results = matches won by a side; chase win % = chase_wins / results; first innings leaves out no-result and D/L matches",
    "mv_innings_totals": "mv_innings_totals(innings_id, match_id, competition_id, season, venue_id, innings_no 1/2, batting_team_id, won, has_result, rain_method, runs, wickets, legal_balls, runs_p1, balls_p1, runs_p2, balls_p2, runs_p3, balls_p3)",
    "venues": "venues(venue_id, name, city, country)",
    "teams": "teams(team_id, name, is_international, canonical_team_id)",
    "matches": "matches(match_id, competition_id, season, match_date, venue_id, team1_id, team2_id, toss_winner_id, toss_decision 'bat'/'field', result 'win'/'tie'/'no result', winner_id, win_by_runs, win_by_wickets, method, player_of_match_id, stage)",
    "innings": "innings(innings_id, match_id, innings_no, batting_team_id, bowling_team_id, is_super_over, target_runs)",
    "deliveries": "deliveries(delivery_id, innings_id, match_id, competition_id, season, venue_id, over_no 0-based, ball_in_over, phase, batter_id, bowler_id, non_striker_id, runs_batter, runs_extras, runs_total, wides, noballs, byes, legbyes, is_legal, is_four, is_six, is_wicket)",
    "wickets": "wickets(delivery_id, wicket_no, player_out_id, kind, bowler_credited, fielder_id)",
    "match_players": "match_players(match_id, player_id, team_id)",
}

# Words that pull in a table. A word matches at its start, so "bowl" also catches "bowling" and "bowler".
# players, competitions and the two main stats views are always in: leaving one out made the model refuse.
ALWAYS = ["players", "competitions", "mv_batter_phase", "bowling_groups", "mv_bowler_phase"]
TABLE_WORDS = [
    (r"\b(length|line|yorker|bouncer|short ball|full toss|good length)", ["mv_pitch_map"]),
    (r"\b(venue|ground|stadium|at |chas|toss|first innings|total|par\b)", ["mv_venue_season", "mv_batter_venue", "venues"]),
    (r"\b(innings|total|powerplay score|run rate|team|chas|highest|lowest)", ["mv_innings_totals", "teams"]),
    (r"\b(match|won\b|win|toss|final|player of the match|captain)", ["matches", "teams"]),
    (r"\b(dismiss|out\b|caught|bowled|lbw|stump|run out|head to head|faced|over \d|ball by ball|in a row|hundred|"
     r"fifty|fifties|centur|duck|highest score|best score)", ["deliveries", "innings", "wickets"]),
]


def tables_for(p: Parsed) -> list[str]:
    text = normalize(p.question)
    chosen = list(ALWAYS)
    for pattern, tables in TABLE_WORDS:
        if re.search(pattern, text):
            chosen += tables
    if p.venues:
        chosen += ["mv_venue_season", "mv_batter_venue", "venues"]
    if p.teams:
        chosen += ["teams", "matches"]
    if len(chosen) == len(ALWAYS):
        chosen += ["deliveries", "innings", "wickets"]
    return list(dict.fromkeys(chosen))


def names_block(p: Parsed) -> str:
    lines = []
    for m in p.players:
        lines.append(f'- "{m.words}" = player {m.name} (player_id {m.id})')
    for m in p.venues:
        lines.append(f'- "{m.words}" = venue {m.name} (venue_id {m.id})')
    for m in p.teams:
        lines.append(f'- "{m.words}" = team {m.name} (team_id {m.id})')
    hints = []
    if p.comp:
        hints.append(f"competition {p.comp}")
    if p.season_from or p.season_to:
        hints.append(f"seasons {p.season_from or 'start'} to {p.season_to or 'latest'}")
    if p.phase:
        hints.append(f"phase {p.phase}")
    if p.groups:
        hints.append(f"bowling groups {', '.join(p.groups)}")
    if hints:
        lines.append("- Read from the question: " + "; ".join(hints))
    return "\n".join(lines) if lines else "- none"


def build(p: Parsed, examples: list[dict]) -> str:
    schema = "\n".join(SCHEMA[t] for t in tables_for(p))
    shots = "\n\n".join(f"Q: {e['question']}\nSQL: {e['sql_text']}" for e in examples)
    return (
        f"{RULES}\n\nTables:\n{schema}\n\nMatched names (use these IDs):\n{names_block(p)}\n\n"
        f"Examples:\n{shots}\n\nQuestion: {p.question}"
    )


def build_retry(prompt: str, sql: str, error: str) -> str:
    return f"{prompt}\n\nYour last SQL failed.\nSQL: {sql}\nError: {error}\nFix it and reply with the same JSON shape."
