#!/usr/bin/env python3
"""Programmatic Phylo Biomni Agent Leash & Polling Client (MCP Streamable HTTP).

Mirrors `scripts/slave_cloud_agent.py` (Cursor Cloud SDK leash) extended to
Phylo Biomni MCP (`https://mcp.phylo.bio/mcp`).

Capabilities:
  - Auto-loads PHYLO_API_KEY from env, ~/.cursor/phylo.env, or repo .env
  - Accepts raw task ID (`sess_...` / `tsk_...`) OR full Biomni URL
  - Inspects live task state & result files (`--inspect`)
  - Sends a leash directive (`send_message`) and long-polls `wait_for_next_update`
    incrementally via `since_block_index` until terminal status or `--max-polls`
  - Starts new tasks (`--start-new`), polls existing runs (`--poll-only`),
    or triggers Scientific Review (`--review`)
  - Saves full JSON transcript receipt to `--receipt-out` (default: artifacts/phylo_leash_<task>.json)

Exit codes (matching Cursor SDK Production Best Practice #2):
  0 = completed (or --inspect / --review succeeded)
  1 = startup / auth / network / MCP protocol error
  2 = task finished in failed / cancelled state
  3 = task still running after --max-polls (call again with --poll-only)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_MCP_URL = "https://mcp.phylo.bio/mcp"
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "canceled", "error"}
URL_RE = re.compile(r"/projects/([^/]+)/tasks/([^/?#]+)")


def _redact(text: str) -> str:
    return re.sub(r"(sk-phylo-[A-Za-z0-9_\-]+|Bearer\s+\S+)", "[REDACTED]", text or "")


def load_phylo_env(repo_root: Optional[Path] = None) -> Tuple[str, str]:
    """Resolve PHYLO_API_KEY and PHYLO_MCP_URL without printing secrets."""
    key = os.environ.get("PHYLO_API_KEY", "").strip()
    url = os.environ.get("PHYLO_MCP_URL", "").strip()

    candidates: List[Path] = [Path.home() / ".cursor" / "phylo.env"]
    if repo_root is not None:
        candidates.append(repo_root / ".env")
    candidates.append(Path.cwd() / ".env")

    for path in candidates:
        if key and url:
            break
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "PHYLO_API_KEY" and not key and v:
                key = v
            elif k == "PHYLO_MCP_URL" and not url and v:
                url = v

    return key, (url or DEFAULT_MCP_URL)


def parse_target(
    task_id: Optional[str],
    project_id: Optional[str],
    url: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Extract (project_id, task_id) from raw args or full Biomni URL."""
    pid = project_id
    tid = task_id
    for candidate in (url, task_id):
        if candidate and "://" in candidate:
            m = URL_RE.search(candidate)
            if m:
                pid = pid or m.group(1)
                tid = m.group(2)
    return pid, tid


