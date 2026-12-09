"""Ask templates on the Phase 3 warehouse (PRD v2 4.1: "template (about 30)"). Free: no model, no quota.

parse() reads names (exact aliases from ref_aliases), competition, season, phase, bowling kind, batting hand,
"min N balls" and "top N" from the question. match() picks one template only when the question clearly fits;
anything else goes to the stats agent. A wrong template answer is worse than a model call.
All SQL is fixed ANSI text with :name parameters (DuckDB and Postgres). Super overs are always left out.
Numbers in the sentence come only from the result row. Ball-level templates also give balls_sql, so the
sample can be shown (the same count as get_balls).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from app.ask import guard
from app.data.warehouse import QueryError, QueryTimeout, Warehouse, ask_warehouse

DEFAULT_MIN_BALLS = 100
DEFAULT_TOP = 5
POPULAR_MATCHES = 50  # a one-word player name counts only for a well-known player


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# ---------------------------------------------------------------- words

COMPETITIONS = [
    (r"\b(ipl|indian premier league)\b", 2, "IPL"), (r"\b(bbl|big bash( league)?)\b", 4, "BBL"),
    (r"\b(cpl|caribbean premier league)\b", 5, "CPL"), (r"\b(smat|syed mushtaq ali( trophy)?|mushtaq ali)\b", 3, "SMAT"),
    (r"\b(t20 blast|vitality blast|the blast)\b", 6, "VB"), (r"\b(sa20|sa 20)\b", 9, "SA20"),
    (r"\b(mlc|major league cricket)\b", 8, "MLC"), (r"\b(t20is?|t20 internationals?)\b", 1, "T20I"),
]
PHASES = [(r"\b(power ?play|first six overs|overs 1 (to )?6)\b", 1, "in the powerplay"),
          (r"\b(middle overs|overs 7 (to )?15)\b", 2, "in the middle overs"),
          (r"\b(death( overs)?|last (five|5) overs|overs 16 (to )?20)\b", 3, "in the death overs")]
KINDS = [  # (regex, SQL condition on core_ball b, words)
    (r"\b(left arm wrist spin|chinaman)\b", "b.bowl_kind = 'left-arm wrist-spin'", "left-arm wrist spin"),
    (r"\b(left arm orthodox( spin(ners?)?)?|slow left arm( orthodox)?)\b", "b.bowl_kind = 'left-arm orthodox'", "left-arm orthodox"),
    (r"\b(wrist spin(ners?)?)\b", "b.bowler_spin_type = 'wrist'", "wrist spin"),
    (r"\b(finger spin(ners?)?)\b", "b.bowler_spin_type = 'finger'", "finger spin"),
    (r"\b(leg ?spin(ners?)?|leg ?break|leggies?)\b", "b.bowl_kind = 'leg-spin'", "leg-spin"),
    (r"\b(off ?spin(ners?)?|off ?break|offies?)\b", "b.bowl_kind = 'off-spin'", "off-spin"),
    (r"\b(left arm (pace|seam(ers?)?|quicks?|fast))\b", "b.bowl_kind = 'left-arm pace'", "left-arm pace"),
    (r"\b(right arm (pace|seam(ers?)?|quicks?|fast))\b", "b.bowl_kind = 'right-arm pace'", "right-arm pace"),
    (r"\b(pace|pacers?|seam(ers?)?|quicks?|fast bowl(ing|ers?))\b", "b.bowler_pace_or_spin = 'pace'", "pace"),
    (r"\b(spin|spinners?)\b", "b.bowler_pace_or_spin = 'spin'", "spin"),
]
HANDS = [(r"\b(left handers?|left handed( batters?)?|lhbs?)\b", "L", "left-handers"),
         (r"\b(right handers?|right handed( batters?)?|rhbs?)\b", "R", "right-handers")]
STOP = set("""a an the and or of in on at to for vs v versus against with by from who what which how many much most
more best top is are was were has have had did does do his her their it its this that than per since between
""".split())


@dataclass
class Entity:
    kind: str  # player, team, venue
    id: int
    name: str
    start: int
    team_ids: tuple[int, ...] = ()  # teams: every team_id with the same canonical_team_id
    end: int = 0  # where the name ends in the normalized question


@dataclass
class Parsed:
    question: str
    text: str
    players: list[Entity] = field(default_factory=list)
    teams: list[Entity] = field(default_factory=list)
    venues: list[Entity] = field(default_factory=list)
    comp_id: int | None = None
    comp: str | None = None
    season_keys: list[str] = field(default_factory=list)
    season_words: str = ""
    date_from: str | None = None
    date_to: str | None = None
    phase: int | None = None
    phase_words: str = ""
    kind_sql: str | None = None
    kind_words: str = ""
    hand: str | None = None
    hand_words: str = ""
    min_balls: int | None = None
    top: int | None = None
    kind_against: bool = False  # the bowling kind comes right after "against", "v" or "facing"
    hand_against: bool = False  # the same for the batting hand
    used: list[tuple[int, int]] = field(default_factory=list)  # parts of the text that parse() understood
    unclear_name: bool = False  # a word looked like a name but could not be resolved for sure


# ---------------------------------------------------------------- reference data (cached)

@lru_cache
def _aliases() -> dict[str, list[tuple[str, int, str, bool]]]:
    out: dict[str, list] = {}
    for t, i, name, a, amb in ask_warehouse().query(
            "SELECT entity_type, entity_id, canonical_name, alias_norm, ambiguous FROM ref_aliases").rows:
        out.setdefault(a, []).append((t, int(i), name, bool(amb)))
    return out


@lru_cache
def _players() -> dict[int, tuple[str, int, str]]:
    """player_id -> (full_name, n_matches, last-name norm)."""
    return {int(i): (n or s, int(m or 0), norm(n or s).split(" ")[-1] if (n or s) else "")
            for i, s, n, m in ask_warehouse().query(
                "SELECT player_id, scorecard_name, full_name, n_matches FROM core_player").rows}


@lru_cache
def _roles() -> dict[int, str]:
    return {int(i): r.lower() for i, r in ask_warehouse().query(
        "SELECT player_id, playing_role FROM core_player WHERE playing_role IS NOT NULL").rows}


def _rate_unclear(p: Parsed, player_id: int) -> bool:
    """"Bumrah average": for a bowler or an all-rounder this can be the bowling rate."""
    if _has(p, r"(runs?|scored|score|fift(y|ies)|hundreds?|centur(y|ies)|sixes|fours|batting)"):
        return False
    role = _roles().get(player_id, "")
    if "round" in role:
        return _has(p, r"(average|dot)")
    return "bowl" in role


@lru_cache
def _last_names() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for pid, (_, m, last) in _players().items():
        if last and m >= POPULAR_MATCHES:
            out.setdefault(last, []).append(pid)
    return out


@lru_cache
def _teams() -> dict[int, tuple[str, int]]:
    return {int(i): (n, int(c or i)) for i, n, c in ask_warehouse().query(
        "SELECT team_id, name, canonical_team_id FROM teams").rows}


@lru_cache
def _seasons() -> list[tuple[int, str, str, str]]:
    return [(int(c), k, str(f), str(l)) for c, k, f, l in ask_warehouse().query(
        "SELECT competition_id, season_key, first_match_date, last_match_date FROM core_season").rows]


def season_key_for(comp_id: int, year: int) -> str | None:
    """The season whose first match is in `year`; else the one that ends in it (same rule as the agent prompt)."""
    rows = [s for s in _seasons() if s[0] == comp_id]
    first = [k for _, k, f, _ in rows if f[:4] == str(year)]
    if first:
        return first[0]
    last = [k for _, k, _, l in rows if l[:4] == str(year)]
    return last[0] if last else None


# ---------------------------------------------------------------- parse

def _grams(text: str) -> list[tuple[str, int]]:
    words = [(m.group(0), m.start()) for m in re.finditer(r"[a-z0-9]+", text)]
    out = []
    for size in (4, 3, 2, 1):
        for i in range(len(words) - size + 1):
            chunk = words[i:i + size]
            if chunk[0][0] in STOP or chunk[-1][0] in STOP:
                continue
            out.append((" ".join(w for w, _ in chunk), chunk[0][1]))
    return out


def _resolve(gram: str, start: int) -> tuple[Entity | None, bool]:
    """(entity, unclear). Exact alias first; one-word players only when clearly the best known."""
    found = _aliases().get(gram, [])
    players = _players()
    single = " " not in gram
    if found:
        types = {f[0] for f in found}
        if types == {"team"}:
            canon = {_teams().get(f[1], ("", f[1]))[1] for f in found}
            if len(canon) == 1:
                c = canon.pop()
                ids = tuple(sorted(t for t, (_, ct) in _teams().items() if ct == c))
                return Entity("team", c, _teams().get(c, (found[0][2], c))[0], start, ids), False
            return None, True
        if types == {"venue"} and len({f[1] for f in found}) == 1:
            return Entity("venue", found[0][1], found[0][2], start), False
        cands = [f for f in found if f[0] == "player"]
        if cands and types == {"player"}:
            if single:  # also players whose last name is this word
                ids = {f[1] for f in cands} | set(_last_names().get(gram, []))
            else:
                ids = {f[1] for f in cands}
            ranked = sorted(ids, key=lambda i: -players.get(i, ("", 0, ""))[1])
            best = ranked[0]
            best_m = players.get(best, ("", 0, ""))[1]
            second_m = players.get(ranked[1], ("", 0, ""))[1] if len(ranked) > 1 else 0
            if single and best_m < POPULAR_MATCHES:
                return None, True
            if len(ranked) > 1 and best_m < 3 * max(second_m, 1):
                return None, True
            return Entity("player", best, players.get(best, (found[0][2],))[0], start), False
        return None, True
    if single and gram in _last_names():
        ids = sorted(_last_names()[gram], key=lambda i: -players[i][1])
        if len(ids) == 1 or players[ids[0]][1] >= 3 * players[ids[1]][1]:
            return Entity("player", ids[0], players[ids[0]][0], start), False
        return None, True
    return None, False


def parse(question: str) -> Parsed:
    text = norm(question)
    p = Parsed(question=question, text=text)
    for rx, cid, short in COMPETITIONS:
        if m := re.search(rx, text):
            p.comp_id, p.comp = cid, short
            p.used.append(m.span())
            break
    for rx, ph, words in PHASES:
        if m := re.search(rx, text):
            p.phase, p.phase_words = ph, words
            p.used.append(m.span())
            break
    before = r"(?:\b(against|vs|v|versus|facing|to)\s+)?"
    for rx, cond, words in KINDS:
        if m := re.search(before + f"(?:{rx})", text):
            p.kind_sql, p.kind_words, p.kind_against = cond, words, bool(m.group(1))
            p.used.append(m.span())
            break
    for rx, h, words in HANDS:
        if m := re.search(before + f"(?:{rx})", text):
            p.hand, p.hand_words, p.hand_against = h, words, bool(m.group(1))
            p.used.append(m.span())
            break
    m = re.search(r"\b(min(imum)?( of)?|at least)\s+(\d{2,4})\s+balls( faced| bowled)?\b", text)
    p.min_balls = int(m.group(4)) if m else None
    if m:
        p.used.append(m.span())
    m = re.search(r"\btop\s+(\d{1,2})\b", text)
    p.top = int(m.group(1)) if m else None
    if m:
        p.used.append(m.span())
    _parse_seasons(p, text)
    taken: list[tuple[int, int]] = list(p.used)  # "ali" in "syed mushtaq ali" is not a player
    skip = re.compile("|".join(rx for rx, *_ in COMPETITIONS + PHASES + KINDS + HANDS))
    for gram, start in _grams(text):
        span = (start, start + len(gram))
        if any(span[0] < e and s < span[1] for s, e in taken) or skip.fullmatch(gram) or gram.isdigit():
            continue
        ent, unclear = _resolve(gram, start)
        if unclear:
            p.unclear_name = True
            taken.append(span)
            continue
        if ent is None:
            continue
        taken.append(span)
        ent.end = span[1]
        p.used.append(span)
        bucket = {"player": p.players, "team": p.teams, "venue": p.venues}[ent.kind]
        if all(e.id != ent.id for e in bucket):
            bucket.append(ent)
    for bucket in (p.players, p.teams, p.venues):
        bucket.sort(key=lambda e: e.start)
    return p


def _parse_seasons(p: Parsed, text: str) -> None:
    years: list[int] = []
    m = re.search(r"\b(20\d\d) (20)?(\d\d)\b", text)  # 2023-24 or 2021-24 (norm turns '-' into a space)
    if m:
        a, b = int(m.group(1)), int(f"{m.group(2) or str(m.group(1))[:2]}{m.group(3)}")
        if p.comp_id and b == a + 1 and f"{a}-{str(b)[2:]}" in {k for c, k, *_ in _seasons() if c == p.comp_id}:
            p.season_keys, p.season_words = [f"{a}-{str(b)[2:]}"], f"{a}-{str(b)[2:]}"
            p.used.append(m.span())
            return
        if b >= a:
            years = list(range(a, b + 1))
            p.used.append(m.span())
    if not years:
        m = re.search(r"\b(since|from|after)\s+(20\d\d)\b", text)
        if m:
            first = int(m.group(2)) + (1 if m.group(1) == "after" else 0)
            p.date_from, p.season_words = f"{first}-01-01", f"since {first}"
            p.used.append(m.span())
            return
        m = re.search(r"\b(20\d\d)\b", text)  # a second year stays unread, so no template answers (see unread())
        if m:
            years = [int(m.group(1))]
            p.used.append(m.span())
    if not years:
        return
    p.season_words = str(years[0]) if len(years) == 1 else f"{years[0]}-{str(years[-1])[2:]}"
    if p.comp_id:
        keys = [season_key_for(p.comp_id, y) for y in years]
        p.season_keys = [k for k in keys if k]
        if not p.season_keys:
            p.season_keys = ["none"]  # a season that does not exist: the template returns no rows
        elif len(p.season_keys) == 1:
            p.season_words = p.season_keys[0]  # say the season_key used: BBL 2023 -> 2023-24
    else:
        p.date_from, p.date_to = f"{years[0]}-01-01", f"{years[-1]}-12-31"


# ---------------------------------------------------------------- SQL pieces

def ball_where(p: Parsed, *, kind=True, hand=True, phase=True, alias="b") -> tuple[list[str], dict]:
    w, params = [f"NOT {alias}.is_super_over"], {}
    if p.comp_id:
        w.append(f"{alias}.competition_id = :cid")
        params["cid"] = p.comp_id
    if p.season_keys:
        names = [f"s{i}" for i in range(len(p.season_keys))]
        w.append(f"{alias}.season_key IN ({', '.join(':' + n for n in names)})")
        params.update(dict(zip(names, p.season_keys)))
    if p.date_from:
        w.append(f"{alias}.match_date >= :dfrom")
        params["dfrom"] = p.date_from
    if p.date_to:
        w.append(f"{alias}.match_date <= :dto")
        params["dto"] = p.date_to
    if phase and p.phase:
        w.append(f"{alias}.phase = :phase")
        params["phase"] = p.phase
    if kind and p.kind_sql:
        w.append(p.kind_sql.replace("b.", f"{alias}."))
    if hand and p.hand:
        w.append(f"{alias}.batter_hand = :hand")
        params["hand"] = p.hand
    return w, params


def match_where(p: Parsed, alias="m") -> tuple[list[str], dict]:
    w, params = ["1 = 1"], {}
    if p.comp_id:
        w.append(f"{alias}.competition_id = :cid")
        params["cid"] = p.comp_id
    if p.season_keys:
        names = [f"s{i}" for i in range(len(p.season_keys))]
        w.append(f"{alias}.season_key IN ({', '.join(':' + n for n in names)})")
        params.update(dict(zip(names, p.season_keys)))
    if p.date_from:
        w.append(f"{alias}.match_date >= :dfrom")
        params["dfrom"] = p.date_from
    if p.date_to:
        w.append(f"{alias}.match_date <= :dto")
        params["dto"] = p.date_to
    return w, params


def in_list(prefix: str, values) -> tuple[str, dict]:
    names = [f"{prefix}{i}" for i in range(len(values))]
    return ", ".join(":" + n for n in names), dict(zip(names, values))


def scope_words(p: Parsed, *, with_kind=True) -> str:
    bits = []
    if p.comp or p.season_words:
        bits.append(f"in {p.comp or 'all T20 competitions'} {p.season_words}".strip())
    else:
        bits.append("in all T20 competitions in the data")
    if p.phase_words:
        bits.append(p.phase_words)
    if with_kind and p.kind_words:
        bits.append(f"against {p.kind_words}")
    if with_kind and p.hand_words:
        bits.append(f"against {p.hand_words}")
    return " ".join(bits)


FACED = "SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END)"
LEGAL = "SUM(CASE WHEN b.is_legal THEN 1 ELSE 0 END)"
OUT_KINDS_EXCLUDED = "('retired hurt', 'retired not out')"


# ---------------------------------------------------------------- templates

@dataclass
class TemplateAnswer:
    template: str
    title: str
    sentence: str
    sql: str
    params: dict
    columns: list[str]
    rows: list[list]
    big_value: str | None = None
    big_label: str = ""
    balls_sql: str | None = None
    balls_params: dict = field(default_factory=dict)
    sample_balls: int | None = None
    sample_matches: int | None = None
    coverage_layer: str | None = None
    coverage_note: str | None = None
    status: str = "ok"


def _has(p: Parsed, rx: str) -> bool:
    return re.search(rx, p.text) is not None


# Words that do not change what is asked. "against", "between", "before", "by" + a hand, "last", "won" are not here.
PLAIN = r"a|an|the|of|in|on|at|to|for|by|with|is|are|was|were|has|have|had|did|does|do|his|her|their|who|what|which|" \
        r"how|many|much|and|s|show|me|tell|give|list|please|player|players|t20|t20s|cricket|all time|ever|" \
        r"history|career|overall|data|record|records|stats|numbers|matches|games"
BATTER, BOWLER = r"batters?|batsm[ae]n|batting", r"bowlers?|bowling"
SCORED = r"scored|score|scores|scoring|made|make|makes|hit|hits|got"
TAKEN = r"taken|took|take|takes|got|bowled"
# template: (words it may read, filters it uses). Any other word or filter sends the question to the agent.
READS: dict[str, tuple[str, str]] = {
    "player_batting": (rf"runs?|strike rates?|sr|average|half|fift(y|ies)|hundreds?|centur(y|ies)|sixes|fours|rate|"
                       rf"boundar(y|ies)|percentages?|percent|pct|dot balls?|total|balls faced|faced|{SCORED}|{BATTER}",
                       "kind phase"),
    "player_bowling": (rf"wickets?|econ|economy|rate|average|strike rate|dot balls?|percentages?|percent|pct|total|"
                       rf"balls bowled|{TAKEN}|{BOWLER}", "hand phase"),
    "head_to_head": (r"vs|v|versus|against|head to head|h2h|faces?|faced|facing|runs?|strike rate|sr|dismissals?|"
                     r"dismissed|outs?|times|matchup|balls|against each other", "phase"),
    "who_dismisses": (r"most|gets|got|get|out|dismisses|dismissed|dismiss|nemesis|bunny|often|times|bowlers?|wicket",
                      "phase top"),
    "dismissal_types": (r"dismissals?|types?|gets?|got|been|out|modes?|ways?|usually|dismissed", "phase"),
    "most_runs": (rf"most|runs|top|run|scorers?|leading|highest|total|{SCORED}|{BATTER}", "kind phase min top"),
    "most_wickets": (rf"most|wickets|wicket|top|takers?|leading|highest|total|{TAKEN}|{BOWLER}", "hand phase min top"),
    "most_sixes": (rf"most|sixes|total|{SCORED}|{BATTER}", "kind phase min top"),
    "most_fours": (rf"most|fours|total|{SCORED}|{BATTER}", "kind phase min top"),
    "best_strike_rate": (rf"best|highest|strike rates?|fastest|scorers?|scor(es?|ed)|top|{BATTER}", "kind phase min top"),
    "best_economy": (rf"most|best|lowest|econom(y|ies)|economical|tightest|rates?|top|{BOWLER}", "hand phase min top"),
    "most_dots": (rf"most|dot balls|total|{BOWLER}|bowled", "hand phase min top"),
    "highest_score": (rf"highest|individual|personal|best|innings|scores?|scored|{BATTER}", "top"),
    "best_figures": (rf"best|figures|innings|{BOWLER}", "top"),
    "most_hundreds": (rf"most|hundreds|centuries|tons|{SCORED}|{BATTER}", "top"),
    "most_fifties": (rf"most|fifties|half|centuries|{SCORED}|{BATTER}", "top"),
    "fastest_fifty": (rf"fastest|fifty|50|half century|balls|{SCORED}|{BATTER}", "top"),
    "hat_tricks": (r"hat|hattricks?|tricks?|there|been|taken|took|bowlers?", ""),
    "most_pom": (r"most|match|of the|awards?|pom|man|motm|won|winners?", "top"),
    "season_winner": (r"won|win|winners?|champions?|title|trophy|final|tournament|league", ""),
    "highest_total": (r"highest|biggest|largest|team|teams|totals?|scores?|innings|scored", "top"),
    "lowest_total": (r"lowest|smallest|team|teams|totals?|scores?|innings|scored", "top"),
    "team_record": (r"won|win|wins|play|played", ""),
    "venue_first_innings": (r"average|first|1st|innings|scores?|totals?|par|batting|bat|team|teams", ""),
    "venue_chase": (r"chas\w*|bowl|field|bowling|fielding|first|wins?|won|winning|percentages?|percent|pct|rates?|"
                    r"success|successful|often|teams?|sides?", ""),
    "caps": (r"capped|caps|debut(ed)?|when|make", ""),
}
READS["batter_at_venue"], READS["bowler_at_venue"] = READS["player_batting"], READS["player_bowling"]


def unread(p: Parsed, template: str) -> str:
    """The part of the question that this template would ignore. Not empty: the template must not answer."""
    words, uses = READS[template]
    if p.kind_sql and ("kind" not in uses or not p.kind_against):
        return p.kind_words
    if p.hand and ("hand" not in uses or not p.hand_against):
        return p.hand_words
    for name, value in (("phase", p.phase), ("min", p.min_balls), ("top", p.top)):
        if value and name not in uses:
            return name
    chars = list(p.text)
    for start, end in p.used:  # spans can overlap, so each character is marked, not cut
        chars[start:end] = "|" * (end - start)
    left = "".join(chars)
    more = "|seasons?|year|edition" if p.season_words else ""
    return re.sub(rf"\b({words}|{PLAIN}{more})\b|\|", " ", left).strip()


BATTING_WORDS = r"\b(runs?|scored|score|strike rate|sr|batting average|average|fift(y|ies)|hundreds?|centur(y|ies)|" \
                r"sixes|fours|boundar(y|ies)|boundary percentage|dot ball|batting)\b"
BOWLING_WORDS = r"\b(wickets?|economy|econ|bowling average|bowling strike rate|dot balls? bowled|bowling|bowled|" \
                r"maidens?|took)\b"
RATE_OR_MULTI = r"\b(per|every|ratio|how often|in a row|consecutive|fastest|quickest|slowest|innings by innings)\b"


def _player_batting(p: Parsed) -> TemplateAnswer | None:
    x = p.players[0]
    w, params = ball_where(p)
    params["pid"] = x.id
    where = " AND ".join(w)
    sql = f"""
