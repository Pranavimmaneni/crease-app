"""The model call (docs/PRD.md, Ask step 4): Gemini returns JSON, at most 400 tokens, thinking off.

The model name comes from GEMINI_MODEL. Tests swap in a fake with the same generate() method.
"""
import json
from typing import Protocol

from google import genai
from google.genai import types

from app.config import settings

MAX_OUTPUT_TOKENS = 400

SCHEMA = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "refuse": types.Schema(type=types.Type.BOOLEAN),
        "reason": types.Schema(type=types.Type.STRING),
        "sql": types.Schema(type=types.Type.STRING),
        "answer_template": types.Schema(type=types.Type.STRING),
        "big_number": types.Schema(type=types.Type.STRING),
        "unit": types.Schema(type=types.Type.STRING),
    },
    required=["refuse", "reason", "sql", "answer_template", "big_number", "unit"],
)


class ModelError(RuntimeError):
    pass


class Model(Protocol):
    name: str

    def generate(self, prompt: str) -> dict: ...


class Gemini:
    def __init__(self, name: str | None = None):
        self.name = name or settings().get("GEMINI_MODEL") or "gemini-2.5-flash-lite"
        self._client = genai.Client(api_key=settings()["GEMINI_API_KEY"])

    def _thinking(self) -> types.ThinkingConfig:
        # Gemini 2.5 turns thinking off with a budget of 0. Later models use the lowest level instead.
        if self.name.startswith("gemini-2.5"):
            return types.ThinkingConfig(thinking_budget=0)
        return types.ThinkingConfig(thinking_level="minimal")

    def generate(self, prompt: str) -> dict:
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=SCHEMA,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            temperature=0,
            thinking_config=self._thinking(),
        )
        try:
            response = self._client.models.generate_content(model=self.name, contents=prompt, config=config)
        except Exception as error:  # network, quota or a bad request: the pipeline logs it as failed
            raise ModelError(f"model call failed: {type(error).__name__}: {str(error)[:200]}") from error
        try:
            data = json.loads(response.text or "")
        except json.JSONDecodeError as error:
            raise ModelError("the model did not return valid JSON") from error
        if not isinstance(data, dict):
            raise ModelError("the model did not return a JSON object")
        return data
