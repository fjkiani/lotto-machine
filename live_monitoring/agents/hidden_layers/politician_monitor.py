"""
🏛️ Politician Trades Monitor
=============================
Primary: AXLFI/Stockgrid congress trades (live API).
Fallback: Diffbot/BS4 scrape of CapitolTrades only when AXLFI returns empty.
"""

import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


def _pick(row: Dict[str, Any], *keys: str, default=None):
    for key in keys:
        if key in row and row[key] is not None and row[key] != "":
            return row[key]
    # case-insensitive fallback
    lower_map = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        if key.lower() in lower_map and lower_map[key.lower()] not in (None, ""):
            return lower_map[key.lower()]
    return default


def _extract_trade_rows(payload: Any) -> List[Dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("data", "trades", "rows", "results"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []


def _normalize_axlfi_trade(row: Dict[str, Any]) -> Dict[str, Any]:
    """Map AXLFI congress trade fields → monitor schema."""
    member = _pick(row, "member", "politician", "name", "Politician", default="Unknown")
    party = _pick(row, "party", "Party", default="")
    chamber = _pick(row, "chamber", "Chamber", default="")
    ticker = str(_pick(row, "ticker", "symbol", "Ticker", default="") or "").upper()
    tx_type = str(
        _pick(row, "tx_type", "transaction_type", "type", "Type", "side", default="unknown")
        or "unknown"
    ).lower()
    est_usd = _pick(row, "est_usd", "amount", "value", "Size", "trade_size", default=None)
    tx_date = _pick(row, "tx_date", "trade_date", "date", "Traded", default="")
    filed = _pick(row, "filed", "filing_date", "published", "Published", default="")

    return {
        "member": member,
        "party": party,
        "chamber": chamber,
        "ticker": ticker,
        "tx_type": tx_type,
        "est_usd": est_usd,
        "tx_date": tx_date,
        "filed": filed,
        # CapitolTradesNormalizer-compatible aliases
        "Politician": f"{member}{party}{chamber}" if party or chamber else member,
        "Traded Issuer": ticker,
        "Type": "buy" if "buy" in tx_type or "purchase" in tx_type else (
            "sell" if "sell" in tx_type or "sale" in tx_type else tx_type
        ),
        "Size": str(est_usd) if est_usd is not None else "",
        "Traded": str(tx_date or ""),
        "Published": str(filed or ""),
        "Owner": _pick(row, "owner", "Owner", default="Self"),
        "_source": "axlfi_congress",
    }


class PoliticianMonitor:
    """Tracks Congressional stock trades — AXLFI primary, Diffbot/BS4 fallback."""

    def __init__(self, stockgrid_client=None):
        self._client = stockgrid_client
        self.extractor = None
        self.trade_sources = [
            "https://www.capitoltrades.com/trades",
        ]

    def _get_client(self):
        if self._client is not None:
            return self._client
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        self._client = StockgridClient(cache_ttl=300)
        return self._client

    def _get_extractor(self):
        if self.extractor is None:
            from live_monitoring.enrichment.apis.diffbot_extractor import DiffbotExtractor
            self.extractor = DiffbotExtractor()
        return self.extractor

    def _poll_axlfi(self, limit: int = 100) -> List[Dict[str, Any]]:
        try:
            payload = self._get_client().get_congress_trades()
            rows = _extract_trade_rows(payload)[:limit]
            mapped = [_normalize_axlfi_trade(r) for r in rows]
            if mapped:
                logger.info(f"🏛️ AXLFI congress trades: {len(mapped)} rows")
            return mapped
        except Exception as e:
            logger.warning(f"AXLFI congress trades failed: {e}")
            return []

    def _poll_diffbot_fallback(self) -> List[Dict[str, Any]]:
        trades: List[Dict[str, Any]] = []
        extractor = self._get_extractor()
        for url in self.trade_sources:
            try:
                logger.info(f"🏛️ Sweeping {url} for new congressional trades...")
                data = extractor.extract_analyze(url, js_timeout=30000)

                found_diffbot = False
                if data and "tables" in data and len(data["tables"]) > 0:
                    logger.info(f"   ✅ Diffbot extracted {len(data['tables'])} tables!")
                    for table in data["tables"]:
                        if "rows" in table:
                            trades.extend(table["rows"][:10])
                            found_diffbot = True

                if not found_diffbot:
                    logger.info(f"   ⚠️ Diffbot returned empty tables for {url}. Attempting BS4 fallback...")
                    rows = extractor.extract_table_bs4(url)
                    if rows:
                        logger.info(f"   ✅ BS4 extracted {len(rows)} trades!")
                        trades.extend(rows[:10])
                    else:
                        logger.warning(f"   ❌ Both Diffbot & BS4 failed extraction on {url}")
            except Exception as e:
                logger.error(f"Error polling politician trades from {url}: {e}")
        return trades

    def poll_latest_trades(self, limit: int = 100) -> List[Dict[str, Any]]:
        """
        Primary: StockgridClient.get_congress_trades().
        Fallback Diffbot/BS4 only if AXLFI returns empty.
        """
        trades = self._poll_axlfi(limit=limit)
        if trades:
            return trades
        logger.info("🏛️ AXLFI congress empty — falling back to Diffbot/BS4")
        return self._poll_diffbot_fallback()

    def get_cluster_buys(self, min_buys: int = 3, limit: int = 100) -> Dict[str, Any]:
        """
        Cluster-buy summary for CombinedScorer politician_cluster enrichment.
        Returns live trades + buy counts so politician_cluster can fire.
        """
        trades = self.poll_latest_trades(limit=limit)
        buys = [
            t for t in trades
            if "buy" in str(t.get("tx_type") or t.get("Type") or "").lower()
            or "purchase" in str(t.get("tx_type") or t.get("Type") or "").lower()
        ]
        tickers = sorted({
            str(t.get("ticker") or "").upper()
            for t in buys
            if t.get("ticker")
        })
        return {
            "politician_cluster": len(buys),
            "politician_buys": len(buys),
            "cluster_active": len(buys) >= min_buys,
            "tickers": tickers,
            "trades": buys,
            "total_trades": len(trades),
            "source": "axlfi_congress" if trades and trades[0].get("_source") == "axlfi_congress" else "fallback",
        }
