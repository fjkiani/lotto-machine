"""
📈 Alpaca Intraday VWAP Client — Real-Time Price Intelligence
==============================================================
Alpaca provides institutional-grade intraday data:
- VWAP (Volume-Weighted Average Price) — key institutional reference
- Current price vs VWAP → premium/discount
- 5m/1h volume profile

Uses /v2/stocks/snapshots endpoint which includes prevDayVwap.
Live data requires Paper or Live API credentials.

API Keys: ALPACA_API_KEY + ALPACA_SECRET_KEY
Base URL: https://data.alpaca.markets (overridable via ALPACA_BASE_URL)

Confidence Rules:
- LONG at VWAP discount (price < VWAP): +5 conf
- LONG at VWAP premium (price > VWAP): -4 conf
- SHORT at VWAP premium: +5 conf
- SHORT at VWAP discount: -4 conf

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
class VWAPSnapshot:
    """Structured VWAP snapshot from Alpaca."""
    symbol: str
    price: float
    vwap: float
    premium_pct: float
    is_premium: bool
    high: float
    low: float
    volume: int
    timestamp: str
    source: str = "alpaca"
    http_status: int = 200


class AlpacaIntradayClient:
    """
    Alpaca Market Data API client for VWAP intelligence.
    Uses /v2/stocks/snapshots endpoint.
    
    Note: Always uses data.alpaca.markets for market data,
    regardless of ALPACA_BASE_URL (which is for trading API).
    """

    DATA_URL = "https://data.alpaca.markets"

    def __init__(
        self,
        api_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: int = 10,
    ):
        self.api_key = api_key or os.environ.get("ALPACA_API_KEY", "")
        self.secret_key = secret_key or os.environ.get("ALPACA_SECRET_KEY", "")
        self.base_url = self.DATA_URL
        self._timeout = timeout
        self.last_meta: Dict[str, Any] = {}

        if not self.api_key or not self.secret_key:
            logger.warning("ALPACA_API_KEY/SECRET_KEY not set — Alpaca calls will fail")

    def _headers(self) -> Dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.secret_key,
        }

    def _get(self, path: str, params: Dict[str, Any] = None) -> Optional[Any]:
        """Make authenticated GET request."""
        url = f"{self.base_url.rstrip('/')}{path}"
        try:
            r = get_session().get(
                url, headers=self._headers(), params=params or {}, timeout=self._timeout
            )
            self.last_meta = {
                "path": path,
                "http_status": r.status_code,
                "source": "live",
            }
            if r.status_code in (401, 403):
                logger.warning(f"Alpaca {path}: HTTP {r.status_code} (auth)")
                return None
            if r.status_code == 429:
                logger.warning(f"Alpaca {path}: HTTP 429 (rate limit)")
                return None
            if r.status_code != 200:
                logger.warning(f"Alpaca {path}: HTTP {r.status_code}")
                return None
            return r.json()
        except Exception as exc:
            logger.warning(f"Alpaca {path} failed: {exc}")
            self.last_meta = {"path": path, "http_status": 0, "source": "error"}
            return None

    def get_snapshots(self, symbols: List[str]) -> Optional[Dict[str, Any]]:
        """
        GET /v2/stocks/snapshots — batch VWAP + latest trade.
        Falls back to individual /v2/stocks/{symbol}/snapshot if batch fails.
        
        Args:
            symbols: List of ticker symbols (up to 100)
            
        Returns:
            Dict keyed by symbol with snapshot data, or None on failure.
        """
        if not symbols:
            return None
        
        symbols_param = ",".join(s.upper() for s in symbols[:100])
        result = self._get("/v2/stocks/snapshots", {"symbols": symbols_param})
        
        if result is not None:
            return result
            
        result = {}
        for sym in symbols[:10]:
            sym = sym.upper()
            snap = self._get(f"/v2/stocks/{sym}/snapshot")
            if snap:
                result[sym] = snap
        
        return result if result else None

    def get_vwap_snapshot(self, symbol: str) -> Optional[VWAPSnapshot]:
        """
        Get VWAP snapshot for a single symbol.
        Returns structured VWAPSnapshot or None on failure.
        """
        data = self.get_snapshots([symbol])
        if not data or symbol.upper() not in data:
            return None

        snap = data[symbol.upper()]
        try:
            trade = snap.get("latestTrade") or snap.get("latest_trade") or {}
            bar = snap.get("dailyBar") or snap.get("daily_bar") or {}
            minute = snap.get("minuteBar") or snap.get("minute_bar") or {}

            price = float(trade.get("p") or trade.get("price") or 0)
            vwap = float(bar.get("vw") or bar.get("vwap") or minute.get("vw") or 0)
            high = float(bar.get("h") or bar.get("high") or 0)
            low = float(bar.get("l") or bar.get("low") or 0)
            volume = int(bar.get("v") or bar.get("volume") or 0)
            ts = str(trade.get("t") or trade.get("timestamp") or "")

            if price <= 0 or vwap <= 0:
                return None

            premium_pct = round(((price - vwap) / vwap) * 100, 3)

            return VWAPSnapshot(
                symbol=symbol.upper(),
                price=price,
                vwap=vwap,
                premium_pct=premium_pct,
                is_premium=premium_pct > 0,
                high=high,
                low=low,
                volume=volume,
                timestamp=ts,
                http_status=self.last_meta.get("http_status", 0),
            )
        except Exception as exc:
            logger.warning(f"Failed to parse VWAP snapshot for {symbol}: {exc}")
            return None

    def get_vwap_signal(self, symbol: str, direction: str = "LONG") -> Dict[str, Any]:
        """
        Return VWAP-based confidence adjustment — TAPE CONFIRMATION logic.
        
        Institutional VWAP confirmation (trade WITH tape, not against):
        
        LONG:
            - Price > VWAP (premium): +5 conf — above institutional intraday VWAP
            - Price < VWAP (discount): -4 conf — fighting intraday VWAP
            
        SHORT:
            - Price < VWAP (discount): +5 conf — below institutional intraday VWAP
            - Price > VWAP (premium): -4 conf — fighting intraday VWAP
        """
        snap = self.get_vwap_snapshot(symbol)
        
        signal = {
            "symbol": symbol.upper(),
            "direction": direction.upper(),
            "adjustment": 0,
            "reason": [],
            "snapshot": None,
            "http_status": 0,
        }

        if snap is None:
            return signal

        signal["snapshot"] = {
            "price": snap.price,
            "vwap": snap.vwap,
            "premium_pct": snap.premium_pct,
            "is_premium": snap.is_premium,
            "volume": snap.volume,
        }
        signal["http_status"] = snap.http_status

        if direction.upper() == "LONG":
            if snap.is_premium:
                signal["adjustment"] = 5
                signal["reason"].append(
                    f"Above intraday VWAP {snap.premium_pct:+.2f}% → +5 LONG conf (tape confirms)"
                )
            else:
                signal["adjustment"] = -4
                signal["reason"].append(
                    f"Below intraday VWAP {snap.premium_pct:.2f}% → -4 LONG conf (fighting tape)"
                )
        elif direction.upper() == "SHORT":
            if not snap.is_premium:
                signal["adjustment"] = 5
                signal["reason"].append(
                    f"Below intraday VWAP {snap.premium_pct:.2f}% → +5 SHORT conf (tape confirms)"
                )
            else:
                signal["adjustment"] = -4
                signal["reason"].append(
                    f"Above intraday VWAP {snap.premium_pct:+.2f}% → -4 SHORT conf (fighting tape)"
                )

        return signal

    def get_batch_vwap_signals(
        self, symbols: List[str], direction: str = "LONG"
    ) -> Dict[str, Dict[str, Any]]:
        """Batch VWAP signals for multiple symbols."""
        result = {}
        data = self.get_snapshots(symbols)
        if not data:
            return result

        for sym in symbols:
            sym_upper = sym.upper()
            if sym_upper in data:
                result[sym_upper] = self.get_vwap_signal(sym_upper, direction)
        return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    client = AlpacaIntradayClient()

    for sym in ["SPY", "QQQ", "AAPL"]:
        print(f"\n=== {sym} VWAP ===")
        snap = client.get_vwap_snapshot(sym)
        if snap:
            status = "PREMIUM" if snap.is_premium else "DISCOUNT"
            print(f"  Price: ${snap.price:.2f}")
            print(f"  VWAP: ${snap.vwap:.2f}")
            print(f"  Status: {status} ({snap.premium_pct:+.3f}%)")
            print(f"  Volume: {snap.volume:,}")

            sig = client.get_vwap_signal(sym, "LONG")
            print(f"  LONG Signal: {sig['adjustment']:+d} conf")
            if sig["reason"]:
                print(f"    → {sig['reason'][0]}")
        else:
            print(f"  Failed to fetch VWAP data")
