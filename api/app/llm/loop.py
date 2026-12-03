"""The manual tool loop shared by the agents (ARCHITECTURE.md 6.2 step 4).

Every tool call goes through app/tools/base.run_tool (input check, guard, log). At most `max_tool_calls`
tool calls; after that the model gets one last turn with no more tool results allowed.
Tools named in `free` (for example submit_answer) do not count against the limit.
`done()` is checked after each turn of tool results; when it returns True the loop stops (status 'ok').
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from app.llm.base import ModelError, Chat, ModelReply, ToolResult, Usage
from app.tools.base import Tool, ToolContext, run_tool

MAX_PAUSES = 3


@dataclass
class LoopResult:
    status: str  # 'ok', 'refusal', 'max_tokens', 'tool_limit', 'other'
    text: str
    turns: int = 0
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    models: list[str] = field(default_factory=list)
    refusal_category: str | None = None


def run_tool_loop(chat: Chat, tools: list[Tool], ctx: ToolContext, *, max_tool_calls: int = 8,
                  free: frozenset[str] = frozenset(), done: Callable[[], bool] | None = None,
                  max_turns: int = 16) -> LoopResult:
    by_name = {t.name: t for t in tools}
    out = LoopResult("other", "")
    calls = pauses = 0
    while True:
        try:
            reply: ModelReply = chat.step()
        except ModelError as error:
            error.spent = out  # the turns before the error cost money: the caller logs them
            raise
        out.turns += 1
        out.usage.add(reply.usage)
        out.cost_usd += reply.cost_usd
        if reply.model and reply.model not in out.models:
            out.models.append(reply.model)
        if reply.stop == "pause" and pauses < MAX_PAUSES:
            pauses += 1
            continue
        if reply.stop != "tool_use":
            out.text = reply.text
            out.status = {"end": "ok", "refusal": "refusal", "max_tokens": "max_tokens"}.get(reply.stop, "other")
            out.refusal_category = reply.refusal_category
            return out
        results = []
        for call in reply.tool_calls:
            tool = by_name.get(call.name)
            if tool is None:
                results.append(ToolResult(call.id, call.name, {"error": f"unknown tool '{call.name}'"}, True))
                continue
            if tool.name in free:
                output, is_error = run_tool(ctx, tool, call.input)
                results.append(ToolResult(call.id, call.name, output, is_error))
                continue
            if calls >= max_tool_calls:
                results.append(ToolResult(call.id, call.name, {
                    "error": f"tool limit reached ({max_tool_calls} calls). Answer now from the results you have, "
                             "or say that you cannot answer."}, True))
                continue
            calls += 1
            output, is_error = run_tool(ctx, tool, call.input)
            results.append(ToolResult(call.id, call.name, output, is_error))
        if done is not None and done():
            out.status = "ok"
            return out
        if out.turns >= max_turns:
            out.status = "tool_limit"
            return out
        chat.add_tool_results(results)
        if calls >= max_tool_calls + 2:  # the model ignored the limit twice: stop
            out.status = "tool_limit"
            return out