class PhyloMCPClient:
    """Minimal zero-dependency Streamable HTTP MCP client for https://mcp.phylo.bio/mcp."""

    def __init__(self, api_key: str, mcp_url: str = DEFAULT_MCP_URL, timeout: float = 90.0) -> None:
        if not api_key:
            raise ValueError("PHYLO_API_KEY is missing (set env or ~/.cursor/phylo.env)")
        self.api_key = api_key
        self.mcp_url = mcp_url
        self.timeout = timeout
        self._req_id = 0

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Dict[str, Any]:
        self._req_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._req_id,
            "method": method,
            "params": params or {},
        }
        req = urllib.request.Request(
            self.mcp_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Phylo MCP HTTP {exc.code}: {_redact(body[:400])}") from exc
        except Exception as exc:
            raise RuntimeError(f"Phylo MCP request failed: {_redact(str(exc))}") from exc

        # Streamable HTTP returns either SSE `data: {...}` frames or plain JSON
        parsed: Optional[Dict[str, Any]] = None
        for line in raw.splitlines():
            if line.startswith("data: "):
                parsed = json.loads(line[6:])
        if parsed is None:
            parsed = json.loads(raw)
        if "error" in parsed:
            raise RuntimeError(f"Phylo MCP JSON-RPC error: {_redact(json.dumps(parsed['error']))}")
        return parsed

    def call_tool(self, name: str, arguments: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        res = self._rpc("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        result = res.get("result") or {}
        if result.get("isError"):
            text = ""
            for item in result.get("content") or []:
                if isinstance(item, dict) and item.get("text"):
                    text += item["text"]
            raise RuntimeError(f"Phylo MCP tool '{name}' returned error: {_redact(text[:500])}")
        sc = result.get("structuredContent")
        if isinstance(sc, dict):
            return sc
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("text"):
                try:
                    return json.loads(item["text"])
                except json.JSONDecodeError:
                    return {"text": item["text"]}
        return result


def _print_blocks(blocks: List[Dict[str, Any]], start_idx: int) -> None:
    for offset, block in enumerate(blocks):
        idx = start_idx + offset
        btype = block.get("type")
        if btype == "text":
            txt = (block.get("text") or "").strip()
            if txt:
                print(f"[{idx:03d}] AGENT: {txt}", flush=True)
        elif btype == "tool_use":
            name = block.get("name") or "tool"
            desc = block.get("description") or ""
            print(f"[{idx:03d}] TOOL : {name} — {desc}", flush=True)
        elif btype == "tool_result":
            pass
        else:
            print(f"[{idx:03d}] EVENT: {btype}", flush=True)


def poll_task(
    client: PhyloMCPClient,
    task_id: str,
    *,
    max_polls: int = 30,
    wait_seconds: int = 25,
    sleep_between: float = 2.0,
    since_block_index: Optional[int] = None,
    target_message_id: Optional[str] = None,
    quiet: bool = False,
) -> Dict[str, Any]:
    """Long-poll `wait_for_next_update` until terminal status or max_polls exhausted."""
    cursor = since_block_index
    all_blocks: List[Dict[str, Any]] = []
    polls = 0
    last_sc: Dict[str, Any] = {}
    started_at = datetime.now(timezone.utc).isoformat()

    while polls < max_polls:
        polls += 1
        args: Dict[str, Any] = {
            "task_id": task_id,
            "max_wait_seconds": wait_seconds,
        }
        if cursor is not None:
            args["since_block_index"] = cursor

        sc = client.call_tool("wait_for_next_update", args, timeout=max(45.0, wait_seconds + 30.0))
        last_sc = sc
        msg_id = sc.get("message_id")
        status = (sc.get("status") or "").lower()
        blocks = sc.get("blocks") or []
        returned_from = sc.get("returned_from") or (cursor or 0)
        total_blocks = sc.get("total_blocks")

        # If we just triggered a new message, ignore stale completed chunks from the previous message
        if target_message_id and msg_id and msg_id != target_message_id and status in TERMINAL_STATUSES:
            if not quiet:
                print(
                    f"[poll {polls}/{max_polls}] waiting for new message_id={target_message_id} (saw prior {msg_id})...",
                    flush=True,
                )
            time.sleep(sleep_between)
            continue

        if blocks:
            if not quiet:
                _print_blocks(blocks, returned_from)
            all_blocks.extend(blocks)

        next_cursor = sc.get("cursor")
        if next_cursor is None and total_blocks is not None:
            next_cursor = int(total_blocks)
        elif next_cursor is None and blocks:
            next_cursor = returned_from + len(blocks)
        if next_cursor is not None:
            cursor = int(next_cursor)

        has_more = bool(sc.get("has_more"))
        if not quiet:
            print(
                f"[poll {polls}/{max_polls}] status={status or 'unknown'} msg={msg_id} "
                f"blocks={len(blocks)} total={total_blocks} cursor={cursor} has_more={has_more}",
                flush=True,
            )

        if status in TERMINAL_STATUSES and not has_more:
            break

        if not has_more:
            time.sleep(sleep_between)

    result_files = []
    try:
        rf = client.call_tool("list_result_files", {"task_id": task_id}, timeout=30.0)
        result_files = rf.get("data") or []
    except Exception:
        result_files = last_sc.get("result_files") or []

    return {
        "task_id": task_id,
        "url": last_sc.get("url"),
        "message_id": last_sc.get("message_id"),
        "status": (last_sc.get("status") or "unknown").lower(),
        "polls": polls,
        "total_blocks": last_sc.get("total_blocks"),
        "cursor": cursor,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "final_text": last_sc.get("final_text") or "",
        "result_files": result_files,
        "blocks_seen": len(all_blocks),
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Programmatic Phylo Biomni agent leash & poller via MCP")
    p.add_argument("--url", default=None, help="Full Biomni task URL (https://biomni.phylo.bio/projects/.../tasks/...)")
    p.add_argument("--project-id", default=None, help="Project ID (proj_... or prj_...)")
    p.add_argument("--task-id", default=None, help="Task / session ID (sess_... or tsk_...)")
    p.add_argument("--prompt", default=None, help="Leash directive to send via send_message / start_new_task")
    p.add_argument("--prompt-file", type=Path, default=None, help="Read leash directive from file")
    p.add_argument("--file-ids", nargs="*", default=None, help="Optional uploaded file_ids to attach")
    p.add_argument("--inspect", action="store_true", help="Inspect current status, latest blocks, and result files without sending")
    p.add_argument("--poll-only", action="store_true", help="Poll an already-running task until completion without sending")
    p.add_argument("--start-new", action="store_true", help="Start a brand-new task in --project-id and poll it")
    p.add_argument("--task-name", default=None, help="Optional title when using --start-new")
    p.add_argument("--review", action="store_true", help="Trigger request_review on a completed task")
    p.add_argument("--no-wait", action="store_true", help="Send directive and exit immediately after returning message_id")
    p.add_argument("--max-polls", type=int, default=30, help="Max wait_for_next_update long-polls (default 30)")
    p.add_argument("--wait-seconds", type=int, default=25, help="Server-side long-poll timeout per call (default 25s)")
    p.add_argument("--sleep-between", type=float, default=2.0, help="Client sleep between empty polls (default 2s)")
    p.add_argument("--receipt-out", type=Path, default=None, help="Write JSON receipt artifact to this path")
    p.add_argument("--json", action="store_true", help="Emit compact JSON summary to stdout")
    args = p.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    api_key, mcp_url = load_phylo_env(repo_root)
    if not api_key:
        print("ERROR: PHYLO_API_KEY missing (set env or ~/.cursor/phylo.env)", file=sys.stderr)
        return 1

    project_id, task_id = parse_target(args.task_id, args.project_id, args.url)
    client = PhyloMCPClient(api_key=api_key, mcp_url=mcp_url)

    try:
        if args.inspect:
            if not task_id:
                print("ERROR: --inspect requires --task-id or --url", file=sys.stderr)
                return 1
            sc = client.call_tool("wait_for_next_update", {"task_id": task_id, "max_wait_seconds": 3})
            rf = client.call_tool("list_result_files", {"task_id": task_id})
            files = rf.get("data") or []
            summary = {
                "task_id": task_id,
                "url": sc.get("url"),
                "status": sc.get("status"),
                "message_id": sc.get("message_id"),
                "total_blocks": sc.get("total_blocks"),
                "cursor": sc.get("cursor"),
                "has_more": sc.get("has_more"),
                "result_file_count": len(files),
                "latest_files": [f.get("name") for f in files[:8]],
                "final_text_tail": (sc.get("final_text") or "")[-1200:],
            }
            if args.json:
                print(json.dumps(summary))
            else:
                print(json.dumps(summary, indent=2))
            return 0

        if args.review:
            if not task_id:
                print("ERROR: --review requires --task-id or --url", file=sys.stderr)
                return 1
            rv = client.call_tool("request_review", {"task_id": task_id}, timeout=90.0)
            print(json.dumps(rv, indent=2))
            return 0

        prompt = args.prompt
        if args.prompt_file:
            prompt = args.prompt_file.read_text(encoding="utf-8")

        target_message_id: Optional[str] = None
        send_receipt: Optional[Dict[str, Any]] = None

        if args.start_new:
            if not project_id or not prompt:
                print("ERROR: --start-new requires --project-id and --prompt/--prompt-file", file=sys.stderr)
                return 1
            payload: Dict[str, Any] = {"project_id": project_id, "message": prompt}
            if args.file_ids:
                payload["file_ids"] = args.file_ids
            if args.task_name:
                payload["task_name"] = args.task_name
            send_receipt = client.call_tool("start_new_task", payload, timeout=60.0)
            task_id = send_receipt.get("task_id") or (send_receipt.get("task") or {}).get("id")
            target_message_id = send_receipt.get("message_id")
            if not args.json:
                print(
                    f"STARTED task_id={task_id} message_id={target_message_id} status={send_receipt.get('status')} url={send_receipt.get('url')}",
                    flush=True,
                )
        elif not args.poll_only:
            if not task_id or not prompt:
                print("ERROR: provide --task-id/--url and --prompt/--prompt-file (or use --inspect / --poll-only)", file=sys.stderr)
                return 1
            payload = {"task_id": task_id, "message": prompt}
            if project_id:
                payload["project_id"] = project_id
            if args.file_ids:
                payload["file_ids"] = args.file_ids
            send_receipt = client.call_tool("send_message", payload, timeout=60.0)
            target_message_id = send_receipt.get("message_id")
            if not args.json:
                print(
                    f"DISPATCHED task_id={task_id} message_id={target_message_id} status={send_receipt.get('status')} url={send_receipt.get('url')}",
                    flush=True,
                )

        if not task_id:
            print("ERROR: could not determine task_id", file=sys.stderr)
            return 1

        if args.no_wait:
            out = {"task_id": task_id, "message_id": target_message_id, "send_receipt": send_receipt}
            if args.receipt_out:
                args.receipt_out.parent.mkdir(parents=True, exist_ok=True)
                args.receipt_out.write_text(json.dumps(out, indent=2), encoding="utf-8")
            print(json.dumps(out, indent=2))
            return 0

        receipt = poll_task(
            client,
            task_id,
            max_polls=args.max_polls,
            wait_seconds=args.wait_seconds,
            sleep_between=args.sleep_between,
            since_block_index=0 if target_message_id else None,
            target_message_id=target_message_id,
            quiet=args.json,
        )
        if send_receipt is not None:
            receipt["send_receipt"] = {
                "message_id": send_receipt.get("message_id"),
                "status": send_receipt.get("status"),
                "url": send_receipt.get("url"),
            }

        receipt_path = args.receipt_out or (repo_root / "artifacts" / f"phylo_leash_{task_id}.json")
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")

        if args.json:
            print(json.dumps({k: v for k, v in receipt.items() if k != "final_text"}))
        else:
            print(f"\n=== FINAL STATUS: {receipt['status']} | receipt: {receipt_path} ===", flush=True)

        st = receipt["status"]
        if st == "completed":
            return 0
        if st in ("failed", "cancelled", "canceled", "error"):
            return 2
        return 3

    except Exception as exc:
        print(f"ERROR: {_redact(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
