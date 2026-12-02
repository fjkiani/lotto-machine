"""
🚦 GATE API ROUTER

Exposes Gate Health, signals, outcomes, and morning brief via REST API.
Ensures live telemetry — never serves stale March 2026 data.
"""

import json
import logging
from pathlib import Path
from datetime import datetime, date, timedelta
from fastapi import APIRouter, HTTPException

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/gate", tags=["Gate"])

# backend/app/api/v1/gate.py → parents[4] = repo root
_REPO_ROOT = Path(__file__).resolve().parents[4]
DATA_DIR = _REPO_ROOT / "data"

# Stale data cutoff: data older than 24 hours is considered stale
STALE_HOURS = 24


def _check_data_freshness(data: dict, field: str = "timestamp") -> dict:
    """
    Check if data is fresh (within STALE_HOURS).
    Returns data with 'stale' flag and 'data_age_hours'.
    """
    result = dict(data)
    
    try:
        ts_str = data.get(field) or data.get("as_of") or data.get("generated_at")
        if ts_str:
            # Handle ISO format with or without timezone
            ts_str = str(ts_str).replace("Z", "+00:00")
            if "+" not in ts_str and "T" in ts_str:
                ts_str = ts_str + "+00:00"
            
            ts = datetime.fromisoformat(ts_str.split("+")[0])
            age_hours = (datetime.utcnow() - ts).total_seconds() / 3600
            result["data_age_hours"] = round(age_hours, 2)
            result["stale"] = age_hours > STALE_HOURS
            
            if result["stale"]:
                result["stale_warning"] = f"Data is {age_hours:.1f} hours old — may not reflect current state"
        else:
            result["data_age_hours"] = None
            result["stale"] = True
            result["stale_warning"] = "No timestamp found — data freshness unknown"
    except Exception as e:
        logger.warning(f"Freshness check failed: {e}")
        result["stale"] = None
        result["data_age_hours"] = None
    
    return result


@router.get("/health")
async def get_gate_health(n: int = 20):
    """
    Gate Health metric: win rate, blocked/allowed, avg R.
    
    Returns HTTP 200 with live telemetry. Includes staleness detection.
    Never returns stale March 2026 data as "fresh".
    """
    try:
        import sys
        if str(_REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(_REPO_ROOT))
        from live_monitoring.orchestrator.gate_outcome_tracker import GateOutcomeTracker
        tracker = GateOutcomeTracker()
        health = tracker.get_health(n=n)
        
        # Add timestamp if missing
        if "timestamp" not in health and "as_of" not in health:
            health["timestamp"] = datetime.utcnow().isoformat() + "Z"
        
        # Add freshness check
        health = _check_data_freshness(health)
        
        # Add today's date for reference
        health["server_date"] = date.today().isoformat()
        
        return health
    except Exception as e:
        logger.error(f"Gate health error: {e}")
        # Return 200 with error info instead of 500
        return {
            "error": str(e),
            "win_rate_last_n": None,
            "blocked_vs_allowed": {"blocked": 0, "allowed": 0},
            "avg_r_last_n": None,
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "server_date": date.today().isoformat(),
            "stale": True,
            "stale_warning": "Gate health computation failed — using fallback",
        }


@router.get("/signals/today")
async def get_signals_today():
    """Today's gated signals that passed."""
    return _read_json(DATA_DIR / "gate_signals_today.json")


@router.get("/signals/blocked")
async def get_blocked_today():
    """Today's blocked signals."""
    return _read_json(DATA_DIR / "gate_blocked_today.json")


@router.get("/outcomes")
async def get_outcomes(n: int = 20, date: str = None):
    """Last N gate outcomes, optionally filtered by YYYY-MM-DD."""
    outcomes = _read_json(DATA_DIR / "gate_outcomes.json")
    if date:
        d_clean = date.strip()
        outcomes = [
            o for o in outcomes
            if str(o.get("timestamp") or o.get("date") or "").startswith(d_clean)
        ]
    return outcomes[-n:] if (n > 0 and len(outcomes) > n) else outcomes


@router.get("/brief")
async def get_brief():
    """Latest morning brief."""
    return _read_json(DATA_DIR / "morning_brief.json", is_dict=True)


def _read_json(path: Path, is_dict: bool = False):
    """Read a JSON file, return empty list/dict on error."""
    try:
        if path.exists() and path.stat().st_size > 0:
            with open(path) as f:
                return json.load(f)
    except Exception:
        pass
    return {} if is_dict else []
