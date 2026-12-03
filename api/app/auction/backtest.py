"""What the real IPL auctions did, measured with the same rules as the mock auction's proof tab
(web/src/auction/proof.ts), so the two can be put side by side.

- Lapsed veteran: aged 34 or more on the auction date, with no IPL match in the 2 seasons before the auction
  (for the 2027 auction: none in 2025 or 2026). The mock auction uses the same rule on the 2027 pool.
- Spend is split: "lapsed" (played IPL before, none in those 2 seasons) and "new" (no IPL match before). Real
  mini auctions spend a lot on new uncapped players, so the two must not be added together.
- Price against the band: the bands come from the price model trained on the 2018-2024 sales only, so the
  2025 and 2026 numbers are out of sample. 2024 is a training season, so it gives the veteran count only.
"""
from __future__ import annotations

import datetime as dt

import numpy as np

from app.auction import valuation as val
from app.data.warehouse import Warehouse, page_warehouse

SEASONS = (2024, 2025, 2026)
VETERAN_AGE = 34
IPL = 2  # competition_id of the IPL in core_player_match


def last_ipl_season(h: val.History, player_id: int | None, date_text: str) -> int | None:
    """The last calendar year with an IPL match before the date (an IPL season is inside one calendar year)."""
    m = h.matches.get(player_id) if player_id is not None else None
    d = val._ord(date_text)
    if m is None or not len(m) or d is None:
        return None
    ipl = m[(m[:, 1] == IPL) & (m[:, 0] < d)]
    return dt.date.fromordinal(int(ipl[:, 0].max())).year if len(ipl) else None


def _median(xs: list[float]) -> float | None:
    return round(float(np.median(xs)), 2) if xs else None


def real_reference(h: val.History, model: val.PriceModel, wh: Warehouse | None = None) -> dict:
    wh = wh or page_warehouse()
    rows = wh.query(
        """
        SELECT s.season, s.player_id, s.price_cr_best AS price, s.country, d.first_date
        FROM stg_ipl_auction_sales s
        JOIN (SELECT season, MIN(auction_date) AS first_date FROM stg_ipl_auction_sales GROUP BY season) d
          ON d.season = s.season
        WHERE s.player_id IS NOT NULL AND s.price_cr_best > 0 AND s.season IN (2024, 2025, 2026)
        """, max_rows=None).dicts()
    out: dict[str, dict] = {}
    age_i = val.FEATURES.index("age")
    for season in SEASONS:
        sales = [r for r in rows if int(r["season"]) == season]
        if not sales:
            continue
        vets, spend, lapsed_spend, new_spend, ratio, over, under = [], 0.0, 0.0, 0.0, [], 0, 0
        for r in sales:
            date = str(r["first_date"])
            x, _ = val.features(h, r["player_id"], season, date,
                                overseas=None if r["country"] is None else r["country"] != "India")
            last = last_ipl_season(h, r["player_id"], date)
            price = float(r["price"])
            spend += price
            if last is None:
                new_spend += price
            elif last < season - 2:
                lapsed_spend += price
            if (last is None or last < season - 2) and x[age_i] >= VETERAN_AGE:
                vets.append(r["player_id"])
            if season in val.TEST_SEASONS:
                p10, p50, p90 = model.band(x, season)
                ratio.append(price / p50)
                over += price > p90 + 1e-9
                under += price < p10 - 1e-9
        item = {"sold": len(sales), "lapsed_veterans": len(vets),
                "lapsed_spend_share": round(lapsed_spend / spend, 3) if spend else None,
                "new_spend_share": round(new_spend / spend, 3) if spend else None,
                "mega": season in val.MEGA}
        if ratio:
            top = sorted(zip([float(r["price"]) for r in sales], ratio), reverse=True)[:10]
            item.update({"above_p90_share": round(over / len(ratio), 3), "below_p10_share": round(under / len(ratio), 3),
                         "median_price_over_p50": _median(ratio),
                         "top10_median_price_over_p50": _median([r for _, r in top])})
        out[str(season)] = item
    return {"seasons": out,
            "rules": {"lapsed_veteran": f"aged {VETERAN_AGE}+ with no IPL match in the 2 seasons before the auction",
                      "lapsed": "played IPL before, but no IPL match in the 2 seasons before the auction",
                      "new": "no IPL match before the auction",
                      "bands": "price model trained on 2018-2024 sales; 2025-2026 are out of sample",
                      "source": "stg_ipl_auction_sales (players matched to a master player)"}}
