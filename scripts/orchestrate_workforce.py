#!/usr/bin/env python3
"""Unified Multi-Agent Workforce Orchestrator & Anti-Sandbagging Leash.

Coordinates BOTH:
  1) Cursor Cloud Agents (`bc-*`) via `cursor_sdk` (`~/.cursor/cursor_cloud_agent.env`)
  2) Phylo Biomni 5-Machine Swarm (`sess_*` / `tsk_*`) via `https://mcp.phylo.bio/mcp`

Subcommands:
  spawn-cursor  --name <label> --repo <github_url> --prompt-file <path> [--model composer-2.5] [--auto-pr] [--pass-gemini-env]
  resume-cursor --agent-id <bc-...> --prompt-file <path> [--model composer-2.5]
  register-phylo --name <label> --url <biomni_url> [--message-id <msg_...>]
  status        [--json]  (polls every active agent in artifacts/workforce_state.json + runs anti-sandbagging detector)

Run with `.venv-cursor-sdk/bin/python scripts/orchestrate_workforce.py ...`
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


REPO_ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = REPO_ROOT / "artifacts" / "workforce_state.json"

SANDBAG_PATTERNS = [
    (re.compile(r"\b([1-9]\d*)\s+skipped\b", re.I), "SKIPPED_TESTS_THEATER"),
    (re.compile(r"\bshould be fine\b|\bprobably works\b|\bbasically ready\b", re.I), "SOFT_ASSUME_HEDGE"),
    (re.compile(r"\b89\.77%\b|\b89\.8%\b", re.I), "LEGACY_BOUNCE_ARTIFACT_CITED"),
    (re.compile(r"\bsynthetic\b.*\btrades\b|\bmock\b.*\breturns\b", re.I), "SYNTHETIC_DATA_SLOP"),
]


def _redact(text: str) -> str:
    return re.sub(
        r"(sk-phylo-[A-Za-z0-9_\-]+|sk-or-v1-[A-Za-z0-9]+|AQ\.[A-Za-z0-9_\-]+|AIza[A-Za-z0-9_\-]+|cursor_[A-Za-z0-9_\-]+|key_[A-Za-z0-9_\-]+|Bearer\s+\S+)",
        "[REDACTED]",
        text or "",
    )


def _load_kv_file(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_credentials() -> Dict[str, str]:
    creds: Dict[str, str] = {}
    for p in (
        REPO_ROOT / ".env",
        Path.home() / ".cursor" / "cursor_cloud_agent.env",
        Path.home() / ".cursor" / "phylo.env",
    ):
        creds.update({k: v for k, v in _load_kv_file(p).items() if v})
    for k in ("CURSOR_API_KEY", "PHYLO_API_KEY", "PHYLO_MCP_URL", "GOOGLE_API_KEY", "GEMINI_API_KEY", "LLM_PROVIDER"):
        if os.environ.get(k):
            creds[k] = os.environ[k]
    return creds


def load_state() -> Dict[str, Any]:
    if STATE_PATH.is_file():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": None, "workers": {}}


def save_state(state: Dict[str, Any]) -> None:
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


def detect_sandbagging(text: str) -> List[str]:
    flags: List[str] = []
    for rx, label in SANDBAG_PATTERNS:
        if rx.search(text or ""):
            flags.append(label)
    return flags


def cmd_spawn_cursor(args: argparse.Namespace) -> int:
    from cursor_sdk import Agent, AgentOptions, CloudAgentOptions, CloudRepository

    creds = load_credentials()
    api_key = creds.get("CURSOR_API_KEY", "")
    if not api_key:
        print("ERROR: CURSOR_API_KEY missing", file=sys.stderr)
        return 1

    prompt = args.prompt or args.prompt_file.read_text(encoding="utf-8")
    env_vars: Dict[str, str] = {}
    if args.pass_gemini_env:
        gkey = creds.get("GOOGLE_API_KEY") or creds.get("GEMINI_API_KEY") or ""
        if gkey:
            env_vars["GOOGLE_API_KEY"] = gkey
            env_vars["GEMINI_API_KEY"] = gkey
            env_vars["LLM_PROVIDER"] = "gemini"

    cloud_opts = CloudAgentOptions(
        repos=[CloudRepository(url=args.repo, starting_ref=args.ref)],
        auto_create_pr=bool(args.auto_pr),
        skip_reviewer_request=True,
        env_vars=env_vars or None,
        metadata={"orchestrator": "zo-workforce", "worker_name": args.name},
    )
    opts = AgentOptions(api_key=api_key, model=args.model, cloud=cloud_opts)
    agent = Agent.create(opts)
    try:
        run = agent.send(prompt)
        run_id = run.id
        agent_id = agent.agent_id
    finally:
        agent.close()

    state = load_state()
    state["workers"][args.name] = {
        "name": args.name,
        "platform": "cursor_cloud",
        "agent_id": agent_id,
        "run_id": run_id,
        "url": f"https://cursor.com/agents/{agent_id}",
        "repo": args.repo,
        "ref": args.ref,
        "model": args.model,
        "status": "running",
        "spawned_at": datetime.now(timezone.utc).isoformat(),
        "sandbag_flags": [],
    }
    save_state(state)
    print(json.dumps(state["workers"][args.name], indent=2))
    return 0


def cmd_resume_cursor(args: argparse.Namespace) -> int:
    from cursor_sdk import Agent, AgentOptions

    creds = load_credentials()
    api_key = creds.get("CURSOR_API_KEY", "")
    if not api_key:
        print("ERROR: CURSOR_API_KEY missing", file=sys.stderr)
        return 1

    prompt = args.prompt or args.prompt_file.read_text(encoding="utf-8")
    with Agent.resume(args.agent_id, AgentOptions(api_key=api_key, model=args.model)) as agent:
        run = agent.send(prompt)
        run_id = run.id

    state = load_state()
    key = args.name or args.agent_id
    entry = state["workers"].get(key, {})
    entry.update({
        "name": key,
        "platform": "cursor_cloud",
        "agent_id": args.agent_id,
        "run_id": run_id,
        "url": f"https://cursor.com/agents/{args.agent_id}",
        "model": args.model,
        "status": "running",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    state["workers"][key] = entry
    save_state(state)
    print(json.dumps(entry, indent=2))
    return 0


def cmd_register_phylo(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from slave_phylo_agent import PhyloMCPClient, parse_target

    creds = load_credentials()
    pid, tid = parse_target(None, None, args.url)
    client = PhyloMCPClient(creds["PHYLO_API_KEY"], creds.get("PHYLO_MCP_URL", "https://mcp.phylo.bio/mcp"))
    sc = client.call_tool("wait_for_next_update", {"task_id": tid, "max_wait_seconds": 2})

    state = load_state()
    state["workers"][args.name] = {
        "name": args.name,
        "platform": "phylo_biomni",
        "project_id": pid,
        "task_id": tid,
        "message_id": args.message_id or sc.get("message_id"),
        "url": args.url,
        "status": (sc.get("status") or "unknown").lower(),
        "total_blocks": sc.get("total_blocks"),
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "sandbag_flags": [],
    }
    save_state(state)
    print(json.dumps(state["workers"][args.name], indent=2))
    return 0


def _poll_cursor_worker(w: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    import base64
    import urllib.request

    agent_id = w["agent_id"]
    out = dict(w)
    auth = "Basic " + base64.b64encode(f"{api_key}:".encode()).decode()
    try:
        req = urllib.request.Request(
            f"https://api.cursor.com/v0/agents/{agent_id}",
            headers={"Authorization": auth, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        target = data.get("target") or {}
        out["status"] = str(data.get("status") or "unknown").lower()
        out["agent_summary"] = data.get("name")
        out["branch"] = target.get("branchName") or out.get("branch")
        out["pr_url"] = target.get("prUrl") or (data.get("source") or {}).get("prUrl") or out.get("pr_url")
        out["files_changed"] = data.get("filesChanged")
        out["lines_added"] = data.get("linesAdded")
        out["poll_error"] = None

        req_conv = urllib.request.Request(
            f"https://api.cursor.com/v0/agents/{agent_id}/conversation",
            headers={"Authorization": auth, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req_conv, timeout=15) as r2:
            conv = json.loads(r2.read().decode())
        msgs = conv.get("messages") or []
        assistant_msgs = [m for m in msgs if m.get("type") == "assistant_message" and m.get("text")]
        if assistant_msgs:
            last_text = str(assistant_msgs[-1].get("text") or "")
            out["message_id"] = assistant_msgs[-1].get("id")
            out["total_blocks"] = len(msgs)
            out["final_text_tail"] = _redact(last_text[-900:])
            out["sandbag_flags"] = detect_sandbagging(last_text)
    except Exception as exc:
        out["poll_error"] = _redact(str(exc))[:300]
    return out


def _poll_phylo_worker(w: Dict[str, Any], creds: Dict[str, str]) -> Dict[str, Any]:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from slave_phylo_agent import PhyloMCPClient

    out = dict(w)
    try:
        client = PhyloMCPClient(creds["PHYLO_API_KEY"], creds.get("PHYLO_MCP_URL", "https://mcp.phylo.bio/mcp"))
        tid = w["task_id"]
        sc = client.call_tool("wait_for_next_update", {"task_id": tid, "max_wait_seconds": 2})
        rf = client.call_tool("list_result_files", {"task_id": tid})
        files = rf.get("data") or []
        tail = sc.get("final_text") or ""
        out.update({
            "status": (sc.get("status") or "unknown").lower(),
            "message_id": sc.get("message_id"),
            "total_blocks": sc.get("total_blocks"),
            "has_more": sc.get("has_more"),
            "latest_files": [f.get("name") for f in files[:6]],
            "final_text_tail": _redact(tail[-900:]),
            "sandbag_flags": detect_sandbagging(tail),
            "poll_error": None,
        })
    except Exception as exc:
        out["poll_error"] = _redact(str(exc))[:300]
    return out


def cmd_status(args: argparse.Namespace) -> int:
    creds = load_credentials()
    state = load_state()
    updated_workers: Dict[str, Any] = {}
    for name, w in state.get("workers", {}).items():
        if w.get("platform") == "cursor_cloud":
            updated_workers[name] = _poll_cursor_worker(w, creds.get("CURSOR_API_KEY", ""))
        elif w.get("platform") == "phylo_biomni":
            updated_workers[name] = _poll_phylo_worker(w, creds)
        else:
            updated_workers[name] = w

    state["workers"] = updated_workers
    save_state(state)

    summary = {
        "ts": state["updated_at"],
        "counts": {
            "total": len(updated_workers),
            "running": sum(1 for v in updated_workers.values() if v.get("status") in ("running", "in_progress", "starting", "queued")),
            "completed": sum(1 for v in updated_workers.values() if v.get("status") in ("completed", "finished")),
            "sandbag_alerts": sum(len(v.get("sandbag_flags") or []) for v in updated_workers.values()),
        },
        "workers": {
            k: {
                "platform": v.get("platform"),
                "id": v.get("agent_id") or v.get("task_id"),
                "run_or_msg": v.get("run_id") or v.get("message_id"),
                "status": v.get("status"),
                "blocks": v.get("total_blocks"),
                "branch": v.get("branch"),
                "pr_url": v.get("pr_url"),
                "latest_files": v.get("latest_files"),
                "sandbag_flags": v.get("sandbag_flags"),
                "poll_error": v.get("poll_error"),
                "tail": (v.get("final_text_tail") or "")[-320:],
            }
            for k, v in updated_workers.items()
        },
    }
    if args.json:
        print(json.dumps(summary))
    else:
        print(json.dumps(summary, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Unified Cursor Cloud + Phylo Biomni Workforce Orchestrator")
    sub = p.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("spawn-cursor")
    sc.add_argument("--name", required=True)
    sc.add_argument("--repo", default="https://github.com/fjkiani/lotto-machine")
    sc.add_argument("--ref", default="main")
    sc.add_argument("--model", default="composer-2.5")
    sc.add_argument("--prompt", default=None)
    sc.add_argument("--prompt-file", type=Path, default=None)
    sc.add_argument("--auto-pr", action="store_true")
    sc.add_argument("--pass-gemini-env", action="store_true")
    sc.set_defaults(func=cmd_spawn_cursor)

    rc = sub.add_parser("resume-cursor")
    rc.add_argument("--name", default=None)
    rc.add_argument("--agent-id", required=True)
    rc.add_argument("--model", default="composer-2.5")
    rc.add_argument("--prompt", default=None)
    rc.add_argument("--prompt-file", type=Path, default=None)
    rc.set_defaults(func=cmd_resume_cursor)

    rp = sub.add_parser("register-phylo")
    rp.add_argument("--name", required=True)
    rp.add_argument("--url", required=True)
    rp.add_argument("--message-id", default=None)
    rp.set_defaults(func=cmd_register_phylo)

    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_status)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