SELECT SUM(b.runs_batter) AS runs, {FACED} AS balls,
       ROUND(100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0), 1) AS strike_rate,
       SUM(CASE WHEN b.is_four THEN 1 ELSE 0 END) AS fours, SUM(CASE WHEN b.is_six THEN 1 ELSE 0 END) AS sixes,
       ROUND(100.0 * SUM(CASE WHEN b.is_four OR b.is_six THEN 1 ELSE 0 END) / NULLIF({FACED}, 0), 1) AS boundary_pct,
       ROUND(100.0 * SUM(CASE WHEN b.is_ball_faced AND b.runs_batter = 0 THEN 1 ELSE 0 END) / NULLIF({FACED}, 0), 1) AS dot_pct,
       COUNT(DISTINCT b.match_id) AS matches,
       (SELECT COUNT(*) FROM core_ball o WHERE o.player_out_id = :pid AND o.wicket_kind NOT IN {OUT_KINDS_EXCLUDED}
          AND {where.replace('b.', 'o.')}) AS outs,
       (SELECT COUNT(*) FROM (SELECT b2.innings_id FROM core_ball b2 WHERE b2.batter_id = :pid
          AND {where.replace('b.', 'b2.')} GROUP BY b2.innings_id HAVING SUM(b2.runs_batter) >= 50
          AND SUM(b2.runs_batter) < 100) f) AS fifties,
       (SELECT COUNT(*) FROM (SELECT b3.innings_id FROM core_ball b3 WHERE b3.batter_id = :pid
          AND {where.replace('b.', 'b3.')} GROUP BY b3.innings_id HAVING SUM(b3.runs_batter) >= 100) h) AS hundreds
