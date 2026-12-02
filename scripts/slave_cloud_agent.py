#!/usr/bin/env python3
"""Resume a Cursor cloud agent (bc-*) and slave it with a prompt via cursor-sdk.

Usage:
  .venv-cursor-sdk/bin/python scripts/slave_cloud_agent.py \\
      --agent-id bc-f484c631-dcf2-4419-a3d3-ba415fda0041 \\
      --prompt-file /tmp/slave.txt

Requires CURSOR_API_KEY. See ~/.cursor/skills-cursor/sdk/SKILL.md
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cursor_sdk import Agent, AgentOptions, SDKAssistantMessage, TextBlock


DEFAULT_PROMPT = """AUDITOR (Zo SDK) — do not ask Alpha.

Status check against sellable contract:
1) Quote Gate table A–E from last turn (GREEN/HARD BLOCK only if artifacts exist).
2) Soft-reject Gate B if row is PAYWALL_FALLBACK labeled GREEN — say PERSIST_OK/SIGNAL_STALE.
3) If AXLFI_PRO_COOKIE / session env is present THIS run: bootstrap LIVE DP → SPY+QQQ+1 name → HF_SIGNAL_PACK with data_freshness=LIVE → update PR #13.
4) If Pro env missing: HARD BLOCK one line naming exact env var; stop thrash; no essays.
5) Reply: Gate | Result | Path | Sellable? only.
"""


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--agent-id", required=True, help="Cloud agent id (bc-...)")
    p.add_argument("--prompt", default=None)
    p.add_argument("--prompt-file", type=Path, default=None)
    p.add_argument("--model", default="composer-2.5")
    args = p.parse_args()

    api_key = os.environ.get("CURSOR_API_KEY", "").strip()
    if not api_key:
        print("CURSOR_API_KEY missing", file=sys.stderr)
        return 1

    prompt = args.prompt
    if args.prompt_file:
        prompt = args.prompt_file.read_text()
    if not prompt:
        prompt = DEFAULT_PROMPT

    print(f"resuming {args.agent_id} …", flush=True)
    with Agent.resume(
        args.agent_id,
        AgentOptions(api_key=api_key, model=args.model),
    ) as agent:
        print(f"agent_id={agent.agent_id}", flush=True)
        run = agent.send(prompt)
        print(f"run_id={run.id}", flush=True)
        for message in run.messages():
            if isinstance(message, SDKAssistantMessage):
                for block in message.message.content:
                    if isinstance(block, TextBlock):
                        print(block.text, end="", flush=True)
        print()
        result = run.wait()
        print(f"\nstatus={result.status}", flush=True)
        return 0 if result.status == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
