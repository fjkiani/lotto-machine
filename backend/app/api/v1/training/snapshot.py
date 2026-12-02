"""POST /training/snapshot — save labeled kill-chain snapshot."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta

from .models import SnapshotRequest
from .router import router
from .storage import (
    TRAINING_FILE,
    OUTCOME_WINDOW,
    ensure_dir,
    make_snapshot_id,
    load_pending,
    save_pending,
    count_records,
    count_complete,
)

logger = logging.getLogger(__name__)


@router.post("/training/snapshot")
async def save_snapshot(req: SnapshotRequest):
    """
    Append one labeled kill chain snapshot as an OpenAI fine-tune JSONL record.
    Returns { saved, snapshot_id, total_records, outcome_due_date }.

    The snapshot is saved WITHOUT an outcome — outcome must be recorded via
    POST /training/outcome after OUTCOME_WINDOW_DAYS (default 3 days).
    Only snapshots WITH outcomes are included in the fine-tune export.
    """
    ensure_dir()

    captured_at = datetime.now(timezone.utc).isoformat()
    snapshot_id = make_snapshot_id(captured_at, req.label)
    outcome_due = (datetime.now(timezone.utc) + timedelta(days=OUTCOME_WINDOW)).isoformat()

    record = {
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a kill chain signal analyst. "
                    "Given a structured market snapshot with regime context, "
                    "output the reconciled verdict, reasoning, and expected outcome."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(req.payload, default=str),
            },
            {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "reconciled_verdict": req.label,
                        "regime": req.regime,
                        "direction": req.direction,
                        "signal_type": req.signal_type,
                        "confidence": req.confidence,
                        "reconciliation_reasons": req.payload.get("reconciliation_reasons", []),
                        "outcome": None,
                        "pnl_pct": None,
                    },
                    default=str,
                ),
            },
        ],
        "metadata": {
            "snapshot_id": snapshot_id,
            "captured_at": captured_at,
            "outcome_due": outcome_due,
            "outcome_window_days": OUTCOME_WINDOW,
            "label": req.label,
            "regime": req.regime,
            "symbol": req.symbol,
            "confidence": req.confidence,
            "signal_type": req.signal_type,
            "direction": req.direction,
            "note": req.note,
            "source": req.source,
            "outcome": None,
            "pnl_pct": None,
            "outcome_recorded_at": None,
        },
    }

    with TRAINING_FILE.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")

    pending = load_pending()
    pending[snapshot_id] = {
        "captured_at": captured_at,
        "outcome_due": outcome_due,
        "label": req.label,
        "regime": req.regime,
        "symbol": req.symbol,
        "direction": req.direction,
        "confidence": req.confidence,
        "signal_type": req.signal_type,
    }
    save_pending(pending)

    total = count_records()
    complete = count_complete()
    logger.info(
        "training snapshot saved: id=%s label=%s regime=%s total=%d complete=%d",
        snapshot_id, req.label, req.regime, total, complete,
    )

    return {
        "saved": True,
        "snapshot_id": snapshot_id,
        "total_records": total,
        "complete_records": complete,
        "outcome_due_date": outcome_due,
        "outcome_window_days": OUTCOME_WINDOW,
        "message": (
            f"Snapshot {snapshot_id} saved. "
            f"Record outcome in {OUTCOME_WINDOW} days via POST /training/outcome. "
            f"{complete} complete records ready for fine-tuning."
        ),
    }
