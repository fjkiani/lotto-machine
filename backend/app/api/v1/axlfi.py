"""
🐺 AXLFI Intelligence Router
Exposes StockgridClient methods as API endpoints.
Pro-gated wrappers fail-closed (None → 404/503). Never invents data.
"""
import logging
from typing import Any, Callable, Optional
from fastapi import APIRouter, Query, HTTPException
from datetime import datetime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/axlfi", tags=["axlfi"])

# Lazy singleton
_client = None


def _get_client():
    global _client
    if _client is None:
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        _client = StockgridClient(cache_ttl=300)
    return _client


def _require_data(data: Any, unavailable_detail: str, *, pro: bool = False):
    """Graceful None → 404 (Pro paywall / missing) or 503 (transient unavailable)."""
    if data is not None:
        return data
    client = _get_client()
    meta = getattr(client, "last_fetch_meta", {}) or {}
    if pro or meta.get("paywall") or meta.get("http_status") == 403:
        raise HTTPException(404, unavailable_detail)
    raise HTTPException(503, unavailable_detail)


def _safe_call(fn: Callable, label: str):
    try:
        return fn()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{label} error: {e}")
        raise HTTPException(500, str(e))


def _extract_rows(payload: Any, *keys: str) -> list:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in keys:
        rows = payload.get(key)
        if isinstance(rows, list):
            return rows
    return []


# ── Dashboard Master Feed ────────────────────────────────────────────────

@router.get("/dashboard")
async def get_dashboard():
    """588KB master feed: index_returns, movers, signal_symbols, spy_history, strategy_metrics, tactical_allocation."""
    def _run():
        data = _get_client().get_dashboard()
        return _require_data(data, "AXLFI dashboard unavailable")
    return _safe_call(_run, "Dashboard")


@router.get("/signals")
async def get_signals():
    """Active AXLFI signal symbols — bullish/bearish dark pool accumulation alerts."""
    def _run():
        signals = _get_client().get_signal_symbols()
        return {"signals": signals, "count": len(signals), "as_of": datetime.now().isoformat()}
    return _safe_call(_run, "Signals")


@router.get("/regime")
async def get_regime():
    """
    Market regime / VIX climax tier (Tier 1-4).
    
    Returns clean regime data with VIX level and tier classification.
    Falls back to computed regime if Stockgrid unavailable.
    """
    def _run():
        client = _get_client()
        regime = client.get_volatility_regime()
        
        # If Stockgrid returns None, compute from VIX
        if regime is None:
            try:
                import yfinance as yf
                vix_data = yf.Ticker("^VIX").history(period="1d")
                if not vix_data.empty:
                    vix_level = float(vix_data["Close"].iloc[-1])
                    # Compute tier from VIX level
                    if vix_level < 15:
                        tier = 1
                        label = "LOW_VOL"
                    elif vix_level < 20:
                        tier = 2
                        label = "NORMAL"
                    elif vix_level < 28:
                        tier = 3
                        label = "ELEVATED"
                    else:
                        tier = 4
                        label = "HIGH_VOL"
                    
                    return {
                        "regime": {
                            "tier": tier,
                            "label": label,
                            "vix_level": round(vix_level, 2),
                            "source": "yfinance_fallback",
                        },
                        "as_of": datetime.now().isoformat(),
                    }
            except Exception as vix_e:
                logger.warning(f"VIX fallback failed: {vix_e}")
        
        # Return Stockgrid regime if available
        if regime is not None:
            # Normalize regime to dict if it's a string
            if isinstance(regime, str):
                regime = {"tier": regime, "label": regime, "source": "stockgrid"}
            elif isinstance(regime, dict) and "source" not in regime:
                regime["source"] = "stockgrid"
            
            return {"regime": regime, "as_of": datetime.now().isoformat()}
        
        # Last resort: return unknown
        return {
            "regime": {"tier": 0, "label": "UNKNOWN", "source": "unavailable"},
            "as_of": datetime.now().isoformat(),
        }
    
    return _safe_call(_run, "Regime")


@router.get("/movers")
async def get_movers():
    """Today's market movers: sector leaders, price gainers/losers, volume spikes."""
    def _run():
        data = _get_client().get_movers()
        return _require_data(data, "AXLFI movers unavailable")
    return _safe_call(_run, "Movers")


# ── Option Walls ─────────────────────────────────────────────────────────

