"""Unit tests for scripts/slave_phylo_agent.py (Phylo Biomni MCP leash + polling)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Dict, List


def _load_mod():
    p = Path(__file__).resolve().parents[1] / "scripts" / "slave_phylo_agent.py"
    spec = importlib.util.spec_from_file_location("slave_phylo_agent", p)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_parse_target_from_full_url():
    mod = _load_mod()
    pid, tid = mod.parse_target(
        None,
        None,
        "https://biomni.phylo.bio/projects/proj_0a834004bb/tasks/sess_880f18ddf7f1",
    )
    assert pid == "proj_0a834004bb"
    assert tid == "sess_880f18ddf7f1"


def test_redact_strips_phylo_key_and_bearer():
    mod = _load_mod()
    s = "Authorization: Bearer sk-phylo-usr01-secretToken123 failed"
    red = mod._redact(s)
    assert "secretToken123" not in red
    assert "sk-phylo-" not in red
    assert "[REDACTED]" in red


def test_poll_task_ignores_stale_message_and_advances_cursor():
    mod = _load_mod()

    class FakeClient:
        def __init__(self) -> None:
            self.calls: List[Dict[str, Any]] = []
            self._step = 0

        def call_tool(self, name: str, arguments: Dict[str, Any], timeout: float = 30.0) -> Dict[str, Any]:
            self.calls.append({"name": name, "arguments": dict(arguments)})
            if name == "list_result_files":
                return {"data": [{"name": "edge_exploit_round3.md"}]}
            self._step += 1
            if self._step == 1:
                # Stale completed chunk from prior message_id — must be skipped!
                return {
                    "status": "completed",
                    "message_id": "msg_old",
                    "blocks": [],
                    "total_blocks": 116,
                    "cursor": 116,
                    "has_more": False,
                }
            if self._step == 2:
                return {
                    "status": "running",
                    "message_id": "msg_new",
                    "blocks": [{"type": "text", "text": "Syncing 5 workers..."}],
                    "returned_from": 0,
                    "total_blocks": 1,
                    "cursor": 1,
                    "has_more": False,
                }
            return {
                "status": "completed",
                "message_id": "msg_new",
                "blocks": [{"type": "text", "text": "Verdict ready."}],
                "returned_from": 1,
                "total_blocks": 2,
                "cursor": 2,
                "has_more": False,
                "final_text": "Verdict ready.",
                "url": "https://biomni.phylo.bio/projects/proj_0a834004bb/tasks/sess_880f18ddf7f1",
            }

    fc = FakeClient()
    receipt = mod.poll_task(
        fc,
        "sess_880f18ddf7f1",
        max_polls=5,
        wait_seconds=1,
        sleep_between=0.0,
        since_block_index=0,
        target_message_id="msg_new",
        quiet=True,
    )
    assert receipt["status"] == "completed"
    assert receipt["message_id"] == "msg_new"
    assert receipt["blocks_seen"] == 2
    assert receipt["cursor"] == 2
    assert receipt["result_files"] == [{"name": "edge_exploit_round3.md"}]
    # Verify third wait_for_next_update advanced since_block_index to 1
    wait_calls = [c["arguments"] for c in fc.calls if c["name"] == "wait_for_next_update"]
    assert wait_calls[2]["since_block_index"] == 1
