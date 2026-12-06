"""Every tool and output schema that goes to the model has additionalProperties false on every object. Strict tool
use (anthropic_provider.tool_param) refuses a call without it with a 400: the W-29 run (6 Dec) found this in the player
plan writer, so every player plan fell back to the data pack. No model."""
import pytest

from app.agents import router, stats_agent, text_agent
from app.analyst import core
from app.gameplan import agent as plan_agent
from app.gameplan import player_writer
from app.tools.stats_tools import STATS_TOOLS
from app.tools.text_tools import TEXT_TOOLS


def objects_without_flag(schema, path="$") -> list[str]:
    out = []
    if isinstance(schema, dict):
        if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
            out.append(path)
        for k, v in schema.items():
            out += objects_without_flag(v, f"{path}.{k}")
    elif isinstance(schema, list):
        for i, v in enumerate(schema):
            out += objects_without_flag(v, f"{path}[{i}]")
    return out


SCHEMAS = {
    "player_writer.SUBMIT_SCHEMA": player_writer.SUBMIT_SCHEMA,
    "gameplan.agent.SUBMIT_SCHEMA": plan_agent.SUBMIT_SCHEMA,
    "stats_agent.SUBMIT_SCHEMA": stats_agent.SUBMIT_SCHEMA,
    "text_agent.SUBMIT_SCHEMA": text_agent.SUBMIT_SCHEMA,
    "router.ROUTER_SCHEMA": router.ROUTER_SCHEMA,
    "analyst.core.ASK_SCHEMA": core.ASK_SCHEMA,
    **{f"stats tool {t.name}": t.input_schema for t in STATS_TOOLS},
    **{f"text tool {t.name}": t.input_schema for t in TEXT_TOOLS},
}


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_every_object_is_closed(name):
    assert objects_without_flag(SCHEMAS[name]) == []
