"""
🕵️ Insider Trades Monitor
==========================
OpenInsider scrape (primary historical path) + AXLFI StockgridClient
insider enrichment (overview + per-ticker) when Pro auth is available.
"""

import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("data", "rows", "insiders", "trades", "results"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []


class InsiderMonitor:
    """Tracks Corporate Insider stock trades — OpenInsider + AXLFI enrichment."""

    def __init__(self, stockgrid_client=None):
        self._client = stockgrid_client
        self.extractor = None
        self.insider_sources = [
            "http://openinsider.com/latest-cluster-buys"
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

    def _axlfi_enrichment(self, tickers: Optional[List[str]] = None) -> Dict[str, Any]:
        """Pull Pro-gated insider overview + optional per-ticker details."""
        client = self._get_client()
        overview = None
        by_ticker: Dict[str, Any] = {}
        try:
            overview = client.get_insiders_overview()
        except Exception as e:
            logger.warning(f"AXLFI insiders overview failed: {e}")

        for ticker in (tickers or [])[:10]:
            try:
                detail = client.get_insiders_ticker(str(ticker).upper())
                if detail:
                    by_ticker[str(ticker).upper()] = detail
            except Exception as e:
                logger.debug(f"AXLFI insiders ticker {ticker} failed: {e}")

        return {
            "overview": overview,
            "by_ticker": by_ticker,
            "overview_rows": _extract_rows(overview),
            "available": overview is not None or bool(by_ticker),
        }

    def poll_latest_trades(self, enrich_axlfi: bool = True) -> List[Dict[str, Any]]:
        """
        Extract recent insider trades via OpenInsider BS4, then enrich with
        StockgridClient.get_insiders_overview() / get_insiders_ticker() when available.
        """
        trades: List[Dict[str, Any]] = []
        extractor = self._get_extractor()
        for url in self.insider_sources:
            try:
                logger.info(f"🕵️ Sweeping {url} for insider cluster buys...")
                # OpenInsider is pure static HTML. BS4 is faster/more reliable than JS rendering.
                rows = extractor.extract_table_bs4(url, table_class="tinytable")

                if rows:
                    logger.info(f"   ✅ Found {len(rows)} insider trades!")
                    trades.extend(rows[:10])
                else:
                    logger.warning(f"   ⚠️ No tables found or extraction failed for {url}")
            except Exception as e:
                logger.error(f"Error polling insider trades from {url}: {e}")

        if enrich_axlfi:
            tickers = []
            for row in trades:
                t = row.get("Ticker") or row.get("ticker") or row.get("symbol")
                if t:
                    tickers.append(str(t).upper())
            enrichment = self._axlfi_enrichment(tickers=tickers)
            if enrichment.get("available"):
                logger.info(
                    f"🕵️ AXLFI insider enrichment: overview="
                    f"{'yes' if enrichment.get('overview') else 'no'} "
                    f"tickers={len(enrichment.get('by_ticker') or {})}"
                )
                # Attach enrichment metadata on each scraped row when ticker matches
                for row in trades:
                    t = str(row.get("Ticker") or row.get("ticker") or "").upper()
                    if t and t in enrichment["by_ticker"]:
                        row["axlfi_insider"] = enrichment["by_ticker"][t]
                # Surface overview-only rows when scrape is empty
                if not trades and enrichment.get("overview_rows"):
                    for r in enrichment["overview_rows"][:10]:
                        r = dict(r)
                        r["_source"] = "axlfi_insiders"
                        trades.append(r)
            else:
                logger.info("🕵️ AXLFI insider enrichment unavailable (Pro fail-closed or empty)")

        return trades

    def get_axlfi_insiders(self, ticker: Optional[str] = None) -> Dict[str, Any]:
        """Direct AXLFI insider fetch for callers that skip OpenInsider."""
        tickers = [ticker] if ticker else []
        return self._axlfi_enrichment(tickers=tickers)
