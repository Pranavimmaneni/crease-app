"""Find players, venues and teams named in a question, and read filters (competition, seasons, phase,
bowling group) from its words. Everything is matched by ID; the question text never goes into SQL text.
"""
import re
from dataclasses import dataclass, field

from psycopg import Connection

# Words that are never part of a name. Keeps "who gets", "death" and so on out of the name search.
STOPWORDS = set("""
a an the and or of in on at to for vs v versus against with by from his her their him who whom whose what which
how many much most more less best worst top fastest slowest highest lowest record records score scores scoring
scored runs run rate strike sr economy econ average avg wickets wicket balls ball out gets get got dismissed
dismisses dismissal dismissals bowl bowled bowling bowls bat bats batting batter bowler batsman does did do is are
was were has have had when where there this that these those season seasons since between career overall
death powerplay power play middle overs over first innings chase chasing chased win wins won toss total totals
venue ground stadium sixes six fours four boundaries boundary pace spin spinners spinner seam seamers leg off
left right arm orthodox wrist legspin offspin leg-spin off-spin left-arm right-arm head to compared compare
ipl bbl cpl smat blast t20i t20is t20 internationals international big bash premier league trophy vitality
last end start every each all time ever player players team teams match matches game games
""".split())

COMPETITIONS = [
    (r"\b(ipl|indian premier league)\b", "IPL"),
    (r"\b(bbl|big bash)\b", "BBL"),
    (r"\b(cpl|caribbean premier league)\b", "CPL"),
    (r"\b(smat|mushtaq)\b", "SMAT"),
    (r"\b(t20 blast|vitality blast|the blast|blast)\b", "VB"),
    (r"\b(t20is?|internationals?)\b", "T20I"),
]

PHASES = [
    (r"\b(power ?play|first six overs|overs 1\s*(-|to)\s*6)\b", 1),
    (r"\b(middle overs|overs 7\s*(-|to)\s*15)\b", 2),
    (r"\b(death|last (four|five|5|4) overs|overs 16\s*(-|to)\s*20|at the end)\b", 3),
]

GROUP_WORDS = [
    (r"\b(left[- ]arm (wrist[- ]spin|chinaman)|chinaman)\b", ["Left-arm wrist-spin"]),
    (r"\b(left[- ]arm orthodox|slow left[- ]arm|sla)\b", ["Left-arm orthodox"]),
    (r"\b(leg[- ]?spin(ners?)?|leg[- ]?break|leggies?|wrist[- ]spin(ners?)?)\b", ["Leg-spin"]),
    (r"\b(off[- ]?spin(ners?)?|off[- ]?break|offies?)\b", ["Off-spin"]),
    (r"\b(left[- ]arm (pace|seam(ers?)?|quicks?|fast))\b", ["Left-arm pace"]),
    (r"\b(right[- ]arm (pace|seam(ers?)?|quicks?|fast))\b", ["Right-arm pace"]),
    (r"\b(pace|pacers?|seam(ers?)?|quicks?|fast bowl(ing|ers?))\b", ["Right-arm pace", "Left-arm pace"]),
    (r"\b(spin(ners?)?)\b", ["Off-spin", "Leg-spin", "Left-arm orthodox", "Left-arm wrist-spin"]),
]


@dataclass
class Match:
    kind: str  # 'player', 'venue' or 'team'
    id: int
    name: str
    words: str  # the words in the question that matched
    start: int  # position in the question, to keep the order "X vs Y"


@dataclass
class Parsed:
    question: str
    players: list[Match] = field(default_factory=list)
    venues: list[Match] = field(default_factory=list)
    teams: list[Match] = field(default_factory=list)
    comp: str | None = None
    season_from: int | None = None
    season_to: int | None = None
    phase: int | None = None
    groups: list[str] = field(default_factory=list)
    group_words: str | None = None
    min_balls: int | None = None


def normalize(question: str) -> str:
    """Lower case, single spaces, no punctuation at the ends. Used for the saved-answer hash."""
    text = re.sub(r"[“”\"'’`?!.]+", " ", question.lower())
    return re.sub(r"\s+", " ", text).strip()


def _seasons(text: str) -> tuple[int | None, int | None]:
    m = re.search(r"\b(20\d\d)\s*(?:-|–|to|and)\s*(20)?(\d\d)\b", text)
    if m:
        first = int(m.group(1))
        last = int(f"{m.group(2) or str(first)[:2]}{m.group(3)}")
        if last >= first:
            return first, last
    m = re.search(r"\b(since|from|after)\s+(20\d\d)\b", text)
    if m:
        return int(m.group(2)), None
    m = re.search(r"\b(20\d\d)\b", text)
    if m:
        return int(m.group(1)), int(m.group(1))
    return None, None


