"""Scouts2 stages: strategy data from phase2/out/scouts2/ (merged 25 Nov 2026).

Each module registers its stages with staging.stage(...) at import, so staging.run() builds and caches them.
A module that is missing or fails to import is reported and skipped; the rest of the pipeline still runs.
"""
import importlib

from ..util import log

MODULES = ["context_leagues", "tracking_tags", "knowledge", "fixtures_news", "text_facts"]
LOADED = []
for _m in MODULES:
    try:
        importlib.import_module(f"{__name__}.{_m}")
        LOADED.append(_m)
    except ModuleNotFoundError as exc:
        if exc.name != f"{__name__}.{_m}":
            raise
        log(f"s2: module {_m} not present (skipped)")
