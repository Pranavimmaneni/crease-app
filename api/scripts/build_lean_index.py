"""Build the lean text index from the data side's current RAG files (PRD v2 section 5).

Reads only (never writes) crease-data:
  phase3/rag/index/corpus_full.parquet, emb_full.npy, emb_full_has.npy   (built by phase3/rag on the data side)
  phase2/out/aliases/aliases.csv, phase2/out/scouts/knowledge/glossary_ontology.csv, master/parquet/deliveries.parquet
  phase3/models/fastembed/                                              (the local ONNX model)
Writes RAG_INDEX_DIR (default %LOCALAPPDATA%/crease/rag_lean), outside git. The folder holds private text
(ESPN): it goes to the host only through the private bucket, never through git.

Usage (repo root): api/.venv/Scripts/python.exe api/scripts/build_lean_index.py [--data DIR] [--out DIR]
"""
import argparse
import json
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.rag.lean_index import index_dir, norm  # noqa: E402

TEXT_COLS = ["chunk_id", "doc_type", "licence", "quotable", "url", "title", "match_id", "cricinfo_match_id",
             "competition", "season_key", "date", "innings", "over_no", "rule_doc", "rule_no", "rule_title",
             "version", "is_current", "kind", "term", "text"]
CODED = ["doc_type", "competition", "season_key", "date", "rule_no", "term", "kind"]
SKIP_TERMS = ("middle", "pp", "pace", "spin", "final", "chase", "defend", "tie", "four", "six", "over number",
              "wicket", "boundary")


