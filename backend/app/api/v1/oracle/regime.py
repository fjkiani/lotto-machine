"""Oracle regime-edge / regime-check endpoints."""
import logging
from typing import Optional

from .router import router
from .models import RegimeCheckRequest

logger = logging.getLogger(__name__)

@router.get("/oracle/regime-edge")
async def oracle_regime_edge(
    symbols: Optional[str] = None,
    universe: Optional[str] = None,
    include_gemini_decision: bool = False,
):
    """Point-in-time high-VIX regime signals (Round-3 mechanical edges)."""
    from backend.app.signals.high_vix_regime_engine import (
        DEFAULT_SYMBOLS,
        evaluate_regime_edge,
        resolve_regime_edge_symbols,
    )

    uni = (universe or "").strip().lower()
    preset = (
        "all16",
        "all_16",
        "16",
        "all28",
        "all_28",
        "28",
        "untouched12",
        "untouched_12",
        "r7_12",
        "r7",
        "core8",
        "core",
        "8",
    )
    if uni in preset:
        sym_list, _ = resolve_regime_edge_symbols(universe=universe)
    else:
        default_csv = ",".join(DEFAULT_SYMBOLS)
        sym_list, _ = resolve_regime_edge_symbols(
            symbols=[s.strip().upper() for s in (symbols or default_csv).split(",") if s.strip()],
        )
    return evaluate_regime_edge(
        symbols=sym_list,
        include_gemini_decision=include_gemini_decision,
    )


@router.get("/oracle/regime-portfolio")
async def oracle_regime_portfolio():
    """Round-4 $100k 3-slot portfolio benchmarks (hydrated from artifacts/round4_summary.json)."""
    from backend.app.signals.high_vix_regime_engine import load_regime_portfolio_payload

    return load_regime_portfolio_payload()


@router.post("/oracle/regime-check")
async def oracle_regime_check(req: RegimeCheckRequest):
    """Vet a proposed trade against crash-short veto + triple-kill sizing."""
    from backend.app.signals.credit_cascade_monitor import compute_credit_cascade_telemetry
    from backend.app.signals.high_vix_regime_engine import vet_proposed_trade

    credit_telemetry = None
    try:
        credit_telemetry = compute_credit_cascade_telemetry(allow_network=True)
    except Exception as exc:
        logger.warning("regime-check credit telemetry unavailable: %s", exc)

    return vet_proposed_trade(
        symbol=req.symbol,
        proposed_action=req.proposed_action,
        kill_count=req.kill_count,
        include_gemini_decision=req.include_gemini_decision,
        credit_telemetry=credit_telemetry,
        enforce_c059_gate=req.enforce_c059_gate,
    )

