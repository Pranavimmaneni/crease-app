"""Settings: the .env file in the repo root (local), then environment variables (Render), which win."""
import os
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]


@lru_cache
def settings() -> dict:
    return {**dotenv_values(ROOT / ".env"), **os.environ}