def pairs(series: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    keys, rows = [], []
    for i, v in enumerate(series.fillna("")):
        for x in str(v).strip("|").split("|"):
            if x:
                keys.append(int(x))
                rows.append(i)
    keys, rows = np.array(keys, np.int64), np.array(rows, np.int32)
    order = np.argsort(keys, kind="stable")
    return keys[order], rows[order]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path,
                    default=Path(settings().get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data"))
    ap.add_argument("--out", type=Path, default=index_dir())
    a = ap.parse_args()
    repo = Path(__file__).resolve().parents[2]
    if repo in a.out.resolve().parents or a.out.resolve() == repo:
        print("Refused: the index holds private text and must be outside the repo.")
        return 2
    t0 = time.time()
    src = a.data / "phase3" / "rag" / "index"
    df = pd.read_parquet(src / "corpus_full.parquet").reset_index(drop=True)
    n = len(df)
    tmp = a.out.with_name(a.out.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    # 1. SQLite: chunk rows + FTS5 (contentless) over title + text, the same text the full index searched
    con = sqlite3.connect(tmp / "chunks.sqlite")
    con.execute("PRAGMA journal_mode = OFF")
    con.execute(f"CREATE TABLE chunk (row INTEGER PRIMARY KEY, {', '.join(c for c in TEXT_COLS)})")
    con.execute("CREATE VIRTUAL TABLE fts USING fts5(body, content='', tokenize='unicode61 remove_diacritics 2')")
    body = (df.title.fillna("") + " . " + df.text.fillna("")).tolist()
    ints = {"match_id", "cricinfo_match_id", "innings", "over_no", "is_current", "quotable"}

    def plain(col, v):
        if v is None or (not isinstance(v, (list, np.ndarray)) and pd.isna(v)):
            return 0 if col == "is_current" else None
        if col in ints:
            return int(v)
        return v.item() if hasattr(v, "item") else str(v) if not isinstance(v, str) else v

    cols = [df[c].tolist() for c in TEXT_COLS]
    with con:
        con.executemany(f"INSERT INTO chunk VALUES (?, {', '.join('?' for _ in TEXT_COLS)})",
                        ((i, *(plain(c, col[i]) for c, col in zip(TEXT_COLS, cols))) for i in range(n)))
        con.executemany("INSERT INTO fts(rowid, body) VALUES (?, ?)", enumerate(body))
    with con:
        con.execute("INSERT INTO fts(fts) VALUES ('optimize')")
    con.execute("VACUUM")
    con.close()
    print(f"  sqlite + fts5: {n:,} chunks, {time.time() - t0:.0f}s")

    # 2. Metadata arrays
    meta = {"n": np.array(n)}
    for col in CODED:
        vals = df[col].fillna("").astype(str)
        vocab = sorted(set(vals))
        index = {v: i for i, v in enumerate(vocab)}
        meta[f"{col}_vocab"] = np.array(vocab, dtype=str)
        meta[f"{col}_code"] = vals.map(index).to_numpy(np.int32)
    meta["innings"] = df.innings.fillna(-1).astype(np.int8).to_numpy()
    meta["over_no"] = df.over_no.fillna(-99).astype(np.int16).to_numpy()
    meta["venue_id"] = df.venue_id.fillna(-1).astype(np.int32).to_numpy()
    meta["match_id"] = df.match_id.fillna(-1).astype(np.int64).to_numpy()
    meta["cricinfo_match_id"] = df.cricinfo_match_id.fillna(-1).astype(np.int64).to_numpy()
    meta["is_current"] = df.is_current.fillna(False).astype(bool).to_numpy()
    meta["player_key"], meta["player_row"] = pairs(df.player_ids)
    meta["team_key"], meta["team_row"] = pairs(df.team_ids)
    np.savez_compressed(tmp / "meta.npz", **meta)
    print(f"  metadata arrays, {time.time() - t0:.0f}s")

    # 3. Dense vectors: the data side's float32 embeddings, stored as float16 (no re-embedding)
    E = np.load(src / "emb_full.npy", mmap_mode="r")
    has = np.load(src / "emb_full_has.npy")
    assert E.shape[0] == n and has.shape[0] == n, (E.shape, has.shape, n)
    rows = np.flatnonzero(has).astype(np.int32)  # only the chunks that have a vector (commentary has none)
    np.save(tmp / "emb.f16.npy", np.asarray(E[rows], dtype=np.float16))
    np.save(tmp / "emb_rows.npy", rows)
    print(f"  dense float16: {int(has.sum()):,} of {n:,} chunks have vectors, {time.time() - t0:.0f}s")

    # 4. Query parser data: aliases, player popularity, glossary terms
    al = pd.read_csv(a.data / "phase2" / "out" / "aliases" / "aliases.csv")
    table: dict[str, list] = {}
    for r in al.itertuples(index=False):
        parts = [r.alias]
        if r.entity_type == "venue" and isinstance(r.alias, str) and ";" in r.alias:
            parts = [p.strip() for p in r.alias.split(";")]
        for p in parts:
            k = norm(p)
            if k:
                entry = [r.entity_type, int(r.entity_id), bool(r.ambiguous)]
                if entry not in table.setdefault(k, []):
                    table[k].append(entry)
    d = pd.read_parquet(a.data / "master" / "parquet" / "deliveries.parquet", columns=["batter_id", "bowler_id"])
    pop = d.batter_id.value_counts().add(d.bowler_id.value_counts(), fill_value=0)
    gl = pd.read_csv(a.data / "phase2" / "out" / "scouts" / "knowledge" / "glossary_ontology.csv")
    terms = {}
    for r in gl.itertuples():
        for s in [r.term] + (str(r.synonyms).split(";") if isinstance(r.synonyms, str) else []):
            k = norm(s)
            if len(k) >= 3 and k not in SKIP_TERMS:
                terms[k] = r.term
    (tmp / "parser.json").write_text(json.dumps({"aliases": table, "pop": {str(int(k)): float(v) for k, v in pop.items()},
                                                 "terms": terms}), encoding="utf-8")

    # 5. The ONNX model (so the folder is all the host needs)
    shutil.copytree(a.data / "phase3" / "models" / "fastembed", tmp / "model")

    files = {p.name: p.stat().st_size for p in tmp.iterdir() if p.is_file()}
    model_bytes = sum(p.stat().st_size for p in (tmp / "model").rglob("*") if p.is_file())
    (tmp / "manifest.json").write_text(json.dumps({
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"), "chunks": n, "dense_chunks": int(has.sum()),
        "source_corpus_mtime": (src / "corpus_full.parquet").stat().st_mtime, "files_bytes": files,
        "model_bytes": model_bytes, "weights": {"bm25": 0.65, "dense": 0.35, "meta": 1.0}}, indent=1), encoding="utf-8")
    if a.out.exists():
        shutil.rmtree(a.out)
    tmp.rename(a.out)
    total = sum(files.values()) + model_bytes
    print(f"Lean index: {a.out} ({total / 1e6:.0f} MB on disk, {time.time() - t0:.0f}s)")
    for k, v in sorted(files.items()):
        print(f"  {k:18s} {v / 1e6:8.1f} MB")
    print(f"  model/             {model_bytes / 1e6:8.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