@router.get("/option-walls/{symbol}")
async def get_option_walls(symbol: str):
    """Full option wall data for any ticker supported by AXLFI v2 walls."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_option_walls(symbol)
        return _require_data(data, f"Option walls unavailable for {symbol}")

    return _safe_call(_run, "Option walls")


@router.get("/option-walls/{symbol}/today")
async def get_option_walls_today(symbol: str):
    """Today's call wall, put wall, and POC for a symbol."""
    symbol = symbol.upper()

    def _run():
        wall = _get_client().get_option_walls_today(symbol)
        if not wall:
            raise HTTPException(503, f"Today's walls unavailable for {symbol}")
        return {
            "symbol": symbol,
            "date": wall.date,
            "call_wall": wall.call_wall,
            "call_wall_2": wall.call_wall_2,
            "call_wall_3": wall.call_wall_3,
            "put_wall": wall.put_wall,
            "put_wall_2": wall.put_wall_2,
            "put_wall_3": wall.put_wall_3,
            "poc": wall.poc,
        }

    return _safe_call(_run, "Option walls today")


# ── Market Snapshot ──────────────────────────────────────────────────────

@router.get("/snapshot")
async def get_snapshot():
    """Quick SPY/QQQ/IWM prices without yfinance latency."""
    def _run():
        data = _get_client().get_market_snapshot()
        return _require_data(data, "Market snapshot unavailable")
    return _safe_call(_run, "Snapshot")


# ── Clusters ─────────────────────────────────────────────────────────────

@router.get("/clusters")
async def get_clusters(universe: str = Query("sp500")):
    """Stock cluster universe with 1d/2d/5d/10d/20d forward returns."""
    def _run():
        data = _get_client().get_clusters()
        data = _require_data(data, "Cluster data unavailable")
        subset = data.get(universe, {}) if isinstance(data, dict) else data
        items = subset.get("data", []) if isinstance(subset, dict) else subset
        return {
            "universe": universe,
            "count": len(items) if isinstance(items, list) else 0,
            "data": items,
            "as_of": datetime.now().isoformat(),
        }
    return _safe_call(_run, "Clusters")


@router.get("/clusters/scan")
async def get_clusters_scan():
    """PUBLIC — live cluster scan table + regime stats."""
    def _run():
        data = _get_client().get_clusters_scan()
        return _require_data(data, "Cluster scan unavailable")
    return _safe_call(_run, "Clusters scan")


# ── Symbol Info ──────────────────────────────────────────────────────────

@router.get("/info/{symbol}")
async def get_info(symbol: str):
    """Ticker metadata: price, 52W range, sector, industry, volatility."""
    def _run():
        data = _get_client().get_symbol_info(symbol.upper())
        return _require_data(data, f"Symbol info unavailable for {symbol}")
    return _safe_call(_run, "Symbol info")


# ── Ticker Detail ────────────────────────────────────────────────────────

@router.get("/detail/{symbol}")
async def get_detail(symbol: str, window: int = Query(30, ge=5, le=252)):
    """Full dark pool + short volume history for a ticker."""
    def _run():
        data = _get_client().get_ticker_detail_raw(symbol.upper(), window=window)
        return _require_data(data, f"Detail unavailable for {symbol}", pro=True)
    return _safe_call(_run, "Detail")


# ── Earnings Kill Chain ──────────────────────────────────────────────────

@router.get("/earnings-intel")
async def get_earnings_intel(tickers: str = Query(..., description="Comma-separated tickers")):
    """Combined DP + option walls + signals intelligence for earnings targets."""
    def _run():
        ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
        if not ticker_list:
            raise HTTPException(400, "No tickers provided")
        if len(ticker_list) > 10:
            raise HTTPException(400, "Max 10 tickers per request")
        return _get_client().get_earnings_intel(ticker_list)
    return _safe_call(_run, "Earnings intel")


# ── Short Interest (PUBLIC) ──────────────────────────────────────────────

@router.get("/short-interest/leaderboard")
async def short_interest_leaderboard(limit: int = Query(50, ge=1, le=200)):
    """PUBLIC — short-interest leaderboard."""
    def _run():
        data = _get_client().get_short_interest_leaderboard()
        data = _require_data(data, "Short-interest leaderboard unavailable")
        rows = _extract_rows(data, "data", "rows", "leaderboard", "tickers")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "data": rows[:limit],
                "as_of": datetime.now().isoformat(),
                "raw_keys": list(data.keys()) if isinstance(data, dict) else None,
            }
        return data
    return _safe_call(_run, "SI leaderboard")


@router.get("/short-interest/fails")
async def short_interest_fails(limit: int = Query(50, ge=1, le=200)):
    """PUBLIC — fails-to-deliver overview."""
    def _run():
        data = _get_client().get_short_interest_fails()
        data = _require_data(data, "Short-interest fails unavailable")
        rows = _extract_rows(data, "data", "rows", "fails", "tickers")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "data": rows[:limit],
                "as_of": datetime.now().isoformat(),
            }
        return data
    return _safe_call(_run, "SI fails")


