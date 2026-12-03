# Lean index retrieval eval: 83 questions, k = 5

Index: 466,065 chunks (56,447 with vectors), built 2026-12-03 14:46:27. Weights (a priori): {'bm25': 0.65, 'dense': 0.35, 'meta': 1.0}.

| mode | recall@5 | MRR | full index recall@5 | full index MRR | p50 ms | p90 ms |
|---|---|---|---|---|---|---|
| hybrid | 0.940 | 0.848 | 0.952 | 0.823 | 251 | 611 |
| hybrid_sparse | 0.928 | 0.795 | 0.916 | 0.769 | 172 | 527 |
| bm25 | 0.747 | 0.573 | 0.675 | 0.549 | 148 | 483 |
| dense | 0.578 | 0.521 | 0.578 | 0.527 | 74 | 84 |

## Hybrid recall@5 by doc_type

| doc_type | n | recall@5 | MRR |
|---|---|---|---|
| auction_rule | 2 | 1.000 | 1.000 |
| commentary | 22 | 0.955 | 0.914 |
| glossary | 18 | 1.000 | 0.972 |
| law | 16 | 0.938 | 0.780 |
| playing_condition | 7 | 0.571 | 0.302 |
| rule_change | 2 | 1.000 | 0.500 |
| story | 10 | 1.000 | 1.000 |
| wikipedia | 6 | 1.000 | 0.867 |

## Hybrid misses (recall@5 = 0)

- E010 [law] Law 21 result of a match, tie -> top 3 [('playing_condition', '21'), ('playing_condition', '21.5'), ('playing_condition', '21.2')]
- E017 [playing_condition] How many fielders may be outside the 30-yard circle in the powerplay? -> top 3 [('glossary', 'ICC 28.4 and 28.7.1 to 28.7.5'), ('glossary', 'ICC 28.7.2 and 28.7.4; IPL 28.7.2 and 28.7.4 (reduced-overs table in 28.7.6)'), ('rule_change', 'RC075')]
- E019 [playing_condition] What happens on a free hit after a no ball: how can the batter be dismissed? -> top 3 [('glossary', 'ICC 21.18 and 21.17; IPL 21.19 and 21.18'), ('glossary', 'ICC 21.1 to 21.6 (what makes a ball a no ball), 21.14, 21.15, 21.16'), ('rule_change', 'RC004')]
- E023 [playing_condition] When does a DRS review get lost for the batting side in the playing conditions? -> top 3 [('playing_condition', 'p3'), ('rule_change', 'RC091'), ('playing_condition', '6.2')]
- E063 [commentary] What happened in over 1 of innings 2 of Rajasthan Royals v Pune Warriors on 2012-05-13? -> top 3 [('commentary', 'caught'), ('commentary', 'stumped'), ('commentary', 'caught')]