FROM core_ball b WHERE b.batter_id = :pid AND {where}"""
    focus = [(r"\bstrike rate|\bsr\b", "strike_rate", "strike rate"), (r"\bboundar(y|ies) (percentage|%)", "boundary_pct", "boundary %"),
             (r"\bdot ball", "dot_pct", "dot-ball %"), (r"\bhundreds?|centur(y|ies)", "hundreds", "hundreds"),
             (r"\bfift(y|ies)|half centur", "fifties", "fifties"), (r"\bsixes\b", "sixes", "sixes"), (r"\bfours\b", "fours", "fours"),
             (r"\baverage\b", "average", "batting average")]
    big, label = next(((c, lbl) for rx, c, lbl in focus if _has(p, rx)), ("runs", "runs"))
    if big in ("hundreds", "fifties") and (p.phase or p.kind_sql):
        return None  # milestones are per innings, not per phase or bowling kind
    return TemplateAnswer("player_batting", f"{x.name} batting", "", sql, params, [], [], big_label=label,
                          big_value=big, balls_sql=f"SELECT b.delivery_id FROM core_ball b WHERE b.batter_id = :pid "
                                                   f"AND b.is_ball_faced AND {where}", balls_params=dict(params),
                          coverage_layer="styles" if p.kind_sql else "batting_hand" if p.hand else None)


def _batting_sentence(t: TemplateAnswer, p: Parsed, r: dict) -> str:
    x = p.players[0].name
    avg = round(r["runs"] / r["outs"], 2) if r.get("outs") else None
    r["average"] = avg
    s = (f"{x} scored {r['runs']} runs off {r['balls']} balls {scope_words(p)} (strike rate {r['strike_rate']}, "
         f"{r['fours']} fours, {r['sixes']} sixes, out {r['outs']} times")
    s += f", average {avg})." if avg is not None else ", not out)."
    if not p.phase and not p.kind_sql and not p.hand:
        s += f" {r['fifties']} fifties and {r['hundreds']} hundreds in {r['matches']} matches."
    if t.big_value == "boundary_pct":
        s += f" Boundary percentage {r['boundary_pct']}%."
    if t.big_value == "dot_pct":
        s += f" Dot-ball percentage {r['dot_pct']}%."
    return s


def _player_bowling(p: Parsed) -> TemplateAnswer | None:
    x = p.players[0]
    w, params = ball_where(p, kind=False)
    params["pid"] = x.id
    where = " AND ".join(w)
    sql = f"""
