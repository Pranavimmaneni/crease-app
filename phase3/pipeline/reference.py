"""Reference and feature tables requested by the architecture (section 11):

- core_match_officials, core_reviews     Cricsheet extras (officials, DRS reviews) on master ids
- ref_aliases, ref_glossary              name lookup and glossary/ontology for Ask
- feat_ball_tags                         rule-based ball tags from phase3/rag/index/commentary_ball_tags.parquet,
                                         long format matching sql/schema.sql; NO text columns are loaded
- mart_ball_tags_wide, mart_ball_tag_rates   tag marts (denominator = balls with text)

Runs after core (needs the sample filter and deliveries).
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import config as C
from .util import Context, log, read_csv, read_parquet, safe_div, spec

X = C.P2 / "cricsheet_extras"
TAGS = C.ROOT / "phase3" / "rag" / "index" / "commentary_ball_tags.parquet"
ALIASES = C.P2 / "aliases" / "aliases.csv"
# Add-only alias rows, read in name order: W-58 venue rows (5 Dec), W-50 rows for players, teams and venues with no
# alias yet (6 Dec, offline run of 08_aliases.py). Old rows are never changed; a later file only adds.
ALIASES_ADD = sorted((C.P2 / "ref").glob("ref_*aliases_add_*.csv"))
GLOSSARY = C.SCOUTS / "knowledge" / "glossary_ontology.csv"
TAG_RULE_CONFIDENCE = 0.8   # rule tags: no gold set measured yet (feat_tag_quality is empty until then)

spec("core_match_officials", "core", "one row per match, role and official", ["match_id", "role", "person_key"],
     "phase2/out/cricsheet_extras/officials.parquet", "On-field, TV and reserve umpires and match referees per match.",
     {"match_id": "matches(match_id)"})
spec("core_reviews", "core", "one row per DRS review", ["review_id"], "phase2/out/cricsheet_extras/reviews.parquet",
     "DRS reviews linked to the ball (delivery_id), reviewing team, batter, umpire, decision and umpire's call.",
     {"match_id": "matches(match_id)", "delivery_id": "deliveries(delivery_id)", "by_team_id": "teams(team_id)",
      "batter_id": "players(player_id)"})
spec("ref_aliases", "ref", "one row per entity and normalised alias", ["entity_type", "entity_id", "alias_norm"],
     "phase2/out/aliases/aliases.csv", "Names, nicknames and spellings for players, teams and venues (pg_trgm search).")
spec("ref_glossary", "ref", "one row per glossary term", ["term"], "scouts/knowledge/glossary_ontology.csv",
     "Cricket terms with synonyms, definitions, the SQL filter or formula, and rule clauses.")
spec("feat_ball_tags", "feat", "one row per ball, tag group and tag",
     ["delivery_id", "tag_group", "tag", "source", "text_source", "extractor_version"],
     "phase3/rag/index/commentary_ball_tags.parquet (rules-v1 tagger)",
     "Rule-based tags from commentary (delivery type, contact, dropped catch, fielder). No text is stored.",
     {"delivery_id": "deliveries(delivery_id)"})
spec("mart_ball_tags_wide", "mart", "one row per ball with commentary text", ["delivery_id"], "feat_ball_tags; core_ball",
     "Per-ball tag flags (yorker, slower ball, bouncer, full toss, false shot, edge, beaten, dropped catch).",
     {"delivery_id": "deliveries(delivery_id)"})
spec("mart_ball_tag_rates", "mart", "player x role x competition x season_key x phase x tag",
     ["player_id", "role", "competition_id", "season_key", "phase", "tag"], "mart_ball_tags_wide; core_ball",
     "Tag rates per player (as batter or bowler); the denominator is balls with commentary text.",
     {"player_id": "players(player_id)", "competition_id": "competitions(competition_id)"})


def build_officials_reviews(ctx: Context):
    m = ctx.get("matches")[["match_id", "source_match_id"]]
    o = read_parquet(X / "officials.parquet").merge(m, on="source_match_id")
    o = o.assign(role=o.role.str.replace(r"s$", "", regex=True))
    o["person_key"] = o.person_key.fillna("name:" + o.name.astype(str))
    out = o[["match_id", "role", "person_key", "name"]].drop_duplicates(["match_id", "role", "person_key"])
    out = out.assign(source="cricsheet_extras/officials.parquet", licence=C.LICENCE["cricsheet"])
    ctx.put("core_match_officials", out.sort_values(["match_id", "role"]))
    ctx.input_files["core_match_officials"] = [str(X / "officials.parquet")]

    r = read_parquet(X / "reviews.parquet").merge(m, on="source_match_id")
    inn = ctx.get("innings")[["innings_id", "match_id", "innings_no"]]
    d = ctx.get("deliveries")[["delivery_id", "innings_id", "over_no", "ball_seq"]].merge(inn, on="innings_id")
    r = r.merge(d, left_on=["match_id", "innings_no", "over", "ball_seq"],
                right_on=["match_id", "innings_no", "over_no", "ball_seq"], how="left")
    teams = dict(zip(ctx.get("teams").name, ctx.get("teams").team_id))
    pk = dict(zip(ctx.get("players").cricsheet_key, ctx.get("players").player_id))
    out = pd.DataFrame({"match_id": r.match_id.astype("int64"), "innings_no": r.innings_no.astype("int64"),
                        "over_no": r.over.astype("int64"), "ball_seq": r.ball_seq.astype("int64"),
                        "delivery_id": r.delivery_id.astype("Int64"),
                        "by_team_id": r.by_team.map(teams).astype("Int64"),
                        "batter_id": r.batter_key.map(pk).astype("Int64"), "umpire": r.umpire.astype("string"),
                        "umpire_key": r.umpire_key.astype("string"), "decision": r.decision.astype("string"),
                        "umpires_call": r.umpires_call.astype("boolean"), "review_type": r.review_type.astype("string"),
                        "is_super_over": r.is_super_over.astype("boolean")})
    out.insert(0, "review_id", np.arange(1, len(out) + 1, dtype="int64"))
    out["source"] = "cricsheet_extras/reviews.parquet"
    out["licence"] = C.LICENCE["cricsheet"]
    ctx.put("core_reviews", out)
    ctx.input_files["core_reviews"] = [str(X / "reviews.parquet")]


def build_ref(ctx: Context):
    a = pd.concat([read_csv(ALIASES)] + [read_csv(f) for f in ALIASES_ADD], ignore_index=True)
    a = a.drop_duplicates(["entity_type", "entity_id", "alias_norm"])
    for c in ["entity_type", "canonical_name", "alias", "alias_norm", "source"]:
        a[c] = a[c].astype("string")
    a["licence"] = "derived from master (ODC-By), player_meta (MIT/ESPN metadata), Wikidata (CC0)"
    ctx.put("ref_aliases", a)
    ctx.input_files["ref_aliases"] = [str(ALIASES)] + [str(f) for f in ALIASES_ADD]
    g = read_csv(GLOSSARY)
    for c in g.columns:
        if g[c].dtype == object:
            g[c] = g[c].astype("string")
    g["licence"] = "CC BY-SA 4.0 (Wikipedia-based definitions); MCC Laws clauses cited, not copied"
    ctx.put("ref_glossary", g.drop_duplicates("term"))
    ctx.input_files["ref_glossary"] = [str(GLOSSARY)]


CONTACT_TAGS = ["false_shot", "edge", "beaten", "dropped_catch"]


def build_ball_tags(ctx: Context):
    cols = ["delivery_id", "source", "delivery_type", "fielders", "dropped_catch", "false_shot", "edge", "beaten",
            "tag_version", "method"]
    if not TAGS.exists():
        log("feat_ball_tags: tag file not found, empty tables")
        t = pd.DataFrame(columns=cols)
    else:
        t = read_parquet(TAGS, columns=cols)       # the text columns (title, delivery_hit) are never read
    t = t.dropna(subset=["delivery_id"])
    t["delivery_id"] = t.delivery_id.astype("int64")
    t = t[t.delivery_id.isin(set(ctx.get("deliveries").delivery_id))]
    t["text_source"] = t.source.str.lower().map({"espn": "espn", "cricreadr": "cricreadr"}).fillna("other")
    t = t.sort_values("text_source").drop_duplicates("delivery_id")   # 'cricreadr' < 'espn': keep one per ball
    t["extractor_version"] = t.tag_version.str.extract(r"(\d+)")[0].fillna("1").astype("int64")
    long = []
    dt = t[t.delivery_type.notna() & (t.delivery_type != "")]
    long.append(pd.DataFrame({"delivery_id": dt.delivery_id, "tag_group": "delivery_type", "tag": dt.delivery_type,
                              "text_source": dt.text_source, "extractor_version": dt.extractor_version}))
    for c in CONTACT_TAGS:
        x = t[t[c].fillna(False).astype(bool)]
        long.append(pd.DataFrame({"delivery_id": x.delivery_id, "tag_group": "catch" if c == "dropped_catch" else "contact",
                                  "tag": c, "text_source": x.text_source, "extractor_version": x.extractor_version}))
    f = t[t.fielders.notna() & (t.fielders != "")][["delivery_id", "fielders", "text_source", "extractor_version"]]
    f = f.assign(tag=f.fielders.str.split("|")).explode("tag")
    f = f[f.tag.notna() & (f.tag != "")]
    long.append(pd.DataFrame({"delivery_id": f.delivery_id, "tag_group": "field_position", "tag": f.tag,
                              "text_source": f.text_source, "extractor_version": f.extractor_version}))
    ft = pd.concat(long, ignore_index=True)
    ft["value_num"] = np.nan
    ft["source"] = "rule"
    ft["confidence"] = TAG_RULE_CONFIDENCE
    ft["evidence_start"] = pd.array([pd.NA] * len(ft), dtype="Int64")
    ft["evidence_end"] = pd.array([pd.NA] * len(ft), dtype="Int64")
    ft = ft[["delivery_id", "tag_group", "tag", "value_num", "source", "text_source", "extractor_version", "confidence",
             "evidence_start", "evidence_end"]]
    ft = ft.drop_duplicates(["delivery_id", "tag_group", "tag", "source", "text_source", "extractor_version"])
    for c in ["tag_group", "tag", "source", "text_source"]:
        ft[c] = ft[c].astype("string")
    ctx.put("feat_ball_tags", ft.sort_values(["delivery_id", "tag_group", "tag"]))
    ctx.input_files["feat_ball_tags"] = [str(TAGS)]

    # wide mart: one row per ball with text
    w = pd.DataFrame({"delivery_id": t.delivery_id.to_numpy(), "has_text": True,
                      "text_source": t.text_source.astype("string").to_numpy(),
                      "delivery_type": t.delivery_type.replace("", pd.NA).astype("string").to_numpy()})
    for tag in ["yorker", "slower_ball", "bouncer", "full_toss", "short", "full", "good_length", "back_of_a_length"]:
        w[f"is_{tag}"] = (w.delivery_type == tag).fillna(False).astype(bool)
    for c in CONTACT_TAGS:
        w[f"is_{c}"] = t[c].fillna(False).astype(bool).to_numpy()
    w["extractor_version"] = t.extractor_version.to_numpy()
    ctx.put("mart_ball_tags_wide", w.sort_values("delivery_id"))

    # rates per player and role; denominator = balls with text
    b = ctx.get("core_ball")
    b = b[~b.is_super_over][["delivery_id", "batter_id", "bowler_id", "competition_id", "season_key", "phase",
                             "bowler_wickets"]]
    x = b.merge(w, on="delivery_id")
    tags = [c for c in w.columns if c.startswith("is_")]
    out = []
    for role, col in (("batter", "batter_id"), ("bowler", "bowler_id")):
        for ph in (0, 1, 2, 3):
            y = x if ph == 0 else x[x.phase == ph]
            agg = y.groupby([col, "competition_id", "season_key"])[tags].sum()
            n = y.groupby([col, "competition_id", "season_key"]).size().rename("balls_with_text")
            agg = agg.join(n).reset_index().melt(id_vars=[col, "competition_id", "season_key", "balls_with_text"],
                                                  var_name="tag", value_name="n")
            agg = agg[agg.n > 0]
            agg["phase"] = ph
            agg["role"] = role
            out.append(agg.rename(columns={col: "player_id"}))
    r = pd.concat(out, ignore_index=True)
    r["tag"] = r.tag.str.replace("^is_", "", regex=True).astype("string")
    r["rate_pct"] = safe_div(r.n, r.balls_with_text, 100).round(2)
    r["n"] = r.n.astype("int64")
    ctx.put("mart_ball_tag_rates", r[["player_id", "role", "competition_id", "season_key", "phase", "tag", "n",
                                      "balls_with_text", "rate_pct"]])


def run(ctx: Context):
    for fn, names in [(build_officials_reviews, ["core_match_officials", "core_reviews"]),
                      (build_ref, ["ref_aliases", "ref_glossary"]),
                      (build_ball_tags, ["feat_ball_tags", "mart_ball_tags_wide", "mart_ball_tag_rates"])]:
        t0 = time.time()
        fn(ctx)
        for n in names:
            ctx.timings[n] = (time.time() - t0) / len(names)
        log(f"reference {', '.join(f'{n}={len(ctx.get(n)):,}' for n in names)} ({time.time() - t0:.1f}s)")
