"""Primary-key uniqueness and foreign-key integrity for every warehouse table."""
import unittest

from .common import T, master
from ..util import REGISTRY
from .. import core, export, marts, reference, staging  # noqa: F401  (registers the table specs)
from .. import s2  # noqa: F401

# Known, documented gaps where a source id is not a master id (reported, not hidden).
FK_TOLERANCE = 0.0


class TestKeys(unittest.TestCase):
    def test_primary_keys_unique(self):
        cat = T("etl_table_catalog")
        for r in cat.itertuples():
            key = [k.strip() for k in str(r.primary_key).split(",") if k.strip()]
            if not key:
                continue
            with self.subTest(table=r.table_name):
                df = T(r.table_name)
                self.assertFalse(df.duplicated(key).any(), f"duplicate key {key} in {r.table_name}")
                # key columns may be null only where the registry documents it (price history team)
                if r.table_name not in ("mart_ipl_price_history", "stg_ipl_squads"):
                    self.assertFalse(df[key].isna().any().any(), f"null key in {r.table_name}")


class TestForeignKeys(unittest.TestCase):
    def test_foreign_keys(self):
        cat = T("etl_table_catalog")
        names = set(cat.table_name)
        for n in sorted(names):
            s = REGISTRY.get(n)
            if s is None:
                continue
            df = T(n)
            for col, ref in s.fks.items():
                if col not in df.columns:
                    continue
                rt, rc = ref.rstrip(")").split("(")
                # staging tables hold the full sources: check them against master, not the sample
                parent = master(rt) if (s.layer == "staging" and rt in ("matches", "players", "teams", "venues", "deliveries")) \
                    else T(rt)
                vals = df[col].dropna()
                vals = vals[vals.astype("int64") >= 0] if vals.dtype.kind in "iuf" or str(vals.dtype) == "Int64" else vals
                bad = ~vals.isin(set(parent[rc]))
                with self.subTest(table=n, column=col):
                    self.assertLessEqual(bad.mean() if len(vals) else 0.0, FK_TOLERANCE,
                                         f"{n}.{col} -> {ref}: {int(bad.sum())} orphan values, e.g. "
                                         f"{vals[bad].head(5).tolist()}")


if __name__ == "__main__":
    unittest.main()