SELECT SUM(b.bowler_wickets) AS wickets, {LEGAL} AS legal_balls, SUM(b.bowler_runs) AS runs,
       ROUND(6.0 * SUM(b.bowler_runs) / NULLIF({LEGAL}, 0), 2) AS economy,
       ROUND(1.0 * SUM(b.bowler_runs) / NULLIF(SUM(b.bowler_wickets), 0), 2) AS average,
       ROUND(1.0 * {LEGAL} / NULLIF(SUM(b.bowler_wickets), 0), 1) AS strike_rate,
       ROUND(100.0 * SUM(CASE WHEN b.is_legal AND b.bowler_runs = 0 THEN 1 ELSE 0 END) / NULLIF({LEGAL}, 0), 1) AS dot_pct,
       COUNT(DISTINCT b.match_id) AS matches
FROM core_ball b WHERE b.bowler_id = :pid AND {where}"""
    focus = [(r"\becon", "economy", "economy"), (r"\bbowling average|\baverage\b", "average", "bowling average"),
             (r"\bstrike rate", "strike_rate", "bowling strike rate"), (r"\bdot", "dot_pct", "dot-ball %")]
    big, label = next(((c, lbl) for rx, c, lbl in focus if _has(p, rx)), ("wickets", "wickets"))
    return TemplateAnswer("player_bowling", f"{x.name} bowling", "", sql, params, [], [], big_value=big, big_label=label,
                          balls_sql=f"SELECT b.delivery_id FROM core_ball b WHERE b.bowler_id = :pid AND b.is_legal "
                                    f"AND {where}", balls_params=dict(params),
                          coverage_layer="batting_hand" if p.hand else None)


def _bowling_sentence(t: TemplateAnswer, p: Parsed, r: dict) -> str:
    x = p.players[0].name
    s = (f"{x} took {r['wickets']} wickets in {r['legal_balls']} legal balls {scope_words(p, with_kind=False)}"
         f"{' against ' + p.hand_words if p.hand else ''}: economy {r['economy']}")
    s += f", average {r['average']}, strike rate {r['strike_rate']}" if r["wickets"] else ""
    return s + f", dot-ball % {r['dot_pct']}, in {r['matches']} matches."


def _head_to_head(p: Parsed) -> TemplateAnswer:
    a, b2 = p.players[0], p.players[1]
    w, params = ball_where(p, kind=False, hand=False)
    where = " AND ".join(w)
    params.update(bat=a.id, bowl=b2.id)
    sql = f"""
SELECT {FACED} AS balls, SUM(b.runs_batter) AS runs, SUM(b.bowler_wickets) AS dismissals,
       ROUND(100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0), 1) AS strike_rate,
       SUM(CASE WHEN b.is_four THEN 1 ELSE 0 END) AS fours, SUM(CASE WHEN b.is_six THEN 1 ELSE 0 END) AS sixes,
       SUM(CASE WHEN b.is_ball_faced AND b.runs_batter = 0 THEN 1 ELSE 0 END) AS dots, COUNT(DISTINCT b.match_id) AS matches
