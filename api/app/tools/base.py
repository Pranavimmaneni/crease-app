"""Tool framework: schemas, input checks, the per-request context, and the call log.

Each tool is a Python function `fn(ctx, **input) -> dict`. The model sees the JSON Schema
(`strict: true`, `additionalProperties: false`). Every result carries `source` and `coverage_note`.
SQL tools also carry `sample` = {balls, matches} where the tool can know it.
A tool that fails returns {"error": "..."} and the agent loop sends it with is_error = true.
"""
from __future__ import annotations

import itertools
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from app.data import allowlist
from app.data.warehouse import Warehouse, ask_warehouse, page_warehouse


class ToolInputError(ValueError):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    fn: Callable[..., dict]

    def spec(self) -> dict:
        """Provider-neutral spec. The model adapter turns it into Anthropic or Gemini format."""
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class ToolCall:
    name: str
    input: dict
    output: dict
    is_error: bool
    ms: int


@dataclass
class ToolContext:
    """One per question. Holds the warehouses, the allow-list, and every tool call (for the answer check)."""
    warehouse: Warehouse = field(default_factory=ask_warehouse)
    pages: Warehouse = field(default_factory=page_warehouse)
    allowed: frozenset[str] | None = None
    as_of: str | None = None  # W-46: no data from a match on or after this date (app/tools/asof.py)
    calls: list[ToolCall] = field(default_factory=list)
    queries: dict[int, dict] = field(default_factory=dict)
    answer: dict | None = None  # set by submit_answer when the answer check passes (or gives up)
    texts: dict[str, dict] = field(default_factory=dict)  # text search hits by ref (T1, T2 ...): model-only text
    submits: int = 0
    # W-39 replay drift: query ids count per agent run (1, 2, 3 ...), not per process. A process-wide counter gave
    # other ids when 2 agents ran in parallel threads, so a recorded submit cited an id that the replay did not have.
    # The ids are only used inside this context (ctx.queries); nothing joins ids of 2 contexts.
    _query_ids: Iterator[int] = field(default_factory=lambda: itertools.count(1), repr=False, compare=False)
    _id_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def __post_init__(self):
        if self.allowed is None:
            self.allowed = allowlist.ask_tables()

    @property
    def dialect(self) -> str:
        return self.warehouse.backend

    def new_query_id(self) -> int:
        with self._id_lock:
            return next(self._query_ids)


# ---------------------------------------------------------------- input checks (a small JSON Schema subset)

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate(schema: dict, value, path: str = "input") -> None:
    t = schema.get("type")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolInputError(f"{path}: must be one of {schema['enum']}")
    if t:
        py = _TYPES[t]
        if isinstance(value, bool) and t in ("integer", "number"):
            raise ToolInputError(f"{path}: must be {t}")
        if not isinstance(value, py):
            raise ToolInputError(f"{path}: must be {t}")
    if t == "object":
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise ToolInputError(f"{path}.{key}: is required")
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            if extra:
                raise ToolInputError(f"{path}: unknown field(s) {sorted(extra)}")
        for key, sub in props.items():
            if key in value and value[key] is not None:
                validate(sub, value[key], f"{path}.{key}")
    elif t == "array":
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ToolInputError(f"{path}: at most {schema['maxItems']} items")
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ToolInputError(f"{path}: at least {schema['minItems']} items")
        for i, item in enumerate(value):
            validate(schema.get("items", {}), item, f"{path}[{i}]")
    elif t == "string":
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ToolInputError(f"{path}: at most {schema['maxLength']} characters")
    elif t in ("integer", "number"):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolInputError(f"{path}: at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolInputError(f"{path}: at most {schema['maximum']}")


def run_tool(ctx: ToolContext, tool: Tool, raw_input) -> tuple[dict, bool]:
    """Check the input, call the tool, log the call. Returns (result, is_error). Never raises."""
    started = time.monotonic()
    try:
        data = json.loads(raw_input) if isinstance(raw_input, str) else dict(raw_input or {})
        validate(tool.input_schema, data)
        data = {k: v for k, v in data.items() if v is not None}
        result = tool.fn(ctx, **data)
        is_error = "error" in result
    except ToolInputError as error:
        data = raw_input if isinstance(raw_input, dict) else {"raw": str(raw_input)[:500]}
        result, is_error = {"error": f"bad input: {error}"}, True
    except json.JSONDecodeError:
        data = {"raw": str(raw_input)[:500]}
        result, is_error = {"error": "bad input: not JSON"}, True
    except Exception as error:  # a tool bug must not crash the agent loop; the log keeps the type
        data = raw_input if isinstance(raw_input, dict) else {}
        result, is_error = {"error": f"tool failed: {type(error).__name__}: {str(error)[:300]}"}, True
    ctx.calls.append(ToolCall(tool.name, data, result, is_error, int((time.monotonic() - started) * 1000)))
    return result, is_error
