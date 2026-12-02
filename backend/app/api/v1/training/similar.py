"""GET /training/similar-setups."""
from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from typing import List

from .router import router
from .storage import TRAINING_FILE, ensure_dir


@router.get("/training/similar-setups")
async def similar_setups(regime: str = "", direction: str = "", days: int = 30):
    """
    Find complete training records matching regime + direction in the last N days.
    Returns win rate and avg P&L for the Signal Chain "similar setups" strip.

    Only returns results when count >= 3 (below 3 is noise).
    """
    ensure_dir()
    if not TRAINING_FILE.exists():
        return {"count": 0, "wins": 0, "losses": 0, "neutral": 0, "win_rate": None, "avg_pnl_pct": None}

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    wins = losses = neutral = 0
    pnl_values: List[float] = []

    with TRAINING_FILE.open("r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                meta = rec.get("metadata", {})

                if meta.get("outcome") is None:
                    continue

                captured_at = meta.get("captured_at", "")
                try:
                    rec_dt = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
                    if rec_dt < cutoff:
                        continue
                except Exception:
                    continue

                if regime:
                    rec_regime = meta.get("regime", "")
                    if regime not in rec_regime and rec_regime not in regime:
                        continue

                if direction:
                    rec_dir = meta.get("direction", "")
                    if rec_dir and rec_dir != direction:
                        continue

                outcome = meta.get("outcome")
                pnl = meta.get("pnl_pct")
                if outcome == "WIN":
                    wins += 1
                elif outcome == "LOSS":
                    losses += 1
                else:
                    neutral += 1
                if pnl is not None:
                    pnl_values.append(float(pnl))
            except Exception:
                continue

    count = wins + losses + neutral
    if count < 3:
        return {
            "count": count, "wins": wins, "losses": losses, "neutral": neutral,
            "win_rate": None, "avg_pnl_pct": None, "message": "insufficient data (need ≥3)",
        }

    win_rate = round(wins / count * 100, 1) if count > 0 else None
    avg_pnl = round(sum(pnl_values) / len(pnl_values), 3) if pnl_values else None

    return {
        "count": count,
        "wins": wins,
        "losses": losses,
        "neutral": neutral,
        "win_rate": win_rate,
        "avg_pnl_pct": avg_pnl,
        "days": days,
        "regime_filter": regime or "any",
        "direction_filter": direction or "any",
    }