FROM core_ball b WHERE b.batter_id = :bat AND b.bowler_id = :bowl AND {where}"""
    return TemplateAnswer("head_to_head", f"{a.name} v {b2.name}", "", sql, params, [], [], "strike_rate", "strike rate",
                          balls_sql=f"SELECT b.delivery_id FROM core_ball b WHERE b.batter_id = :bat AND b.bowler_id = :bowl "
                                    f"AND b.is_ball_faced AND {where}", balls_params=dict(params))


def _who_dismisses(p: Parsed) -> TemplateAnswer:
    x = p.players[0]
    w, params = ball_where(p, kind=False, hand=False)
    where = " AND ".join(w)
    params["pid"] = x.id
    top = p.top or DEFAULT_TOP
    sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS bowler, SUM(b.bowler_wickets) AS dismissals, {FACED} AS balls,
       SUM(b.runs_batter) AS runs FROM core_ball b JOIN core_player pl ON pl.player_id = b.bowler_id
WHERE b.batter_id = :pid AND {where}
GROUP BY pl.player_id, COALESCE(pl.full_name, pl.scorecard_name) HAVING SUM(b.bowler_wickets) > 0
ORDER BY dismissals DESC, balls ASC, COALESCE(pl.full_name, pl.scorecard_name) LIMIT {int(top)}"""
    return TemplateAnswer("who_dismisses", f"Who gets {x.name} out", "", sql, params, [], [], "dismissals", "dismissals")


def _dismissal_types(p: Parsed) -> TemplateAnswer:
    x = p.players[0]
    w, params = ball_where(p, kind=False, hand=False)
    where = " AND ".join(w)
    params["pid"] = x.id
    sql = f"""
SELECT b.wicket_kind AS kind, COUNT(*) AS n FROM core_ball b
WHERE b.player_out_id = :pid AND b.wicket_kind NOT IN {OUT_KINDS_EXCLUDED} AND {where}
GROUP BY b.wicket_kind ORDER BY n DESC, b.wicket_kind"""
    return TemplateAnswer("dismissal_types", f"How {x.name} gets out", "", sql, params, [], [], "n", "dismissals")


def _at_venue(p: Parsed, bowling: bool) -> TemplateAnswer | None:
    x, v = p.players[0], p.venues[0]
    t = _player_bowling(p) if bowling else _player_batting(p)
    if t is None:
        return None
    t.sql = t.sql.replace("FROM core_ball b WHERE", "FROM core_ball b WHERE b.venue_id = :vid AND", 1)
    t.balls_sql = t.balls_sql.replace("FROM core_ball b WHERE", "FROM core_ball b WHERE b.venue_id = :vid AND", 1)
    if not bowling:  # the subqueries (outs, fifties, hundreds) must also be at the venue
        for a in ("o", "b2", "b3"):
            t.sql = t.sql.replace(f"core_ball {a} WHERE", f"core_ball {a} WHERE {a}.venue_id = :vid AND")
    t.params["vid"] = t.balls_params["vid"] = v.id
    t.template, t.title = ("bowler_at_venue" if bowling else "batter_at_venue"), f"{x.name} at {v.name}"
    return t


LEADERS = {  # name: (regex, per-player SQL expression, label, is_batting, order)
    "most_runs": (r"\bmost runs\b|\btop (run )?scorers?\b|\bleading run scorers?\b|\bhighest run scorers?\b",
                  "SUM(b.runs_batter)", "runs", True, "DESC"),
    "most_wickets": (r"\bmost wickets\b|\btop wicket takers?\b|\bleading wicket takers?\b|\bhighest wicket takers?\b",
                     "SUM(b.bowler_wickets)", "wickets", False, "DESC"),
    "most_sixes": (r"\bmost sixes\b", "SUM(CASE WHEN b.is_six THEN 1 ELSE 0 END)", "sixes", True, "DESC"),
    "most_fours": (r"\bmost fours\b", "SUM(CASE WHEN b.is_four THEN 1 ELSE 0 END)", "fours", True, "DESC"),
    "best_strike_rate": (r"\b(best|highest) strike rates?\b|\bfastest scorers?\b|\bscor(es?|ed) (the )?fastest\b|"
                         r"\bfastest (at|in) the (death|power ?play|middle)",
                         f"ROUND(100.0 * SUM(b.runs_batter) / NULLIF({FACED}, 0), 1)", "strike rate", True, "DESC"),
    "best_economy": (r"\b(best|lowest) econom(y|ies)\b|\bmost economical\b|\btightest\b",
                     f"ROUND(6.0 * SUM(b.bowler_runs) / NULLIF({LEGAL}, 0), 2)", "economy", False, "ASC"),
    "most_dots": (r"\bmost dot balls\b", "SUM(CASE WHEN b.is_legal AND b.bowler_runs = 0 THEN 1 ELSE 0 END)",
                  "dot balls", False, "DESC"),
}


def _leaderboard(p: Parsed, name: str) -> TemplateAnswer:
    rx, expr, label, batting, order = LEADERS[name]
    w, params = ball_where(p)
    where = " AND ".join(w)
    who = "b.batter_id" if batting else "b.bowler_id"
    balls = FACED if batting else LEGAL
    rated = name in ("best_strike_rate", "best_economy")
    min_balls = p.min_balls or (DEFAULT_MIN_BALLS if rated else 0)
    extra = (f", SUM(b.runs_batter) AS runs" if batting else ", SUM(b.bowler_runs) AS runs_conceded")
    if p.teams:
        tl, tp = in_list("tm", p.teams[0].team_ids)
        where += f" AND {'b.batting_team_id' if batting else 'b.bowling_team_id'} IN ({tl})"
        params.update(tp)
    top = p.top or DEFAULT_TOP
    sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, {expr} AS value, {balls} AS balls{extra}, COUNT(DISTINCT b.match_id) AS matches,
       pl.player_id
FROM core_ball b JOIN core_player pl ON pl.player_id = {who}
WHERE {where}
GROUP BY pl.player_id, COALESCE(pl.full_name, pl.scorecard_name){f' HAVING {balls} >= {int(min_balls)}' if min_balls else ''}
ORDER BY value {order}, balls {'DESC' if rated else 'ASC'}, COALESCE(pl.full_name, pl.scorecard_name) LIMIT {int(top)}"""
    t = TemplateAnswer(name, label, "", sql, params, [], [], "value", label,
                       coverage_layer="styles" if p.kind_sql else "batting_hand" if p.hand else None)
    # the leader's balls (filled after the query: :leader = first row's player_id)
    t.balls_sql = (f"SELECT b.delivery_id FROM core_ball b WHERE {who} = :leader AND "
                   f"{'b.is_ball_faced' if batting else 'b.is_legal'} AND {where}")
    t.balls_params = dict(params)
    t.min_balls = min_balls  # type: ignore[attr-defined]
    return t


def _innings_records(p: Parsed, name: str) -> TemplateAnswer:
    w, params = ball_where(p, kind=False, hand=False, phase=False)
    where = " AND ".join(w)
    top = p.top or DEFAULT_TOP
    if name == "highest_score":
        sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, SUM(b.runs_batter) AS runs, {FACED} AS balls, b.match_date
FROM core_ball b JOIN core_player pl ON pl.player_id = b.batter_id WHERE {where}
GROUP BY b.innings_id, b.match_date, pl.player_id, COALESCE(pl.full_name, pl.scorecard_name)
ORDER BY runs DESC, balls ASC, b.match_date LIMIT {int(top)}"""
        return TemplateAnswer(name, "Highest individual scores", "", sql, params, [], [], "runs", "runs")
    if name == "best_figures":
        sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, SUM(b.bowler_wickets) AS wickets, SUM(b.bowler_runs) AS runs, b.match_date
