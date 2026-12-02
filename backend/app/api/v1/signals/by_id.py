"""GET /signals/{signal_id} — lookup one row from the live aggregate feed."""
from typing import Optional

from fastapi import Depends, HTTPException, Path

from backend.app.core.dependencies import get_monitor_bridge
from backend.app.integrations.unified_monitor_bridge import MonitorBridge

from .aggregate import get_signals
from .router import router

# Segments already owned by static routes — refuse to shadow if registration order flips.
_RESERVED = frozenset(
    {
        "master",
        "history",
        "scorecard",
        "morning-brief",
        "divergence",
        "take-trade",
        "outcomes",
        "economic",
    }
)


@router.get("/signals/{signal_id}")
def get_signal_by_id(
    signal_id: str = Path(..., min_length=1, description="Signal id or slug"),
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
):
    """Return one signal from the canonical in-memory/aggregate feed.

    Matches `id` first, then `slug`. 404 when absent — no silent empty body.
    """
    sid = (signal_id or "").strip()
    if not sid or sid.lower() in _RESERVED:
        raise HTTPException(status_code=404, detail=f"Signal '{signal_id}' not found")

    # Pass concrete kwargs — FastAPI Query()/Depends defaults are not plain values
    # when get_signals is invoked as a Python function (would 500 on symbol.strip).
    payload = get_signals(
        master_only=False,
        symbol=None,
        signal_type=None,
        monitor_bridge=monitor_bridge,
    )
    signals = payload.get("signals") or []
    hit: Optional[dict] = None
    for sig in signals:
        if not isinstance(sig, dict):
            continue
        if str(sig.get("id") or "") == sid:
            hit = sig
            break
        if str(sig.get("slug") or "") == sid:
            hit = sig
            break

    if hit is None:
        raise HTTPException(status_code=404, detail=f"Signal '{signal_id}' not found")
    return hit