@router.get("/short-interest/{symbol}")
async def short_interest_symbol(symbol: str):
    """PUBLIC — short-interest history for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_short_interest_ticker(symbol)
        return _require_data(data, f"Short interest unavailable for {symbol}")

    return _safe_call(_run, "SI ticker")


# ── Darkpool Sectors (PRO fail-closed) ───────────────────────────────────

@router.get("/darkpool-sectors")
async def darkpool_sectors():
    """Pro-gated sector dark-pool aggregate. Fail-closed on 403/paywall."""
    def _run():
        data = _get_client().get_darkpool_sectors()
        return _require_data(data, "Darkpool sectors unavailable (Pro)", pro=True)
    return _safe_call(_run, "Darkpool sectors")


# ── Insiders (PRO fail-closed) ───────────────────────────────────────────

@router.get("/insiders/overview")
async def insiders_overview():
    """Pro-gated insiders overview. Fail-closed on 403/paywall."""
    def _run():
        data = _get_client().get_insiders_overview()
        return _require_data(data, "Insiders overview unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders overview")


@router.get("/insiders/clusters")
async def insiders_clusters():
    """
    Pro — GET /insiders/clusters.
    Returns insider cluster buy signals. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_insiders_clusters()
        return _require_data(data, "Insiders clusters unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders clusters")


@router.get("/insiders/trades")
async def insiders_trades(limit: int = Query(50, ge=1, le=200)):
    """
    Pro — GET /insiders/trades.
    Returns recent insider trades. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_insiders_trades(limit=limit)
        return _require_data(data, "Insiders trades unavailable (Pro)", pro=True)
    return _safe_call(_run, "Insiders trades")


@router.get("/insiders/{symbol}")
async def insiders_symbol(symbol: str):
    """Pro-gated insiders for a ticker. Fail-closed on 403/paywall."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_insiders_ticker(symbol)
        return _require_data(data, f"Insiders unavailable for {symbol} (Pro)", pro=True)

    return _safe_call(_run, "Insiders ticker")


# ── Institutions (PUBLIC + PRO consensus) ────────────────────────────────

@router.get("/institutions/consensus")
async def institutions_consensus():
    """
    Pro — GET /institutions/consensus.
    Returns 13F consensus: bought vs sold tickers. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_institutions_consensus()
        return _require_data(data, "Institutions consensus unavailable (Pro)", pro=True)
    return _safe_call(_run, "Institutions consensus")


@router.get("/institutions/{symbol}")
async def institutions_symbol(symbol: str):
    """PUBLIC — institutions holdings/activity for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_institutions_ticker(symbol)
        return _require_data(data, f"Institutions data unavailable for {symbol}")

    return _safe_call(_run, "Institutions ticker")


# ── Congress (PUBLIC) ────────────────────────────────────────────────────

@router.get("/congress/trades")
async def congress_trades(limit: int = Query(100, ge=1, le=500)):
    """PUBLIC — recent congressional trades."""
    def _run():
        data = _get_client().get_congress_trades()
        data = _require_data(data, "Congress trades unavailable")
        rows = _extract_rows(data, "data", "trades", "rows")
        if rows:
            return {
                "count": min(limit, len(rows)),
                "trades": rows[:limit],
                "as_of": datetime.now().isoformat(),
            }
        return data
    return _safe_call(_run, "Congress trades")


@router.get("/congress/activity/{symbol}")
async def congress_activity_symbol(symbol: str):
    """PUBLIC — congress activity filtered for a symbol when possible."""
    symbol = symbol.upper()

    def _run():
        activity = _get_client().get_congress_activity()
        trades_payload = _get_client().get_congress_trades()
        trades = _extract_rows(trades_payload, "data", "trades", "rows")
        symbol_trades = [
            t for t in trades
            if isinstance(t, dict)
            and str(t.get("ticker") or t.get("symbol") or "").upper() == symbol
        ]
        if activity is None and not symbol_trades:
            raise HTTPException(503, f"Congress activity unavailable for {symbol}")
        return {
            "symbol": symbol,
            "activity": activity,
            "trades": symbol_trades,
            "count": len(symbol_trades),
            "as_of": datetime.now().isoformat(),
        }

    return _safe_call(_run, "Congress activity")


# ── Earnings (PUBLIC) ────────────────────────────────────────────────────

@router.get("/earnings/upcoming")
async def earnings_upcoming():
    """PUBLIC — upcoming earnings calendar."""
    def _run():
        data = _get_client().get_earnings_upcoming()
        return _require_data(data, "Upcoming earnings unavailable")
    return _safe_call(_run, "Earnings upcoming")


