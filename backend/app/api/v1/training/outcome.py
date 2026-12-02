"""POST /training/outcome + GET /training/pending-outcomes."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from fastapi import HTTPException

from .models import OutcomeRequest
from .router import router
from .storage import (
    TRAINING_FILE,
    OUTCOME_WINDOW,
    load_pending,
    save_pending,
    count_complete,
)

logger = logging.getLogger(__name__)


@router.post("/training/outcome")
async def record_outcome(req: OutcomeRequest):
    """
    Record the actual WIN/LOSS outcome for a previously saved snapshot.
    Patches the JSONL record in-place (rewrites file).
    Removes snapshot from pending index.

    Quality gates:
    - outcome must be WIN / LOSS / NEUTRAL
    - pnl_pct must be in [-50, 50] range
    - source must be non-empty (min 3 chars) — prevents noisy labels
    """
    if req.outcome not in ("WIN", "LOSS", "NEUTRAL"):
        raise HTTPException(status_code=422, detail="outcome must be WIN, LOSS, or NEUTRAL")
    if not (-50.0 <= req.pnl_pct <= 50.0):
        raise HTTPException(status_code=422, detail="pnl_pct must be between -50 and 50")
    if len(req.source.strip()) < 3:
        raise HTTPException(
            status_code=422,
            detail="source is required (min 3 chars). Describe where the P&L came from, e.g. 'closed at 2pm, +1.4%'",
        )

    if not TRAINING_FILE.exists():
        raise HTTPException(status_code=404, detail="No training snapshots found.")

    recorded_at = datetime.now(timezone.utc).isoformat()
    found = False

    with TRAINING_FILE.open("r") as f:
        all_lines = [l.strip() for l in f if l.strip()]

    patched_lines = []
    for line in all_lines:
        try:
            rec = json.loads(line)
            if rec.get("metadata", {}).get("snapshot_id") == req.snapshot_id:
                rec["metadata"]["outcome"] = req.outcome
                rec["metadata"]["pnl_pct"] = req.pnl_pct
                rec["metadata"]["outcome_recorded_at"] = recorded_at
                rec["metadata"]["days_elapsed"] = req.days_elapsed
                rec["metadata"]["exit_price"] = req.exit_price
                rec["metadata"]["outcome_source"] = req.source.strip()
                rec["metadata"]["outcome_note"] = req.note
                for msg in rec.get("messages", []):
                    if msg.get("role") == "assistant":
                        try:
                            content = json.loads(msg["content"])
                            content["outcome"] = req.outcome
                            content["pnl_pct"] = req.pnl_pct
                            msg["content"] = json.dumps(content, default=str)
                        except Exception:
                            pass
                found = True
            patched_lines.append(json.dumps(rec, default=str))
        except Exception:
            patched_lines.append(line)

    if not found:
        raise HTTPException(status_code=404, detail=f"Snapshot {req.snapshot_id} not found.")

    with TRAINING_FILE.open("w") as f:
        f.write("\n".join(patched_lines) + "\n")

    pending = load_pending()
    pending.pop(req.snapshot_id, None)
    save_pending(pending)

    complete = count_complete()
    logger.info(
        "outcome recorded: id=%s outcome=%s pnl=%.2f%% complete=%d",
        req.snapshot_id, req.outcome, req.pnl_pct, complete,
    )

    return {
        "recorded": True,
        "snapshot_id": req.snapshot_id,
        "outcome": req.outcome,
        "pnl_pct": req.pnl_pct,
        "complete_records": complete,
        "ready_for_finetune": complete >= 50,
        "message": (
            f"Outcome {req.outcome} ({req.pnl_pct:+.2f}%) recorded for {req.snapshot_id}. "
            f"{complete} complete records ready for fine-tuning."
        ),
    }


@router.get("/training/pending-outcomes")
async def pending_outcomes():
    """
    Return snapshots that are past their outcome_due date but have no outcome recorded.
    Frontend uses this to show 'Record Outcome' prompts to the operator.
    """
    pending = load_pending()
    now = datetime.now(timezone.utc)
    overdue = []
    upcoming = []

    for sid, meta in pending.items():
        try:
            due = datetime.fromisoformat(meta["outcome_due"])
            days_overdue = (now - due).days
            entry = {**meta, "snapshot_id": sid, "days_overdue": days_overdue}
            if now >= due:
                overdue.append(entry)
            else:
                days_until = (due - now).days
                entry["days_until_due"] = days_until
                upcoming.append(entry)
        except Exception:
            overdue.append({**meta, "snapshot_id": sid, "days_overdue": 0})

    overdue.sort(key=lambda x: x.get("days_overdue", 0), reverse=True)
    upcoming.sort(key=lambda x: x.get("days_until_due", 99))

    return {
        "overdue_count": len(overdue),
        "upcoming_count": len(upcoming),
        "overdue": overdue,
        "upcoming": upcoming,
        "outcome_window_days": OUTCOME_WINDOW,
    }
