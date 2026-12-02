"""Alpaca regime execution + unified ledger endpoints."""
from typing import List, Optional

from .router import router
from .models import AlpacaExecuteRequest

@router.get("/trading/alpaca/status")
@router.get("/oracle/alpaca/status")
async def alpaca_trading_status():
    """Live Alpaca Paper/Live account, market clock, positions, open orders, and ledger health."""
    from backend.app.trading.alpaca_regime_executor import (
        ensure_regime_scheduler_started,
        get_alpaca_account_and_book,
        get_scheduler_status,
    )
    from core.utils.unified_ledger import get_unified_ledger_health

    ensure_regime_scheduler_started()
    return {
        "alpaca": get_alpaca_account_and_book(),
        "scheduler": get_scheduler_status(),
        "ledger": get_unified_ledger_health(),
    }


@router.get("/trading/alpaca/plan")
@router.get("/oracle/alpaca/plan")
async def alpaca_trading_plan(allow_h1_fallback: bool = True):
    """Build deterministic 28-ETF C059/H1 MOO entry + first_up exit plan against live Alpaca book."""
    from backend.app.trading.alpaca_regime_executor import build_daily_execution_plan

    return build_daily_execution_plan(allow_h1_fallback=allow_h1_fallback)


@router.post("/trading/alpaca/execute")
@router.post("/oracle/alpaca/execute")
async def alpaca_trading_execute(req: AlpacaExecuteRequest):
    """Execute (or dry-run validate) daily C059/H1 plan with idempotent client_order_id + Supabase audit."""
    from backend.app.trading.alpaca_regime_executor import execute_daily_plan

    return execute_daily_plan(
        dry_run=req.dry_run,
        allow_intraday_day_orders=req.allow_intraday_day_orders,
        symbols=req.symbols,
    )


@router.get("/trading/ledger/status")
@router.get("/oracle/ledger/status")
async def unified_ledger_status():
    """Verify live SQLite + Supabase row counts across all 10 signal & execution tables."""
    from core.utils.unified_ledger import get_unified_ledger_health

    return get_unified_ledger_health()