FROM core_ball b JOIN core_player pl ON pl.player_id = b.bowler_id WHERE {where}
GROUP BY b.innings_id, b.match_date, pl.player_id, COALESCE(pl.full_name, pl.scorecard_name)
ORDER BY wickets DESC, runs ASC, b.match_date LIMIT {int(top)}"""
        return TemplateAnswer(name, "Best bowling figures", "", sql, params, [], [], "wickets", "wickets")
    if name in ("most_hundreds", "most_fifties"):
        cond = "SUM(b.runs_batter) >= 100" if name == "most_hundreds" else \
            "SUM(b.runs_batter) >= 50 AND SUM(b.runs_batter) < 100"
        sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, COUNT(*) AS n FROM (
  SELECT b.innings_id, b.batter_id FROM core_ball b WHERE {where} GROUP BY b.innings_id, b.batter_id HAVING {cond}) x
JOIN core_player pl ON pl.player_id = x.batter_id
GROUP BY pl.player_id, COALESCE(pl.full_name, pl.scorecard_name) ORDER BY n DESC, COALESCE(pl.full_name, pl.scorecard_name) LIMIT {int(top)}"""
        return TemplateAnswer(name, name.replace("_", " ").capitalize(), "", sql, params, [], [], "n",
                              "hundreds" if name == "most_hundreds" else "fifties")
    if name == "fastest_fifty":
        sql = f"""
WITH c AS (SELECT b.innings_id, b.match_date, b.batter_id,
  SUM(b.runs_batter) OVER (PARTITION BY b.innings_id, b.batter_id ORDER BY b.over_no, b.ball_seq ROWS UNBOUNDED PRECEDING) AS cum_runs,
  SUM(CASE WHEN b.is_ball_faced THEN 1 ELSE 0 END) OVER (PARTITION BY b.innings_id, b.batter_id ORDER BY b.over_no, b.ball_seq
      ROWS UNBOUNDED PRECEDING) AS cum_balls
  FROM core_ball b WHERE {where})
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, MIN(c.cum_balls) AS balls, c.match_date FROM c
JOIN core_player pl ON pl.player_id = c.batter_id WHERE c.cum_runs >= 50
GROUP BY c.innings_id, c.match_date, pl.player_id, COALESCE(pl.full_name, pl.scorecard_name) ORDER BY balls, c.match_date, COALESCE(pl.full_name, pl.scorecard_name)
LIMIT {int(top)}"""
        return TemplateAnswer(name, "Fastest fifties", "", sql, params, [], [], "balls", "balls")
    if name == "hat_tricks":
        sql = f"""
WITH s AS (SELECT b.innings_id, b.match_date, b.bowler_id, b.bowler_wickets,
  LAG(b.bowler_wickets, 1) OVER w AS w1, LAG(b.bowler_wickets, 2) OVER w AS w2 FROM core_ball b WHERE {where}
  WINDOW w AS (PARTITION BY b.innings_id, b.bowler_id ORDER BY b.over_no, b.ball_seq))
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, MIN(s.match_date) AS match_date FROM s JOIN core_player pl ON pl.player_id = s.bowler_id
WHERE s.bowler_wickets > 0 AND s.w1 > 0 AND s.w2 > 0
GROUP BY s.innings_id, pl.player_id, COALESCE(pl.full_name, pl.scorecard_name) ORDER BY match_date, COALESCE(pl.full_name, pl.scorecard_name)"""
        return TemplateAnswer(name, "Hat-tricks", "", sql, params, [], [], None, "hat-tricks")
    raise ValueError(name)


def _team_record(p: Parsed) -> TemplateAnswer:
    t = p.teams[0]
    w, params = match_where(p)
    tl, tp = in_list("tm", t.team_ids)
    params.update(tp)
    league = _has(p, r"\b(league stage|points table|group stage)\b")
    sql = f"""
SELECT COUNT(*) AS played,
       SUM(CASE WHEN m.winner_id IN ({tl}) OR m.super_over_winner_id IN ({tl}) THEN 1 ELSE 0 END) AS won,
       SUM(CASE WHEN m.result = 'no result' THEN 1 ELSE 0 END) AS no_result,
       SUM(CASE WHEN m.result = 'tie' AND m.super_over_winner_id IS NULL THEN 1 ELSE 0 END) AS tied
FROM matches m WHERE (m.team1_id IN ({tl}) OR m.team2_id IN ({tl})) AND {' AND '.join(w)}
{'AND m.stage IS NULL' if league else ''}"""
    return TemplateAnswer("team_record", f"{t.name} results", "", sql, params, [], [], "won", "wins")


def _team_totals(p: Parsed, lowest: bool) -> TemplateAnswer:
    w, params = match_where(p)
    extra = ""
    if p.teams:
        tl, tp = in_list("tm", p.teams[0].team_ids)
        extra = f" AND s.batting_team_id IN ({tl})"
        params.update(tp)
    if p.venues:
        extra += " AND m.venue_id = :vid"
        params["vid"] = p.venues[0].id
    top = p.top or DEFAULT_TOP
    order = "s.runs ASC, s.wickets DESC" if lowest else "s.runs DESC, s.wickets ASC"
    full = " AND (s.all_out OR s.full_innings)" if lowest else ""  # a lowest total needs a completed innings
    sql = f"""
SELECT t.name AS team, o.name AS opponent, s.runs, s.wickets, m.match_date
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id
JOIN teams t ON t.team_id = s.batting_team_id JOIN teams o ON o.team_id = s.bowling_team_id
WHERE NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result' AND {' AND '.join(w)}{extra}{full}
ORDER BY {order}, m.match_date LIMIT {int(top)}"""
    name = "lowest_total" if lowest else "highest_total"
    return TemplateAnswer(name, "Lowest team totals" if lowest else "Highest team totals", "", sql, params, [], [],
                          "runs", "runs")


def _season_winner(p: Parsed) -> TemplateAnswer:
    w, params = match_where(p)
    sql = f"""
SELECT w.name AS winner, CASE WHEN m.team1_id = m.winner_id THEN t2.name ELSE t1.name END AS runner_up,
       m.season_key, m.match_date
FROM matches m JOIN teams w ON w.team_id = COALESCE(m.winner_id, m.super_over_winner_id)
JOIN teams t1 ON t1.team_id = m.team1_id JOIN teams t2 ON t2.team_id = m.team2_id
WHERE m.stage = 'Final' AND {' AND '.join(w)} ORDER BY m.match_date"""
    return TemplateAnswer("season_winner", "Champions", "", sql, params, [], [], "winner", "winner")


def _venue_first_innings(p: Parsed) -> TemplateAnswer:
    v = p.venues[0]
    w, params = match_where(p)
    params["vid"] = v.id
    sql = f"""
SELECT COUNT(*) AS innings, ROUND(AVG(1.0 * s.runs), 1) AS avg_first_innings,
       MAX(s.runs) AS highest, MIN(CASE WHEN s.all_out OR s.full_innings THEN s.runs END) AS lowest_completed
FROM core_innings_summary s JOIN matches m ON m.match_id = s.match_id
WHERE s.innings_no = 1 AND NOT s.is_super_over AND m.result IS DISTINCT FROM 'no result' AND m.venue_id = :vid
  AND {' AND '.join(w)}"""
    return TemplateAnswer("venue_first_innings", f"First innings at {v.name}", "", sql, params, [], [],
                          "avg_first_innings", "average first innings")


def _venue_chase(p: Parsed) -> TemplateAnswer:
    v = p.venues[0]
    w, params = match_where(p, alias="c")
    params["vid"] = v.id
    sql = f"""
SELECT COUNT(*) AS results, SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) AS chase_wins,
       ROUND(100.0 * SUM(CASE WHEN c.chase_won THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 1) AS chase_win_pct,
       SUM(CASE WHEN c.toss_decision = 'field' THEN 1 ELSE 0 END) AS chose_to_field
FROM core_match_context c WHERE c.venue_id = :vid AND c.chase_won IS NOT NULL AND {' AND '.join(w)}"""
    return TemplateAnswer("venue_chase", f"Chasing at {v.name}", "", sql, params, [], [], "chase_win_pct",
                          "chasing side wins (%)")


