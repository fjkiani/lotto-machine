"""
📊 Financial Modeling Prep (FMP) Client — Analyst Consensus + Valuation
=========================================================================
FMP provides institutional-grade analyst data:
- Price targets from 20+ brokerages
- Consensus grades (buy/hold/sell)
- Earnings surprises
- Shares float

Uses /stable/* endpoints which are more reliable than legacy endpoints.
Fail-closed on 402/403/429 (quota/auth issues).

API Key: FMP_API_KEY environment variable
Rate Limit: 300/min on starter plan

Author: Wave 2 Multi-API Edge (Nov 2026)
"""
from __future__ import annotations

import os
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from live_monitoring.enrichment.apis._http import get_session

logger = logging.getLogger(__name__)


@dataclass
class FMPSummary:
    """Structured summary from FMP endpoints."""
    symbol: str
    price: Optional[float] = None
    target_consensus: Optional[float] = None
    upside_pct: Optional[float] = None
    buy_count: int = 0
    hold_count: int = 0
    sell_count: int = 0
    consensus: str = "NEUTRAL"
    latest_eps_beat: Optional[bool] = None
    free_float_pct: Optional[float] = None
    float_shares: Optional[int] = None
    source: str = "fmp"
    http_status: int = 0


class FMPClient:
    """
    Financial Modeling Prep API client for analyst intelligence.
    Uses /stable/* endpoints for reliability.
    """

    BASE = "https://financialmodelingprep.com/stable"
    _cooldown_until: float = 0.0

    def __init__(self, api_key: Optional[str] = None, timeout: int = 10):
        self.api_key = api_key or os.environ.get("FMP_API_KEY", "")
        self._timeout = timeout
        if not self.api_key:
            logger.warning("FMP_API_KEY not set — FMP calls will fail")
        self.last_meta: Dict[str, Any] = {}

    def _get(self, path: str, params: Dict[str, Any] = None) -> Optional[Any]:
        """Make authenticated GET request. Returns None on failure."""
        import time
        if time.time() < FMPClient._cooldown_until:
            self.last_meta = {"path": path, "http_status": 429, "source": "cooldown"}
            return None
        params = params or {}
        params["apikey"] = self.api_key
        url = f"{self.BASE}{path}"

        try:
            r = get_session().get(url, params=params, timeout=self._timeout)
            self.last_meta = {
                "path": path,
                "http_status": r.status_code,
                "source": "live",
            }
            if r.status_code in (402, 403, 429):
                FMPClient._cooldown_until = time.time() + 120.0
                logger.warning(f"FMP {path}: HTTP {r.status_code} (quota/auth — 120s cooldown)")
                return None
            if r.status_code != 200:
                logger.warning(f"FMP {path}: HTTP {r.status_code}")
                return None
            return r.json()
        except Exception as exc:
            logger.warning(f"FMP {path} failed: {exc}")
            self.last_meta = {"path": path, "http_status": 0, "source": "error"}
            return None

    def get_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        """GET /quote — current price + change."""
        data = self._get("/quote", {"symbol": symbol.upper()})
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else None

    def get_price_target_consensus(self, symbol: str) -> Optional[Dict[str, Any]]:
        """GET /price-target-consensus — analyst target consensus."""
        data = self._get("/price-target-consensus", {"symbol": symbol.upper()})
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else None

    def get_grades_consensus(self, symbol: str) -> Optional[Dict[str, Any]]:
        """GET /grades-consensus — buy/hold/sell ratings."""
        data = self._get("/grades-consensus", {"symbol": symbol.upper()})
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else None

    def get_earnings(self, symbol: str, limit: int = 4) -> Optional[List[Dict[str, Any]]]:
        """GET /earnings — recent earnings with surprise."""
        data = self._get("/earnings", {"symbol": symbol.upper(), "limit": limit})
        return data if isinstance(data, list) else None

    def get_shares_float(self, symbol: str) -> Optional[Dict[str, Any]]:
        """GET /shares-float — float shares data."""
        data = self._get("/shares-float", {"symbol": symbol.upper()})
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else None

    def get_key_metrics_ttm(self, symbol: str) -> Optional[Dict[str, Any]]:
        """GET /key-metrics-ttm — trailing twelve month metrics."""
        data = self._get("/key-metrics-ttm", {"symbol": symbol.upper()})
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else None

    def get_summary(self, symbol: str) -> FMPSummary:
        """
        Combined summary from multiple endpoints.
        Returns structured FMPSummary with all available fields.
        Fail-closed: missing data = None, never invented.
        """
        sym = symbol.upper()
        summary = FMPSummary(symbol=sym)

        quote = self.get_quote(sym)
        if quote:
            summary.price = float(quote.get("price") or 0) or None
            summary.http_status = self.last_meta.get("http_status", 0)

        pt = self.get_price_target_consensus(sym)
        if pt:
            summary.target_consensus = float(pt.get("targetConsensus") or 0) or None
            if summary.price and summary.target_consensus and summary.price > 0:
                summary.upside_pct = round(
                    ((summary.target_consensus - summary.price) / summary.price) * 100, 2
                )

        grades = self.get_grades_consensus(sym)
        if grades:
            summary.buy_count = int(grades.get("buy") or grades.get("strongBuy") or 0)
            summary.buy_count += int(grades.get("strongBuy") or 0)
            summary.hold_count = int(grades.get("hold") or 0)
            summary.sell_count = int(grades.get("sell") or grades.get("strongSell") or 0)
            summary.sell_count += int(grades.get("strongSell") or 0)

            total = summary.buy_count + summary.hold_count + summary.sell_count
            if total > 0:
                if summary.buy_count > summary.hold_count + summary.sell_count:
                    summary.consensus = "BUY"
                elif summary.sell_count > summary.buy_count + summary.hold_count:
                    summary.consensus = "SELL"
                else:
                    summary.consensus = "HOLD"

        earnings = self.get_earnings(sym, limit=1)
        if earnings and earnings:
            latest = earnings[0]
            actual_eps = latest.get("actualEarningsResult") or latest.get("epsActual")
            est_eps = latest.get("estimatedEarnings") or latest.get("epsEstimated")
            if actual_eps is not None and est_eps is not None:
                summary.latest_eps_beat = float(actual_eps) > float(est_eps)

        float_data = self.get_shares_float(sym)
        if float_data:
            float_shares = float_data.get("floatShares") or float_data.get("freeFloat")
            outstanding = float_data.get("outstandingShares")
            if float_shares:
                summary.float_shares = int(float_shares)
                if outstanding and float(outstanding) > 0:
                    summary.free_float_pct = round(
                        (float(float_shares) / float(outstanding)) * 100, 2
                    )

        return summary

    def get_valuation_signal(self, symbol: str, direction: str = "LONG") -> Dict[str, Any]:
        """
        Return valuation-based confidence adjustment.
        
        LONG: +4 conf when upside_pct >= 10% & buy_count > hold + sell
        SHORT: +4 conf when upside_pct <= -5%
        """
        summary = self.get_summary(symbol)
        signal = {
            "symbol": symbol,
            "direction": direction.upper(),
            "adjustment": 0,
            "reason": [],
            "summary": {
                "price": summary.price,
                "target_consensus": summary.target_consensus,
                "upside_pct": summary.upside_pct,
                "consensus": summary.consensus,
                "buy_count": summary.buy_count,
                "hold_count": summary.hold_count,
                "sell_count": summary.sell_count,
            },
            "http_status": summary.http_status,
        }

        if direction.upper() == "LONG":
            if summary.upside_pct is not None and summary.upside_pct >= 10:
                if summary.buy_count > summary.hold_count + summary.sell_count:
                    signal["adjustment"] = 4
                    signal["reason"].append(
                        f"FMP: +{summary.upside_pct:.1f}% upside + {summary.buy_count} buys > "
                        f"{summary.hold_count + summary.sell_count} hold+sell → +4 conf"
                    )
        elif direction.upper() == "SHORT":
            if summary.upside_pct is not None and summary.upside_pct <= -5:
                signal["adjustment"] = 4
                signal["reason"].append(
                    f"FMP: {summary.upside_pct:.1f}% downside → +4 SHORT conf"
                )

        return signal


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    client = FMPClient()

    for sym in ["SPY", "AAPL", "TSLA"]:
        print(f"\n=== {sym} ===")
        summary = client.get_summary(sym)
        print(f"  Price: ${summary.price}")
        print(f"  Target: ${summary.target_consensus} ({summary.upside_pct:+.1f}%)" if summary.target_consensus else "  Target: N/A")
        print(f"  Consensus: {summary.consensus} (B:{summary.buy_count} H:{summary.hold_count} S:{summary.sell_count})")
        print(f"  EPS Beat: {summary.latest_eps_beat}")
        print(f"  Float: {summary.float_shares:,} ({summary.free_float_pct}%)" if summary.float_shares else "  Float: N/A")
