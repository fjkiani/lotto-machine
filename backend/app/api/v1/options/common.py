"""CBOE session + chain fetch helpers for options routes."""
from __future__ import annotations

import logging
from typing import Dict

from fastapi import HTTPException

logger = logging.getLogger(__name__)

_session = None

CBOE_BASE = "https://cdn.cboe.com/api/global/delayed_quotes/options"

TICKER_MAP = {
    "SPX": "_SPX", "NDX": "_NDX", "RUT": "_RUT", "VIX": "_VIX",
    "SPY": "SPY", "QQQ": "QQQ", "IWM": "IWM", "AAPL": "AAPL",
    "TSLA": "TSLA", "NVDA": "NVDA", "AMZN": "AMZN", "MSFT": "MSFT",
    "META": "META", "GOOG": "GOOG", "AMD": "AMD",
}


class CBOEAccessDenied(Exception):
    """Raised when CBOE returns 403."""
    pass


def get_session():
    """Get or create a requests Session for CBOE API."""
    global _session
    if _session is None:
        import requests
        _session = requests.Session()
        _session.headers.update({
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
        })
    return _session


def fetch_cboe_chain(symbol: str) -> Dict:
    """Fetch raw options chain from CBOE. Raises CBOEAccessDenied on 403."""
    cboe_ticker = TICKER_MAP.get(symbol.upper(), symbol.upper())
    url = f"{CBOE_BASE}/{cboe_ticker}.json"
    session = get_session()

    try:
        r = session.get(url, timeout=15)
        if r.status_code == 403:
            logger.warning(f"CBOE returned 403 for {symbol}, will use yfinance fallback")
            raise CBOEAccessDenied(f"CBOE access denied for {symbol}")
        r.raise_for_status()
        return r.json()
    except CBOEAccessDenied:
        raise
    except Exception as e:
        if "403" in str(e):
            raise CBOEAccessDenied(f"CBOE access denied for {symbol}")
        logger.error(f"CBOE options chain fetch failed for {symbol}: {e}")
        raise HTTPException(
            status_code=502,
            detail=f"CBOE options API error for {symbol}: {e}",
        )
