"""CLI: python -m backend.app.graph.llm_client leash < claim.txt"""
from __future__ import annotations

import json
import sys

from .leash import agent_leash


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] != "leash":
        sys.stderr.write("usage: python -m backend.app.graph.llm_client leash < claim.txt\n")
        sys.exit(2)
    out = agent_leash(sys.stdin.read())
    sys.stdout.write(
        json.dumps(
            {
                "verdict": out.get("verdict"),
                "reason": out.get("reason"),
                "provider": out.get("provider"),
                "model": out.get("model"),
                "status": out.get("status"),
            }
        )
    )
    sys.exit(0 if out.get("verdict") == "PASS" else 1)


if __name__ == "__main__":
    main()
