"""GET /training/export + GET /training/status."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import FileResponse

from .router import router
from .storage import (
    TRAINING_FILE,
    OUTCOME_WINDOW,
    ensure_dir,
    load_pending,
    count_records,
    count_complete,
)

logger = logging.getLogger(__name__)


@router.get("/training/export")
async def export_snapshots(complete_only: bool = True):
    """
    Download the JSONL training file.
    complete_only=true (default): only records with outcomes (fine-tune ready).
    complete_only=false: all records including pending.
    """
    if not TRAINING_FILE.exists() or TRAINING_FILE.stat().st_size == 0:
        raise HTTPException(status_code=404, detail="No training snapshots saved yet.")

    if not complete_only:
        return FileResponse(
            path=str(TRAINING_FILE),
            media_type="application/jsonl",
            filename="kill_chain_snapshots.jsonl",
            headers={"Content-Disposition": "attachment; filename=kill_chain_snapshots.jsonl"},
        )

    complete_lines = []
    with TRAINING_FILE.open("r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("metadata", {}).get("outcome") is not None:
                    complete_lines.append(line)
            except Exception:
                pass

    if not complete_lines:
        raise HTTPException(
            status_code=404,
            detail="No complete records yet. Record outcomes via POST /training/outcome first.",
        )

    ensure_dir()
    export_path = TRAINING_FILE.parent / "kill_chain_snapshots_complete.jsonl"
    with export_path.open("w") as f:
        f.write("\n".join(complete_lines) + "\n")

    return FileResponse(
        path=str(export_path),
        media_type="application/jsonl",
        filename="kill_chain_snapshots_complete.jsonl",
        headers={"Content-Disposition": "attachment; filename=kill_chain_snapshots_complete.jsonl"},
    )


@router.get("/training/status")
async def training_status():
    """Snapshot counts, pending outcomes, fine-tune readiness."""
    total = count_records()
    complete = count_complete()
    pending = load_pending()
    now = datetime.now(timezone.utc)

    overdue_count = sum(
        1 for meta in pending.values()
        if datetime.fromisoformat(meta.get("outcome_due", now.isoformat())) <= now
    )

    last_ts: Optional[str] = None
    if TRAINING_FILE.exists() and total > 0:
        with TRAINING_FILE.open("r") as f:
            lines = [l.strip() for l in f if l.strip()]
        if lines:
            try:
                last_ts = json.loads(lines[-1]).get("metadata", {}).get("captured_at")
            except Exception:
                pass

    return {
        "total_records": total,
        "complete_records": complete,
        "pending_outcome_count": len(pending),
        "overdue_outcome_count": overdue_count,
        "export_path": str(TRAINING_FILE),
        "last_captured_at": last_ts,
        "outcome_window_days": OUTCOME_WINDOW,
        "ready_for_finetune": complete >= 50,
        "finetune_progress": f"{complete}/50" if complete < 50 else f"{complete} (ready)",
    }
