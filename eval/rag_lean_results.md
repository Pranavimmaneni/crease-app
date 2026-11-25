# Lean index retrieval eval: 83 questions, k = 5

Index: 62,663 chunks (16,771 with vectors), built 2026-11-25 03:26:30 from the 23 Nov corpus. Weights (a priori): {'bm25': 0.65, 'dense': 0.35, 'meta': 1.0}.

| mode | recall@5 | MRR | full index recall@5 | full index MRR | p50 ms | p90 ms |
|---|---|---|---|---|---|---|
| hybrid | 0.940 | 0.853 | 0.952 | 0.823 | 49 | 80 |
| hybrid_sparse | 0.916 | 0.801 | 0.916 | 0.769 | 27 | 53 |
| bm25 | 0.747 | 0.602 | 0.675 | 0.549 | 25 | 49 |
| dense | 0.578 | 0.527 | 0.578 | 0.527 | 20 | 26 |

## Hybrid recall@5 by doc_type

| doc_type | n | recall@5 | MRR |
|---|---|---|---|
| auction_rule | 2 | 1.000 | 1.000 |
| commentary | 22 | 0.955 | 0.917 |
| glossary | 18 | 1.000 | 0.972 |
| law | 16 | 0.938 | 0.780 |
| playing_condition | 7 | 0.571 | 0.310 |
| rule_change | 2 | 1.000 | 0.500 |
| story | 10 | 1.000 | 1.000 |
| wikipedia | 6 | 1.000 | 0.917 |

## Hybrid misses (recall@5 = 0)

- E010 [law] Law 21 result of a match, tie -> top 3 [('playing_condition', '21'), ('playing_condition', '21.5'), ('playing_condition', '21.2')]
- E017 [playing_condition] How many fielders may be outside the 30-yard circle in the powerplay? -> top 3 [('glossary', 'ICC 28.4 and 28.7.1 to 28.7.5'), ('glossary', 'ICC 28.7.2 and 28.7.4; IPL 28.7.2 and 28.7.4 (reduced-overs table in 28.7.6)'), ('rule_change', 'RC075')]
- E019 [playing_condition] What happens on a free hit after a no ball: how can the batter be dismissed? -> top 3 [('glossary', 'ICC 21.18 and 21.17; IPL 21.19 and 21.18'), ('glossary', 'ICC 21.1 to 21.6 (what makes a ball a no ball), 21.14, 21.15, 21.16'), ('rule_change', 'RC004')]
- E023 [playing_condition] When does a DRS review get lost for the batting side in the playing conditions? -> top 3 [('playing_condition', 'p3'), ('rule_change', 'RC091'), ('playing_condition', '3.4.3')]
- E059 [commentary] What happened in over 19 of innings 1 of Sunrisers Hyderabad v Royal Challengers Bengaluru on 2025-05-23? -> top 3 [('commentary', 'bowled'), ('commentary', 'hit wicket'), ('commentary', 'caught')]

## API memory with the lean index (25 Nov, Windows working set = RSS; api/scripts/measure_memory.py)

| stage | DuckDB fallback path | Neon path (no DuckDB) |
|---|---|---|
| FastAPI app imported | 82 MB | 82 MB |
| + DuckDB warehouse and stats tools | 124 MB | - |
| + lean index loaded | 150 MB | 109 MB |
| + first search (ONNX model loaded) | 321 MB | 281 MB |
| steady state (50 searches, 20 SQL) | 332 MB | 283 MB |
| peak | 346 MB | 307 MB |

Limits: under 400 MB (PRD v2) and under 80% of 512 MB (410 MB). The ONNX query model is the largest part (+170 MB).
Not measured yet: the same on Render (Linux). Set OPENBLAS_NUM_THREADS=2 on the host (numpy commits about 240 MB of
private memory for thread buffers on import; it is not resident).
