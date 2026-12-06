"""W-8 live check (PAID, about $0.01; run only after Pranav's yes): Haiku 5.5 accepts effort and adaptive thinking.

    cd api
    ..\\..\\..\\"Untitled Folder"\\crease-app\\api\\.venv\\Scripts\\python.exe -m app.llm.live_check

Two small calls with the real provider: the router role (structured output, effort low) and the game plan
fallback role (chat, effort high). It prints the model, stop reason, tokens and cost. It never prints the key.
Tests never run this file.
"""
from __future__ import annotations

import json
import sys

ROUTER_SCHEMA = {"type": "object", "properties": {"mode": {"type": "string", "enum": ["stats", "text", "none"]}},
                 "required": ["mode"], "additionalProperties": False}


def main() -> int:
    from app.llm import get_provider, provider_name
    from app.llm.base import ModelError

    if provider_name() != "ANTHROPIC":
        print("MODEL_PROVIDER is not ANTHROPIC: stop.")
        return 2
    provider = get_provider()
    total, ok = 0.0, True
    for role in ("router", "gameplan_fallback"):
        cfg = provider.role(role)
        try:
            if role == "router":
                data, reply = provider.structured(role, system=["Pick the mode for a cricket stats question."],
                                                  user="Kohli strike rate in IPL 2024", schema=ROUTER_SCHEMA)
                answer = json.dumps(data)
            else:
                reply = provider.chat(role, system=["Answer in one short sentence."], tools=[],
                                      user="Name one fielding position on the off side.").step()
                answer = reply.text[:80]
        except ModelError as error:
            ok = False
            print(f"{role}: FAILED kind={error.kind}: {str(error)[:200]}")
            continue
        total += reply.cost_usd
        u = reply.usage
        print(f"{role}: asked {cfg.model} effort={cfg.effort} -> served {reply.model}, stop={reply.stop}, "
              f"in={u.input_tokens} out={u.output_tokens} cost=${reply.cost_usd:.5f} answer={answer!r}")
    print(f"total cost ${total:.5f}; {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
