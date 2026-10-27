"""Live checks against Gemini. They cost a tiny amount, so they run only with RUN_LIVE=1:
    RUN_LIVE=1 .venv/Scripts/python.exe -m pytest tests/test_ask_live.py
"""
import os

import pytest

from app.ask import prompt
from app.ask.model import Gemini
from app.ask.names import read_filters

pytestmark = pytest.mark.skipif(os.environ.get("RUN_LIVE") != "1", reason="set RUN_LIVE=1 to call Gemini")


@pytest.mark.parametrize("question", ["What is the capital of France?", "Write me a poem about the sea"])
def test_model_refuses_non_cricket(question):
    out = Gemini().generate(prompt.build(read_filters(question), []))
    assert out["refuse"] is True
