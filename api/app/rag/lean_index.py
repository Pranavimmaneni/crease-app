"""Lean text index for the API host (PRD v2 section 5, "Text index").

Same retrieval idea as crease-data/phase3/rag/retrieval.py (hybrid: lexical + dense + metadata bonus),
with a small memory footprint so the API fits in 512 MB:
- Lexical: BM25 from SQLite FTS5, on disk (no TF-IDF matrices, no char n-grams, no rank_bm25 in memory).
- Dense: bge-small-en-v1.5 vectors as float16 in a memory-mapped .npy (only chunks that have one); the query is embedded with the
  same local ONNX model through fastembed (offline, no download).
- Metadata: compact numpy arrays (codes, not strings) for the same bonus rules as retrieval.py.
- Text: read from SQLite only for the top k hits.

Weights: the full index used tfidf_word 0.25, tfidf_char 0.10, bm25 0.30, dense 0.35, meta 1.0.
The lean index folds the three lexical weights into BM25: bm25 0.65, dense 0.35, meta 1.0 (set a priori,
not tuned on the eval set).

Files (RAG_INDEX_DIR, outside git): chunks.sqlite, meta.npz, emb.f16.npy, emb_rows.npy, parser.json,
manifest.json, model/ (the ONNX model). Built by api/scripts/build_lean_index.py.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.config import settings

WEIGHTS = {"hybrid": {"bm25": 0.65, "dense": 0.35, "meta": 1.0},
           "hybrid_sparse": {"bm25": 1.0, "meta": 1.0},
           "bm25": {"bm25": 1.0}, "dense": {"dense": 1.0}}
BM25_CANDIDATES = 1000
DENSE_BLOCK = 8192
MODEL_NAME = "BAAI/bge-small-en-v1.5"

STOP = set("a an the of in on at for to is are was were be by with and or what who which how does do did me tell about".split())
# Stop words for the FTS query (the full index used scikit-learn's English list; this is a short list
# of the words that carry no meaning in cricket questions).
FTS_STOP = STOP | set("""i you he she it we they this that these those his her its their our my your from as
    but if then than so not no nor can could would should will shall may might must has have had having
    been being am into onto over under again further once there here when where why all any both each few
    more most other some such only own same too very s t just don now say says said give show list""".split())

COMP_WORDS = {"ipl": "IPL", "bbl": "BBL", "cpl": "CPL", "mlc": "MLC", "sa20": "SA20", "smat": "SMAT", "t20i": "T20I",
              "t20 blast": "VB", "vitality blast": "VB", "big bash": "BBL", "indian premier league": "IPL",
              "mushtaq ali": "SMAT", "caribbean premier league": "CPL", "major league cricket": "MLC"}
MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october "
                                          "november december".split())}
FREE_LICENCES = ("crease-own", "cc-by-sa-4.0")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def index_dir() -> Path:
    d = settings().get("RAG_INDEX_DIR")
    if d:
        return Path(d)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "crease" / "rag_lean"


# ---------------------------------------------------------------- query parsing (ported from retrieval.py)

@dataclass
class ParsedQuery:
    text: str
    players: list = field(default_factory=list)
    teams: list = field(default_factory=list)
    venues: list = field(default_factory=list)
    competition: str | None = None
    season_key: str | None = None
    date: str | None = None
    innings: int | None = None
    over_no: int | None = None
    rule_no: str | None = None
    doc_type_hint: list = field(default_factory=list)
    glossary_terms: list = field(default_factory=list)
    is_wicket: bool = False

    def filters(self) -> dict:
        return {k: v for k, v in dict(competition=self.competition, season_key=self.season_key, date=self.date,
                                      innings=self.innings, over_no=self.over_no).items() if v is not None}


class AliasTable:
    MAX_N = 5

    def __init__(self, table: dict, pop: dict):
        self.table = {k: [tuple(x) for x in v] for k, v in table.items()}
        self.pop = {int(k): v for k, v in pop.items()}

    def find(self, text: str, min_player_tokens: int = 2) -> list[dict]:
        toks = norm(text).split()
        out, i = [], 0
        while i < len(toks):
            hit = None
            for n in range(min(self.MAX_N, len(toks) - i), 0, -1):
                key = " ".join(toks[i:i + n])
                ents = self.table.get(key)
                if not ents or (n == 1 and len(key) < 3):
                    continue
                ok = [(t, e, a) for (t, e, a) in ents if not (t == "player" and n < min_player_tokens)]
                if ok:
                    hit = (n, key, ok)
                    break
            if not hit:
                i += 1
                continue
            n, key, ok = hit
            players = [x for x in ok if x[0] == "player"]
            chosen = players or ok
            is_p = chosen[0][0] == "player"
            cands = sorted({e for _, e, _ in chosen}, key=lambda e: -self.pop.get(e, 0) if is_p else e)
            ambiguous = len(cands) > 1 or any(a for _, _, a in chosen)
            out.append(dict(type=chosen[0][0], id=int(cands[0]), alias=key, ambiguous=bool(ambiguous)))
            i += n
        return out


class QueryParser:
    def __init__(self, aliases: AliasTable, terms: dict):
        self.ai = aliases
        self.terms = terms
        self.max_term_n = max(len(k.split()) for k in terms) if terms else 1

    def parse(self, q: str) -> ParsedQuery:
        p = ParsedQuery(text=q)
        ql = q.lower()
        for h in self.ai.find(q, min_player_tokens=2):
            d = dict(id=h["id"], alias=h["alias"], ambiguous=h["ambiguous"])
            {"player": p.players, "team": p.teams, "venue": p.venues}[h["type"]].append(d)
        if not p.players:
            for h in self.ai.find(q, min_player_tokens=1):
                if h["type"] == "player" and h["alias"] not in STOP and re.search(
                        r"(?<!^)(?<![.?!] )\b" + re.escape(h["alias"].split()[0].capitalize()) + r"\b", q):
                    p.players.append(dict(id=h["id"], alias=h["alias"], ambiguous=True))
        for k in sorted(COMP_WORDS, key=len, reverse=True):
            if re.search(r"\b" + re.escape(k) + r"\b", ql):
                p.competition = COMP_WORDS[k]
                break
        m = re.search(r"\b(20\d\d)\s*[-/]\s*(\d{2,4})\b(?![-/]\d)", q)
        if m and not re.search(r"\b20\d\d-\d\d-\d\d\b", q):
            p.season_key = f"{m.group(1)}-{m.group(2)[-2:]}"
        else:
            m = re.search(r"\b(20\d\d)\b", q)
            if m and not re.search(r"\d{4}-\d\d-\d\d", q):
                p.season_key = m.group(1)
        m = re.search(r"\b(20\d\d-\d\d-\d\d)\b", q)
        if m:
            p.date = m.group(1)
        else:
            m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")\s+(20\d\d)\b", ql)
            if m:
                p.date = f"{m.group(3)}-{MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}"
        m = re.search(r"\b(first|second|1st|2nd)\s+innings\b|\binnings\s+([12])\b", ql)
        if m:
            g = m.group(1) or m.group(2)
            p.innings = 1 if g in ("first", "1st", "1") else 2
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\s+over\b|\bover\s+(\d{1,2})\b", ql)
        if m:
            p.over_no = int(m.group(1) or m.group(2)) - 1
        m = (re.search(r"\b(?:law|rule|clause|section)s?\s+(\d{1,2}(?:\.\d{1,3}){0,4})\b", ql)
             or re.search(r"\b(\d{1,2}(?:\.\d{1,3}){1,4})\b", q))
        if m and not re.match(r"^20\d\d$", m.group(1)):
            p.rule_no = m.group(1)
        toks = norm(q).split()
        i = 0
        while i < len(toks):
            for n in range(min(self.max_term_n, len(toks) - i), 0, -1):
                t = self.terms.get(" ".join(toks[i:i + n]))
                if t:
                    if t not in p.glossary_terms:
                        p.glossary_terms.append(t)
                    i += n - 1
                    break
            i += 1
        h = []
        if re.search(r"\blaws?\b|\bmcc\b|\bunfair play\b", ql) or (p.rule_no and "law" in ql):
            h.append("law")
        if re.search(r"\brules?\b|playing condition|\bclause\b|regulation|\bpermitted\b|\ballowed\b|\billegal\b|\bpenalt", ql):
            h += ["playing_condition", "law", "rule_change"]
        if re.search(r"\bwhat is (a|an|the)\b|\bwhat does .* mean\b|\bdefin|\bstand for\b|\bmeaning\b", ql):
            h += ["glossary", "wikipedia"]
        if re.search(r"dismiss|\bout\b|wicket|\btook\b.*\bwicket|caught|bowled|lbw|stumped|run out", ql):
            p.is_wicket = True
            h.append("commentary")
        if re.search(r"commentary|\bball\b|\bover\b|\bsix\b|\bfour\b", ql):
            h.append("commentary")
        if re.search(r"report|preview|summary|recap|story|article|written", ql):
            h.append("story")
        if re.search(r"auction|retention|purse", ql):
            h.append("auction_rule")
        p.doc_type_hint = list(dict.fromkeys(h))
        return p


# ---------------------------------------------------------------- hits

@dataclass
class Hit:
    chunk_id: str
    score: float
    rank: int
    meta: dict
    text: str
    quote: str
    citation: dict
    components: dict = field(default_factory=dict)


def body_of(text: str, doc_type: str) -> str:
    if doc_type == "commentary":
        if "\n" in text:
            return text.split("\n", 1)[1]
        text = re.sub(r"^.*? \| wicket [^:]*: ", "", text)
        return re.sub(r" \| players:.*$", "", text)
    return text


def short_quote(text: str, query: str, max_words: int = 14) -> str:
    w = text.split()
    if len(w) <= max_words:
        return text
    qs = {t for t in norm(query).split() if t not in STOP}
    best, bi = -1, 0
    for i in range(0, len(w) - max_words + 1, 2):
        s = sum(1 for x in w[i:i + max_words] if norm(x) in qs)
        if s > best:
            best, bi = s, i
    return " ".join(w[bi:bi + max_words])


def citation(row: dict) -> dict:
    lic = row["licence"]
    lab = {"espn-private": "ESPNcricinfo", "mcc-copyright": "MCC Laws of Cricket", "icc-copyright": "Playing conditions",
           "news-copyright": "News", "cc-by-sa-4.0": "Wikipedia (CC BY-SA 4.0)", "crease-own": "Crease"}.get(lic, lic)
    return {"label": f"{lab}: {row['title']}"[:160], "url": row["url"] or None, "licence": lic,
            "quotable": bool(row["quotable"]), "quote_limit_words": None if lic in FREE_LICENCES else 14}


def fts_query(text: str) -> str | None:
    toks = [t for t in re.findall(r"[a-z0-9]+", norm(text)) if t not in FTS_STOP and (len(t) > 1 or t.isdigit())]
    if not toks:
        return None
    terms = list(dict.fromkeys(toks))
    bigrams = [f"{a} {b}" for a, b in zip(toks, toks[1:])]
    parts = [f'"{t}"' for t in terms] + [f'"{b}"' for b in dict.fromkeys(bigrams)]
    return " OR ".join(parts)


# ---------------------------------------------------------------- the index

class LeanIndex:
    def __init__(self, path: Path | None = None, *, dense: bool = True):
        self.path = Path(path or index_dir())
        if not (self.path / "manifest.json").exists():
            raise FileNotFoundError(f"lean index not found in {self.path} (run api/scripts/build_lean_index.py)")
        self.manifest = json.loads((self.path / "manifest.json").read_text(encoding="utf-8"))
        m = np.load(self.path / "meta.npz", allow_pickle=False)
        self.n = int(m["n"])
        self.codes = {k[:-5]: m[k] for k in m.files if k.endswith("_code")}
        self.vocab = {k[:-6]: list(m[k]) for k in m.files if k.endswith("_vocab")}
        self.innings, self.over_no, self.venue_id = m["innings"], m["over_no"], m["venue_id"]
        self.match_id, self.cricinfo_match_id, self.is_current = m["match_id"], m["cricinfo_match_id"], m["is_current"]
        self.pairs = {"player_ids": (m["player_key"], m["player_row"]), "team_ids": (m["team_key"], m["team_row"])}
        # Vectors only for the chunks that have one; emb_rows maps each vector to its chunk row.
        self.E = np.load(self.path / "emb.f16.npy", mmap_mode="r") if dense else None
        self.E_rows = np.load(self.path / "emb_rows.npy") if dense else None
        parser = json.loads((self.path / "parser.json").read_text(encoding="utf-8"))
        self.parser = QueryParser(AliasTable(parser["aliases"], parser["pop"]), parser["terms"])
        self._local = threading.local()
        self._embedder = None
        self._embed_lock = threading.Lock()

    # ---- storage
    def _db(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(f"file:{(self.path / 'chunks.sqlite').as_posix()}?mode=ro", uri=True,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
        return con

    def _eq(self, col: str, value) -> np.ndarray:
        vocab = self.vocab[col]
        try:
            code = vocab.index(value)
        except ValueError:
            return np.zeros(self.n, bool)
        return self.codes[col] == code

    def _contains(self, col: str, entity_id: int) -> np.ndarray:
        keys, rows = self.pairs[col]
        lo, hi = np.searchsorted(keys, entity_id, "left"), np.searchsorted(keys, entity_id, "right")
        mask = np.zeros(self.n, bool)
        mask[rows[lo:hi]] = True
        return mask

    # ---- components
    def bm25(self, query: str) -> np.ndarray:
        s = np.zeros(self.n, np.float32)
        q = fts_query(query)
        if not q:
            return s
        rows = self._db().execute(
            "SELECT rowid, bm25(fts) FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
            (q, BM25_CANDIDATES)).fetchall()
        for rowid, score in rows:
            s[rowid] = -score  # FTS5 bm25 is lower-is-better
        return s

    def embed_query(self, query: str) -> np.ndarray:
        with self._embed_lock:
            if self._embedder is None:
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                from fastembed import TextEmbedding

                self._embedder = TextEmbedding(model_name=MODEL_NAME, cache_dir=str(self.path / "model"),
                                               local_files_only=True,
                                               threads=int(settings().get("RAG_ONNX_THREADS") or 2))
            return np.vstack(list(self._embedder.query_embed([query]))).astype(np.float32)[0]

    def dense(self, query: str) -> np.ndarray:
        q = self.embed_query(query)
        out = np.zeros(self.n, np.float32)
        m = len(self.E_rows)
        for start in range(0, m, DENSE_BLOCK):  # small float32 blocks: no full-size copy in memory
            block = np.asarray(self.E[start:start + DENSE_BLOCK], dtype=np.float32)
            out[self.E_rows[start:start + len(block)]] = block @ q
        return out

    def meta_bonus(self, p: ParsedQuery) -> np.ndarray:
        b = np.zeros(self.n, np.float32)
        commentary = self._eq("doc_type", "commentary")
        for pl in p.players:
            b += (0.12 if pl["ambiguous"] else 0.2) * self._contains("player_ids", pl["id"])
        for t in p.teams:
            b += 0.08 * self._contains("team_ids", t["id"])
        for v in p.venues:
            b += 0.1 * (self.venue_id == v["id"])
        if p.competition:
            b += 0.1 * self._eq("competition", p.competition)
        if p.season_key:
            b += 0.1 * self._eq("season_key", p.season_key)
            starts = np.array([str(x).startswith(p.season_key[:4]) for x in self.vocab["season_key"]])
            b += 0.04 * starts[self.codes["season_key"]]
        if p.date:
            b += 0.3 * self._eq("date", p.date)
        if p.innings:
            b += 0.1 * ((self.innings == p.innings) & commentary)
        if p.over_no is not None:
            b += 0.15 * ((self.over_no == p.over_no) & commentary)
        if p.rule_no:
            law_like = self._eq("doc_type", "law") | self._eq("doc_type", "playing_condition")
            rv = self.vocab["rule_no"]
            exact = np.array([x == p.rule_no for x in rv])
            child = np.array([bool(x) and x.startswith(p.rule_no + ".") for x in rv])
            parent = np.array([bool(x) and p.rule_no.startswith(x + ".") for x in rv])
            rc = self.codes["rule_no"]
            b += 0.6 * (exact[rc] & law_like) + 0.25 * (child[rc] & law_like) + 0.1 * (parent[rc] & law_like)
        if p.glossary_terms:
            tv = np.array([x in p.glossary_terms for x in self.vocab["term"]])
            b += 0.5 * tv[self.codes["term"]]
        if p.doc_type_hint:
            w = np.zeros(self.n, np.float32)
            for j, dt in enumerate(p.doc_type_hint):
                w = np.maximum(w, (0.25 if j == 0 else 0.1) * self._eq("doc_type", dt))
            b += w
        if p.is_wicket:
            b += 0.1 * self._eq("kind", "wicket")
        b += 0.03 * self.is_current
        return b

    # ---- search
    def search(self, query: str, k: int = 5, mode: str = "hybrid", filters: dict | None = None,
               doc_types: list | None = None, strict: bool = False, weights: dict | None = None) -> list[Hit]:
        p = self.parser.parse(query)
        w = weights or WEIGHTS[mode]
        total = np.zeros(self.n, np.float32)
        used = {}
        for name, wt in w.items():
            if name == "meta":
                s = self.meta_bonus(p)
            elif name == "bm25":
                s = self.bm25(query)
            elif name == "dense":
                if self.E is None:
                    continue
                s = self.dense(query)
            else:
                continue
            if name != "meta":
                mx = s.max()
                s = s / mx if mx > 0 else s
            used[name] = s
            total += wt * s
        mask = np.ones(self.n, bool)
        for col, v in (filters or {}).items():
            mask &= self._filter(col, v)
        if doc_types:
            dm = np.zeros(self.n, bool)
            for dt in doc_types:
                dm |= self._eq("doc_type", dt)
            mask &= dm
        if strict:
            for col, v in p.filters().items():
                mask &= self._filter(col, v) | self._isna(col)
        total = np.where(mask, total, -1)
        k = max(1, min(k, self.n))
        top = np.argpartition(-total, k - 1)[:k]
        top = top[np.argsort(-total[top])]
        top = [i for i in top if mask[i]]  # fewer than k when the filters leave fewer
        return [self._hit(int(i), float(total[i]), r, query, {c: float(v[i]) for c, v in used.items()})
                for r, i in enumerate(top, 1)]

    def _filter(self, col: str, v) -> np.ndarray:
        if col in self.codes:
            return self._eq(col, v)
        arr = {"match_id": self.match_id, "cricinfo_match_id": self.cricinfo_match_id, "innings": self.innings,
               "over_no": self.over_no, "venue_id": self.venue_id}.get(col)
        if arr is None:
            raise ValueError(f"cannot filter on {col}")
        return arr == v

    def _isna(self, col: str) -> np.ndarray:
        if col in self.codes:
            return self._eq(col, "")
        return {"innings": self.innings == -1, "over_no": self.over_no == -99}.get(col, np.zeros(self.n, bool))

    def _hit(self, i: int, score: float, rank: int, query: str, comp: dict) -> Hit:
        row = dict(self._db().execute("SELECT * FROM chunk WHERE row = ?", (i,)).fetchone())
        text = row.pop("text")
        full_ok = row["licence"] in FREE_LICENCES
        return Hit(row["chunk_id"], score, rank, row, text,
                   text if full_ok else short_quote(body_of(text, row["doc_type"]), query), citation(row), comp)


@lru_cache
def get_index() -> LeanIndex:
    return LeanIndex()