@router.get("/earnings/{symbol}")
async def earnings_symbol(symbol: str):
    """PUBLIC — earnings history / reaction stats for a ticker."""
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_earnings_ticker(symbol)
        return _require_data(data, f"Earnings data unavailable for {symbol}")

    return _safe_call(_run, "Earnings ticker")


# ── Themes / Sectors / Oil / Nowcast / Breadth (PUBLIC) ──────────────────

@router.get("/themes")
async def themes():
    """PUBLIC — thematic baskets."""
    def _run():
        data = _get_client().get_market_themes()
        return _require_data(data, "Themes unavailable")
    return _safe_call(_run, "Themes")


@router.get("/sectors")
async def sectors():
    """PUBLIC — sector performance list."""
    def _run():
        data = _get_client().get_market_sectors()
        return _require_data(data, "Sectors unavailable")
    return _safe_call(_run, "Sectors")


@router.get("/oil")
async def oil():
    """PUBLIC — oil overview + prices (best-effort merge)."""
    def _run():
        overview = _get_client().get_oil_overview()
        prices = _get_client().get_oil_prices()
        if overview is None and prices is None:
            raise HTTPException(503, "Oil data unavailable")
        return {
            "overview": overview,
            "prices": prices,
            "as_of": datetime.now().isoformat(),
        }
    return _safe_call(_run, "Oil")


@router.get("/nowcast/gdp")
async def nowcast_gdp():
    """PUBLIC — GDP nowcast."""
    def _run():
        data = _get_client().get_nowcast_gdp()
        return _require_data(data, "GDP nowcast unavailable")
    return _safe_call(_run, "Nowcast GDP")


@router.get("/breadth-signals")
async def breadth_signals():
    """PUBLIC — breadth signals (distinct from /market/breadth)."""
    def _run():
        data = _get_client().get_breadth_signals()
        return _require_data(data, "Breadth signals unavailable")
    return _safe_call(_run, "Breadth signals")


# ═══════════════════════════════════════════════════════════════════════════
# WAVE 2 — Pro Intelligence Endpoints (PR #29 + additions)
# ═══════════════════════════════════════════════════════════════════════════

@router.get("/regime/state")
async def regime_state():
    """
    Pro — GET /regime/state.
    Returns current regime tier (Tier 1-4), level, long flag, long_share_pct.
    403 → 404 (fail-closed, do not invent regime).
    """
    def _run():
        data = _get_client().get_regime_state()
        return _require_data(data, "Regime state unavailable (Pro)", pro=True)
    return _safe_call(_run, "Regime state")


@router.get("/themes/{book}")
async def themes_book(book: str):
    """
    Pro — GET /themes/{momentum|long|short}.
    Returns themed stock book. Other book names rejected.
    """
    name = (book or "").strip().lower()
    if name not in ("momentum", "long", "short"):
        raise HTTPException(400, f"Invalid theme book: {book}. Use momentum, long, or short.")

    def _run():
        data = _get_client().get_themes_book(name)
        return _require_data(data, f"Theme book '{name}' unavailable (Pro)", pro=True)
    return _safe_call(_run, f"Themes {name}")


@router.get("/leadership/leaders")
async def leadership_leaders():
    """
    Pro — GET /leadership/leaders.
    Returns market leadership screen. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_leadership_leaders()
        return _require_data(data, "Leadership leaders unavailable (Pro)", pro=True)
    return _safe_call(_run, "Leadership leaders")


@router.get("/backtester/metrics")
async def backtester_metrics():
    """
    Pro — GET /backtester/metrics.
    Returns backtester performance metrics. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_backtester_metrics()
        return _require_data(data, "Backtester metrics unavailable (Pro)", pro=True)
    return _safe_call(_run, "Backtester metrics")


@router.get("/backtester/holdings")
async def backtester_holdings():
    """
    Pro — GET /backtester/holdings.
    Returns backtester current holdings. 403 → 404 (fail-closed).
    """
    def _run():
        data = _get_client().get_backtester_holdings()
        return _require_data(data, "Backtester holdings unavailable (Pro)", pro=True)
    return _safe_call(_run, "Backtester holdings")


@router.get("/charts/{symbol}/fundamentals")
async def charts_fundamentals(symbol: str):
    """
    Pro — GET /charts/{symbol}/fundamentals.
    Returns ticker fundamentals (P/E, revenue, margins). 403 → 404 (fail-closed).
    """
    symbol = symbol.upper()

    def _run():
        data = _get_client().get_ticker_fundamentals(symbol)
        return _require_data(data, f"Fundamentals unavailable for {symbol} (Pro)", pro=True)
    return _safe_call(_run, f"Fundamentals {symbol}")
