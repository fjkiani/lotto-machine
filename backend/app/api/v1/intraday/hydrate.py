"""Live hydration of intraday snapshot (Stockgrid walls + yfinance SPY)."""
import logging
import time
from datetime import datetime

from . import common

logger = logging.getLogger(__name__)


def hydrate_with_live_data(snapshot: dict) -> dict:
    """
    Hydrate snapshot with live SPY data, Stockgrid option walls, and derived thesis fields
    so Live Session (/live) is 100% coherent with Today's Brief and Signal Chain.
    """
    now_ts = time.time()
    cached = common._HYDRATED_CACHE.get("data")
    if cached and (now_ts - common._HYDRATED_CACHE.get("ts", 0.0)) < common._CACHE_TTL_SEC:
        merged = {**cached, **{k: v for k, v in snapshot.items() if v not in (None, 0, "", "unknown")}}
        if merged.get("spy_price", 0) > 0 and merged.get("spy_call_wall", 0) > 0:
            return merged

    spy_price = float(snapshot.get("spy_price") or 0)
    spy_call_wall = float(snapshot.get("spy_call_wall") or 0)
    spy_put_wall = float(snapshot.get("spy_put_wall") or 0)
    spy_poc = float(snapshot.get("spy_poc") or 0)

    # Fetch live option walls from StockgridClient when missing/zero
    if spy_call_wall == 0 or spy_put_wall == 0:
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            client = StockgridClient(cache_ttl=300)
            walls = client.get_option_walls_today("SPY")
            if walls:
                spy_call_wall = float(walls.call_wall or spy_call_wall or 0)
                spy_put_wall = float(walls.put_wall or spy_put_wall or 0)
                spy_poc = float(walls.poc or spy_poc or 0)
                snapshot["_live_walls_source"] = "stockgrid"
        except Exception as e:
            logger.warning(f"StockgridClient wall fetch failed during hydration: {e}")

    # Fetch live SPY price + volume ratio from yfinance when missing/zero
    vol_ratio = float(snapshot.get("volume_ratio") or 0)
    if spy_price == 0 or vol_ratio == 0:
        try:
            import yfinance as yf
            ticker = yf.Ticker("SPY")
            hist = ticker.history(period="5d", interval="1d")
            if hist is not None and not hist.empty:
                if spy_price == 0:
                    spy_price = round(float(hist["Close"].iloc[-1]), 2)
                    snapshot["_live_price_source"] = "yfinance"
                if vol_ratio == 0 and len(hist) >= 2:
                    avg_vol = float(hist["Volume"].iloc[:-1].mean() or 0)
                    last_vol = float(hist["Volume"].iloc[-1] or 0)
                    vol_ratio = round(last_vol / avg_vol, 2) if avg_vol > 0 else 1.0
        except Exception as e:
            logger.warning(f"yfinance SPY fetch failed during hydration: {e}")

    # Guard against inverted walls (put_wall > call_wall) from stale/ITM snapshots
    if spy_call_wall > 0 and spy_put_wall > 0 and spy_put_wall > spy_call_wall:
        logger.warning(
            "hydrate_with_live_data: inverted walls detected (call=%s, put=%s) — re-fetching live walls",
            spy_call_wall,
            spy_put_wall,
        )
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            walls = StockgridClient(cache_ttl=300).get_option_walls_today("SPY")
            if walls and walls.call_wall >= walls.put_wall:
                spy_call_wall = float(walls.call_wall or 0)
                spy_put_wall = float(walls.put_wall or 0)
                spy_poc = float(walls.poc or spy_poc or 0)
            else:
                spy_call_wall, spy_put_wall = max(spy_call_wall, spy_put_wall), min(spy_call_wall, spy_put_wall)
        except Exception:
            spy_call_wall, spy_put_wall = max(spy_call_wall, spy_put_wall), min(spy_call_wall, spy_put_wall)

    snapshot["spy_price"] = spy_price
    snapshot["spy_call_wall"] = spy_call_wall
    snapshot["spy_put_wall"] = spy_put_wall
    snapshot["spy_poc"] = spy_poc
    snapshot["volume_ratio"] = vol_ratio if vol_ratio > 0 else 1.0

    vol_char = snapshot.get("volume_character")
    if not vol_char or vol_char == "unknown":
        if snapshot["volume_ratio"] >= 1.25:
            vol_char = "elevated"
        elif snapshot["volume_ratio"] <= 0.75:
            vol_char = "light"
        else:
            vol_char = "normal"
    snapshot["volume_character"] = vol_char

    # Derive coherent wall_status + thesis validity using [put_wall, call_wall] range
    # (Matches IntradayGuardian.check: normal trading is put_wall <= spy_price <= call_wall;
    #  thesis breaks ONLY when put_wall support breaks, NOT merely because SPY is below overhead call_wall!)
    if spy_price > 0 and spy_put_wall > 0:
        put_diff = round(spy_price - spy_put_wall, 2)
        call_diff = round(spy_call_wall - spy_price, 2) if spy_call_wall > 0 else 0.0
        if put_diff < -0.5:
            wall_status = "breached"
            spy_vs_wall = f"${abs(put_diff):.2f} below ${spy_put_wall:.0f} put wall"
            if not snapshot.get("thesis_invalidation_reason") or snapshot.get("wall_status") in (None, "", "unknown"):
                snapshot["thesis_valid"] = False
                snapshot["thesis_invalidation_reason"] = (
                    f"SPY at ${spy_price:.2f} — broke ${spy_put_wall:.0f} put wall support by ${abs(put_diff):.2f}"
                )
        elif abs(put_diff) <= 0.5:
            wall_status = "testing"
            spy_vs_wall = f"Testing ${spy_put_wall:.0f} put support"
        elif spy_call_wall > 0 and spy_price > spy_call_wall + 0.5:
            wall_status = "breakout"
            spy_vs_wall = f"+${abs(call_diff):.2f} above ${spy_call_wall:.0f} call wall"
        elif spy_call_wall > 0 and abs(call_diff) <= 0.5:
            wall_status = "testing_call_wall"
            spy_vs_wall = f"Testing ${spy_call_wall:.0f} call wall"
        else:
            wall_status = "defended"
            if spy_call_wall > 0:
                spy_vs_wall = f"In range: +${put_diff:.2f} above ${spy_put_wall:.0f} put / -${call_diff:.2f} below ${spy_call_wall:.0f} call"
            else:
                spy_vs_wall = f"+${put_diff:.2f} above ${spy_put_wall:.0f} put wall"
        if snapshot.get("wall_status") in (None, "", "unknown"):
            snapshot["wall_status"] = wall_status
        if snapshot.get("spy_vs_wall") in (None, "", "unknown"):
            snapshot["spy_vs_wall"] = spy_vs_wall
    elif spy_price > 0 and spy_call_wall > 0:
        diff = round(spy_call_wall - spy_price, 2)
        wall_status = "defended" if diff >= 0 else "breakout"
        spy_vs_wall = (
            f"-${diff:.2f} below ${spy_call_wall:.0f} call wall"
            if diff >= 0
            else f"+${abs(diff):.2f} above ${spy_call_wall:.0f} call wall"
        )
        if snapshot.get("wall_status") in (None, "", "unknown"):
            snapshot["wall_status"] = wall_status
        if snapshot.get("spy_vs_wall") in (None, "", "unknown"):
            snapshot["spy_vs_wall"] = spy_vs_wall
    else:
        snapshot.setdefault("wall_status", "monitoring")
        snapshot.setdefault("spy_vs_wall", "Awaiting wall feed")

    snapshot.setdefault("timestamp", datetime.utcnow().isoformat() + "Z")
    snapshot.setdefault("last_check", datetime.now().strftime("%I:%M:%S %p"))
    snapshot.setdefault("thesis_valid", True)
    snapshot.setdefault("thesis_invalidation_reason", None)
    snapshot.setdefault("wall_break_time", None)
    snapshot.setdefault("circuit_breaker_active", False)
    snapshot.setdefault("circuit_breaker_reason", None)
    snapshot.setdefault("consecutive_losses_today", 0)
    snapshot.setdefault("signals_active", 3 if snapshot.get("thesis_valid") else 0)
    snapshot.setdefault("signals_invalidated", 0 if snapshot.get("thesis_valid") else 2)
    snapshot.setdefault("morning_verdict", "CAUTION" if not snapshot.get("thesis_valid") else "WATCH")
    snapshot.pop("error", None)

    common._HYDRATED_CACHE["ts"] = now_ts
    common._HYDRATED_CACHE["data"] = dict(snapshot)
    return snapshot