def _most_pom(p: Parsed) -> TemplateAnswer:
    w, params = match_where(p)
    top = p.top or DEFAULT_TOP
    sql = f"""
SELECT COALESCE(pl.full_name, pl.scorecard_name) AS player, COUNT(*) AS awards FROM matches m JOIN core_player pl ON pl.player_id = m.player_of_match_id
WHERE {' AND '.join(w)} GROUP BY pl.player_id, COALESCE(pl.full_name, pl.scorecard_name) ORDER BY awards DESC, COALESCE(pl.full_name, pl.scorecard_name) LIMIT {int(top)}"""
    return TemplateAnswer("most_pom", "Most player-of-the-match awards", "", sql, params, [], [], "awards", "awards")


def _caps(p: Parsed) -> TemplateAnswer:
    x = p.players[0]
    sql = """
SELECT p.t20i_capped, p.t20i_first_date, p.odi_capped, p.odi_first_date, p.test_capped, p.test_first_date, p.country,
       EXISTS (SELECT 1 FROM stg_player_caps s WHERE s.player_id = p.player_id) AS in_caps_list
FROM core_player p WHERE p.player_id = :pid"""
    return TemplateAnswer("caps", f"Is {x.name} capped?", "", sql, {"pid": x.id}, [], [], None, "caps")


# ---------------------------------------------------------------- match

def match(p: Parsed) -> TemplateAnswer | None:
    """One template, or None (then the agent answers). A template answers only when it reads the whole question."""
    t = _match(p)
    return None if t is None or unread(p, t.template) else t


def _match(p: Parsed) -> TemplateAnswer | None:
    if p.unclear_name or _has(p, r"\b(women|odi|test match|tests)\b") and not _has(p, r"\bcapped\b"):
        return None
    if _has(p, r"\b(line|length|yorker|wagon|zone|shot|speed|kph|pace of|weather|dew|commentary|beaten|"
               r"impact player|captain|keeper|toss)\b"):
        return None  # these need coverage checks or layers the templates do not use
    if _has(p, r"\b(world cup|asia cup|champions trophy|qualifiers?|group (stage|table)|first round|"
               r"super (8|10|12|eight|six)|semi finals?|playoffs?|knockouts?|eliminator)\b"):
        return None  # an event or stage inside a competition: the templates filter whole seasons only
    np_, nt, nv = len(p.players), len(p.teams), len(p.venues)
    has_rate = _has(p, RATE_OR_MULTI)

    if np_ == 1 and nt == 0 and _has(p, r"\b(capped|caps|debut(ed)?)\b"):
        if _has(p, r"\bhow many\b") or p.season_words or nv or p.comp not in (None, "T20I"):
            return None  # the table has the first match in each format, not the number of caps or a league debut
        return _caps(p)
    if np_ == 2 and nt == 0 and nv == 0 and _has(p, r"\b(vs|v|versus|against|head to head|h2h|face|faced|facing)\b"):
        return _head_to_head(p)
    if np_ == 1 and nt == 0 and nv == 0:
        if _has(p, r"\b(dismissal types?|how (does|did|has) .{0,30}(get|got|been) out|modes? of dismissal|ways? .{0,10}out)\b"):
            return _dismissal_types(p)
        if _has(p, r"\b(who (gets|got|has got|dismisses|dismissed) .{0,30}(out|most)|nemesis|bunny|dismissed .{0,30} most)\b"):
            return _who_dismisses(p)
    if np_ == 1 and nt == 0 and nv <= 1 and not has_rate:
        bowling = _has(p, BOWLING_WORDS) and not _has(p, r"\b(runs scored|scored|strike rate)\b")
        batting = _has(p, BATTING_WORDS) and not _has(p, r"\b(wickets?|economy|bowling)\b")
        if bowling == batting:
            return None
        if batting and _rate_unclear(p, p.players[0].id):
            return None
        if nv == 1:
            return _at_venue(p, bowling)
        return _player_bowling(p) if bowling else _player_batting(p)
    if np_ == 0 and nv == 0 and nt <= 1:
        for name in LEADERS:
            if _has(p, LEADERS[name][0]) and not _has(p, r"\b(innings|match|in an? (innings|match|over))\b"):
                if nt == 1 and name not in ("most_runs", "most_wickets", "most_sixes", "most_fours"):
                    return None
                return _leaderboard(p, name)
        if nt == 0:
            if _has(p, r"\b(highest (individual|personal) scores?|highest scores? by a (batter|player)|best innings)\b"):
                return _innings_records(p, "highest_score")
            if _has(p, r"\bbest (bowling )?figures\b"):
                return _innings_records(p, "best_figures")
            if _has(p, r"\bmost (hundreds|centuries|tons)\b"):
                return _innings_records(p, "most_hundreds")
            if _has(p, r"\bmost (fifties|half centuries)\b"):
                return _innings_records(p, "most_fifties")
            if _has(p, r"\bfastest (fifty|50|half century)\b"):
                return _innings_records(p, "fastest_fifty")
            if _has(p, r"\bhat ?tricks?\b"):
                return _innings_records(p, "hat_tricks")
            if _has(p, r"\b(player of the match|pom|man of the match|motm)\b") and _has(p, r"\bmost\b"):
                return _most_pom(p)
            if p.comp and _has(p, r"\b(who won|winners?|champions?|won the (title|trophy|final))\b") \
                    and not _has(p, r"\b(most|how many)\b"):
                return _season_winner(p)
        if _has(p, r"\b(highest|biggest|largest) (team )?totals?\b"):
            return _team_totals(p, lowest=False)
        if _has(p, r"\b(lowest|smallest) (team )?totals?\b"):
            return _team_totals(p, lowest=True)
    if nt == 1 and np_ == 0 and nv == 0 and _has(p, r"\bhow many (matches|games)\b.*\b(win|won|play|played)\b"):
        if not (p.season_keys or p.date_from or p.comp):
            return None
        return _team_record(p)
    if nv == 1 and np_ == 0 and nt == 0:
        if _has(p, r"\b(highest|biggest) (team )?totals?\b"):
            return _team_totals(p, lowest=False)
        if _has(p, r"\b(first innings|average (score|total)|par score|batting first|bat first)\b") and not _has(p, r"\bchas"):
            return _venue_first_innings(p)
        if _has(p, r"\b(chas\w*|bowl first|field first)\b"):
            return _venue_chase(p)
    return None


# ---------------------------------------------------------------- run

CAPS_LIST = "stg_player_caps"  # the outside caps list; a player with no row in it has unknown caps


def _caps_coverage(t: TemplateAnswer, wh: Warehouse) -> None:
    """Caps come from an outside list, not the match data: say how many players it covers (numbers from SQL)."""
    try:
        listed, total = wh.query(f"SELECT (SELECT COUNT(DISTINCT player_id) FROM {CAPS_LIST}), "
                                 f"(SELECT COUNT(*) FROM core_player)").rows[0]
    except (QueryError, QueryTimeout):
        t.coverage_note = "Coverage note: caps come from an outside list, not from the match data."
        return
    t.coverage_note = (f"Coverage note: caps come from an outside list, not from the match data. The list has "
                       f"{listed} of the {total} players ({100.0 * listed / max(total, 1):.0f}%).")


def _coverage(t: TemplateAnswer, p: Parsed, wh: Warehouse) -> None:
    if t.template == "caps":
        _caps_coverage(t, wh)
        return
    if not t.coverage_layer:
        return
    from app.tools.base import ToolContext
    from app.tools.stats_tools import check_coverage

    ctx = ToolContext(warehouse=wh, pages=wh, allowed=frozenset())
    season = p.season_keys[0] if len(p.season_keys) == 1 else None
    out = check_coverage(ctx, t.coverage_layer, p.comp, season)
    t.coverage_note = out.get("coverage_note")
    if out.get("pct") is not None and out["pct"] < 20:
        t.status = "refused"