def read_filters(question: str) -> Parsed:
    text = normalize(question)
    p = Parsed(question=question)
    p.comp = next((c for rx, c in COMPETITIONS if re.search(rx, text)), None)
    p.season_from, p.season_to = _seasons(text)
    p.phase = next((ph for rx, ph in PHASES if re.search(rx, text)), None)
    for rx, groups in GROUP_WORDS:
        m = re.search(rx, text)
        if m:
            p.groups, p.group_words = groups, m.group(0)
            break
    m = re.search(r"\b(min(imum)?|at least)\s+(\d{2,4})\s+balls\b", text)
    if m:
        p.min_balls = int(m.group(3))
    return p


def _grams(question: str) -> list[tuple[str, int]]:
    """Runs of 1 to 3 words that are not stopwords, with their position."""
    words = [(m.group(0), m.start()) for m in re.finditer(r"[A-Za-z][A-Za-z.\-']*", question)]
    out = []
    for size in (3, 2, 1):
        for i in range(len(words) - size + 1):
            chunk = words[i:i + size]
            tokens = [w.strip(".'").lower() for w, _ in chunk]
            if any(t in STOPWORDS for t in tokens) or any(len(t) < 2 for t in tokens):
                continue
            text = " ".join(w.strip(".'") for w, _ in chunk)
            if len(text) >= 3:
                out.append((text, chunk[0][1]))
    return out


NAME_SQL = """
WITH grams AS (SELECT * FROM unnest(%(grams)s::text[], %(starts)s::int[]) AS g(words, start))
SELECT 'player' AS kind, p.player_id AS id, p.full_name AS name, g.words, g.start,
       GREATEST(word_similarity(g.words, p.full_name), word_similarity(g.words, p.scorecard_name)) AS score,
       (SELECT COUNT(*) FROM match_players mp WHERE mp.player_id = p.player_id) AS matches
FROM grams g JOIN players p ON g.words <%% p.full_name OR g.words <%% p.scorecard_name
UNION ALL
SELECT 'player', a.player_id, p.full_name, g.words, g.start, 1.0,
       (SELECT COUNT(*) FROM match_players mp WHERE mp.player_id = a.player_id)
FROM grams g JOIN player_aliases a ON lower(a.alias) = lower(g.words) JOIN players p ON p.player_id = a.player_id
UNION ALL
SELECT 'venue', v.venue_id, v.name, g.words, g.start, MAX(word_similarity(g.words, a.alias)),
       (SELECT COUNT(*) FROM matches m WHERE m.venue_id = v.venue_id)
FROM grams g JOIN venue_aliases a ON g.words <%% a.alias JOIN venues v ON v.venue_id = a.venue_id
GROUP BY v.venue_id, v.name, g.words, g.start
UNION ALL
SELECT 'team', t.team_id, t.name, g.words, g.start, word_similarity(g.words, t.name),
       (SELECT COUNT(*) FROM matches m WHERE t.team_id IN (m.team1_id, m.team2_id))
FROM grams g JOIN teams t ON g.words <%% t.name
"""


def match_names(conn: Connection, question: str) -> Parsed:
    parsed = read_filters(question)
    grams = _grams(question)
    if not grams:
        return parsed
    rows = conn.execute(NAME_SQL, {"grams": [g for g, _ in grams], "starts": [s for _, s in grams]}).fetchall()
    # Longer, closer, better-known matches win. A word can belong to one name only.
    rows.sort(key=lambda r: (-(r["score"] >= 0.9), -len(r["words"].split()), -r["score"], -r["matches"]))
    taken: list[tuple[int, int]] = []
    seen: set[tuple[str, int]] = set()
    for r in rows:
        span = (r["start"], r["start"] + len(r["words"]))
        if any(span[0] < end and start < span[1] for start, end in taken) or (r["kind"], r["id"]) in seen:
            continue
        if r["score"] < 0.75:
            continue
        taken.append(span)
        seen.add((r["kind"], r["id"]))
        m = Match(r["kind"], r["id"], r["name"], r["words"], r["start"])
        {"player": parsed.players, "venue": parsed.venues, "team": parsed.teams}[r["kind"]].append(m)
    for found in (parsed.players, parsed.venues, parsed.teams):
        found.sort(key=lambda m: m.start)
    return parsed
