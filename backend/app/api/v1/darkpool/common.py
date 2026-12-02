"""Shared Stockgrid client + price helpers for darkpool routes."""
from __future__ import annotations

import logging

import requests
from fastapi import HTTPException

logger = logging.getLogger(__name__)

_stockgrid = None


def get_stockgrid():
    """Get or create StockgridClient singleton."""
    global _stockgrid
    if _stockgrid is None:
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            _stockgrid = StockgridClient(cache_ttl=300)
        except ImportError as e:
            raise HTTPException(
                status_code=503,
                detail=f"StockgridClient import failed: {e}",
            )
    return _stockgrid


def get_current_price(symbol: str) -> float:
    """Get current price via yfinance. Raises 503 if unavailable."""
    try:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        hist = ticker.history(period="1d", interval="1m")
        if hist.empty:
            hist = ticker.history(period="5d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(
            f"yfinance price path failed for {symbol}, falling back to Yahoo chart API: {e}"
        )

    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol.upper()}?interval=1m&range=1d"
        resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        payload = resp.json()
        result = payload.get("chart", {}).get("result", [])
        if not result:
            raise ValueError("No chart result")
        meta = result[0].get("meta", {})
        price = meta.get("regularMarketPrice")
        if price is None:
            raise ValueError("No regularMarketPrice in chart meta")
        return float(price)
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"Failed to fetch price for {symbol}: {e}",
        )