def _sentence(t: TemplateAnswer, p: Parsed, cols: list[str], rows: list[list]) -> str:
    if not rows:
        return ""
    r = dict(zip(cols, rows[0]))
    if t.template in ("player_batting", "batter_at_venue"):
        if not r.get("balls"):
            return ""
        s = _batting_sentence(t, p, r)
        return s.replace(scope_words(p), f"at {p.venues[0].name} {scope_words(p)}") if p.venues else s
    if t.template in ("player_bowling", "bowler_at_venue"):
        if not r.get("legal_balls"):
            return ""
        s = _bowling_sentence(t, p, r)
        sw = scope_words(p, with_kind=False)
        return s.replace(sw, f"at {p.venues[0].name} {sw}", 1) if p.venues else s
    if t.template == "head_to_head":
        if not r.get("balls"):
            return ""
        a, b = p.players[0].name, p.players[1].name
        return (f"{a} has scored {r['runs']} runs off {r['balls']} balls against {b} {scope_words(p, with_kind=False)}, "
                f"strike rate {r['strike_rate']}, out {r['dismissals']} times to {b} ({r['matches']} matches).")
    if t.template == "who_dismisses":
        return (f"{r['bowler']} has dismissed {p.players[0].name} most often {scope_words(p, with_kind=False)}: "
                f"{r['dismissals']} times in {r['balls']} balls.")
    if t.template == "dismissal_types":
        total = sum(x[1] for x in rows)
        return f"{p.players[0].name} has been out {total} times {scope_words(p, with_kind=False)}: " + \
            ", ".join(f"{k} {n}" for k, n in rows) + "."
    if t.template in LEADERS:
        mb = getattr(t, "min_balls", 0)
        team = f" for {p.teams[0].name}" if p.teams else ""
        unit = {"runs": "runs", "wickets": "wickets", "sixes": "sixes", "fours": "fours", "dot balls": "dot balls"}
        val = f"{r['value']} {unit[t.big_label]}" if t.big_label in unit else f"{t.big_label} {r['value']}"
        return (f"{r['player']}{team} leads {scope_words(p)} with {val} ({r['balls']} balls, {r['matches']} matches)"
                f"{f'; minimum {mb} balls' if mb else ''}.")
    if t.template == "highest_score":
        return f"The highest score {scope_words(p, with_kind=False)} is {r['runs']} off {r['balls']} balls by {r['player']} on {r['match_date']}."
    if t.template == "best_figures":
        return f"The best figures {scope_words(p, with_kind=False)} are {r['wickets']}/{r['runs']} by {r['player']} on {r['match_date']}."
    if t.template in ("most_hundreds", "most_fifties"):
        return f"{r['player']} has the most {t.big_label} {scope_words(p, with_kind=False)}: {r['n']}."
    if t.template == "fastest_fifty":
        return f"The fastest fifty {scope_words(p, with_kind=False)} took {r['balls']} balls, by {r['player']} on {r['match_date']}."
    if t.template == "hat_tricks":
        return f"There have been {len(rows)} hat-tricks {scope_words(p, with_kind=False)}, the latest by {rows[-1][0]} on {rows[-1][1]}."
    if t.template == "team_record":
        nr = f", {r['no_result']} no result" if r["no_result"] else ""
        tied = f", {r['tied']} tied" if r["tied"] else ""
        return f"{p.teams[0].name} won {r['won']} of {r['played']} matches {scope_words(p, with_kind=False)}{nr}{tied}."
    if t.template in ("highest_total", "lowest_total"):
        word = "lowest completed" if t.template == "lowest_total" else "highest"
        where = (f"at {p.venues[0].name} " if p.venues else "") + (f"by {p.teams[0].name} " if p.teams else "")
        return (f"The {word} total {where}{scope_words(p, with_kind=False)} is {r['runs']}/{r['wickets']} by {r['team']} "
                f"v {r['opponent']} on {r['match_date']}.")
    if t.template == "season_winner":
        if len(rows) == 1:
            return f"{r['winner']} won {p.comp} {r['season_key']}, beating {r['runner_up']} in the final."
        return f"{p.comp} winners: " + "; ".join(f"{x[2]} {x[0]}" for x in rows) + "."
    if t.template == "venue_first_innings":
        if not r.get("innings"):
            return ""
        return (f"The average first-innings score at {p.venues[0].name} {scope_words(p, with_kind=False)} is "
                f"{r['avg_first_innings']} from {r['innings']} innings (highest {r['highest']}).")
    if t.template == "venue_chase":
        if not r.get("results"):
            return ""
        return (f"Chasing sides won {r['chase_wins']} of {r['results']} matches with a result at {p.venues[0].name} "
                f"{scope_words(p, with_kind=False)} ({r['chase_win_pct']}%).")
    if t.template == "most_pom":
        return f"{r['player']} has the most player-of-the-match awards {scope_words(p, with_kind=False)}: {r['awards']}."
    if t.template == "caps":
        x = p.players[0].name
        if not r.get("in_caps_list"):  # no row in the outside list: "not capped" would be a guess
            return f"Crease does not know if {x} is capped: the caps list has no entry for {x}."
        parts = [f"{fmt} ({'capped, first match ' + str(r[d]) if r[c] else 'not capped'})"
                 for fmt, c, d in (("T20I", "t20i_capped", "t20i_first_date"), ("ODI", "odi_capped", "odi_first_date"),
                                   ("Test", "test_capped", "test_first_date"))]
        return f"{x}: " + ", ".join(parts) + "."
    return ""


def answer(question: str, wh: Warehouse | None = None) -> TemplateAnswer | None:
    """Parse, match and run. None when no template fits (the agent answers).
    W-45: an off-topic or betting question gets a refused answer here, before any template, router or model."""
    stop = guard.check(question)
    if stop is not None:
        return TemplateAnswer(template=f"guard_{stop.kind}", title=question.strip()[:120], sentence=stop.message,
                              sql=None, params={}, columns=[], rows=[], status="refused")
    wh = wh or ask_warehouse()
    p = parse(question)
    t = match(p)
    if t is None:
        return None
    try:
        res = wh.query(t.sql, t.params, max_rows=200, timeout_s=10)
        _coverage(t, p, wh)
        if t.template in LEADERS:
            if res.rows:
                t.balls_params["leader"] = res.rows[0][res.columns.index("player_id")]
            else:
                t.balls_sql = None
        if t.balls_sql and t.status == "ok":
            c = wh.query(f"SELECT COUNT(DISTINCT x.delivery_id) AS balls, COUNT(DISTINCT cb.match_id) AS matches "
                         f"FROM ({t.balls_sql}) x JOIN core_ball cb ON cb.delivery_id = x.delivery_id",
                         t.balls_params).dicts()[0]
            t.sample_balls, t.sample_matches = c["balls"], c["matches"]
    except (QueryError, QueryTimeout):
        return None  # the agent can try
    t.columns, t.rows = res.columns, res.rows
    t.title = f"{t.title} {scope_words(p, with_kind=False)}".strip()
    if t.status == "refused":
        t.sentence = t.coverage_note or "The data does not cover this."
        return t
    big_col = t.big_value
    t.sentence = _sentence(t, p, res.columns, res.rows)  # it reads big_value as the column name (boundary %, dot %)
    t.big_value = None
    if not t.sentence:
        t.status = "no_rows"
        t.sentence = "No balls or matches fit this question."
        return t
    row = dict(zip(res.columns, res.rows[0])) if res.rows else {}
    if big_col == "average" and row.get("outs"):
        t.big_value = str(round(row["runs"] / row["outs"], 2))
    elif big_col in row and row[big_col] is not None:
        t.big_value = str(row[big_col])
    if t.coverage_note:
        t.sentence += " " + t.coverage_note
    return t
