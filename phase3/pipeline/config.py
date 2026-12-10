"""Paths, constants and licence labels for the Crease phase-3 pipeline.

Everything here is read-only configuration. The pipeline never touches the network.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # crease-data/
# CREASE_MASTER: another master parquet folder (W-50 daily job builds the next version there first). Default master/.
MASTER = Path(os.environ["CREASE_MASTER"]) if os.environ.get("CREASE_MASTER") else ROOT / "master" / "parquet"
P2 = ROOT / "phase2" / "out"
SCOUTS = P2 / "scouts"
WAREHOUSE = ROOT / "phase3" / "warehouse"

# Sample used for the first run and for quick test cycles (season_key values per competition short_name).
# Master venue ids that a rebuild merged into another id (old -> new). Scout files written before the rebuild still use the old id.
VENUE_ID_REMAP = {112: 113}   # 24 Nov 2026: Malahide merged into The Village, Malahide
SAMPLE_FILTER = {"IPL": ["2024", "2025", "2026"], "T20I": ["2025", "2026"]}

# IPL 2027 auction: 16 Dec 2026, ITC Grand Goa (phase2/out/auction2027/rules_2027.md).
AUCTION_DATE = "2026-12-16"
AUCTION_SEASON = 2027

# Form windows (counted in innings / matches strictly before the match date).
FORM_INNINGS_WINDOWS = (5, 10)
FORM_DAYS_WINDOW = 365

# Match-hours model used for weather windows when only the start time is known.
INNINGS1_HOURS = (0.0, 1.5)     # hours after the scheduled start
INNINGS2_HOURS = (1.75, 3.5)
DEW_GAP_THRESHOLD_C = 3.0       # air temp minus dew point; <= 3 C in the 2nd innings = dew likely

# Competition home countries used for the overseas flag (nationality != home).
LEAGUE_HOME = {
    "IPL": {"India"},
    "SMAT": {"India"},
    "BBL": {"Australia"},
    "CPL": {"West Indies"},
    "VB": {"England"},
    "MLC": {"United States of America"},
    "SA20": {"South Africa"},
}

LICENCE = {
    "cricsheet": "ODC-By 1.0 (Cricsheet)",
    "cricreadr": "MIT (cricreadR; values originate from ESPNcricinfo)",
    "espn": "ESPNcricinfo terms: private, not for redistribution",
    "iplt20": "iplt20.com terms: personal use only, private",
    "wikipedia": "CC BY-SA 4.0 (Wikipedia)",
    "dbpedia": "CC BY-SA 3.0 (DBpedia/Wikipedia)",
    "wikidata": "CC0 (Wikidata)",
    "open_meteo": "CC BY 4.0 (Open-Meteo, ERA5 reanalysis)",
    "nasa_power": "Public domain (NASA POWER); labelled fill",
    "cricketboundary": "CC BY-NC 4.0 (The Cricket Boundary)",
    "osm": "ODbL (OpenStreetMap contributors)",
    "derived": "derived in phase 3 from the listed sources",
    "mixed": "mixed; see source column",
    "news_private": "news reports: private, terms-restricted",
}

# Sources whose text must never reach marts (numbers/flags only).
PRIVATE_TEXT_SOURCES = ("espn/commentary.parquet", "espn/stories.parquet")
