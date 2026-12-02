"""Training snapshot storage paths + JSONL / pending-index helpers."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

_IS_RENDER = bool(os.getenv("RENDER"))
_BASE_DIR = (
    Path("/mnt/shared-workspace/training")
    if _IS_RENDER
    else Path("./data/training")
)
_DEFAULT_JSONL = _BASE_DIR / "kill_chain_snapshots.jsonl"
_PENDING_DB = _BASE_DIR / "pending_outcomes.json"

TRAINING_FILE = Path(os.getenv("TRAINING_JSONL_PATH", str(_DEFAULT_JSONL)))
OUTCOME_WINDOW = int(os.getenv("OUTCOME_WINDOW_DAYS", "3"))


def ensure_dir() -> None:
    TRAINING_FILE.parent.mkdir(parents=True, exist_ok=True)
    _PENDING_DB.parent.mkdir(parents=True, exist_ok=True)


def make_snapshot_id(captured_at: str, label: str) -> str:
    """Stable 12-char ID from timestamp + label."""
    import hashlib

    raw = f"{captured_at}:{label}"
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def load_pending() -> Dict[str, Any]:
    """Load pending outcomes index {snapshot_id: {captured_at, label, ...}}."""
    if not _PENDING_DB.exists():
        return {}
    try:
        with _PENDING_DB.open("r") as f:
            return json.load(f)
    except Exception:
        return {}


def save_pending(pending: Dict[str, Any]) -> None:
    with _PENDING_DB.open("w") as f:
        json.dump(pending, f, indent=2, default=str)


def count_records() -> int:
    if not TRAINING_FILE.exists():
        return 0
    with TRAINING_FILE.open("r") as f:
        return sum(1 for line in f if line.strip())


def count_complete() -> int:
    """Records that have an outcome recorded (usable for fine-tuning)."""
    if not TRAINING_FILE.exists():
        return 0
    count = 0
    with TRAINING_FILE.open("r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("metadata", {}).get("outcome") is not None:
                    count += 1
            except Exception:
                pass
    return count
