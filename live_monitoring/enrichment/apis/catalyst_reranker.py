"""
📰 Catalyst Reranker — Finnhub News + Cohere Semantic Reranking
================================================================
Combines Finnhub's real-time news feed with Cohere's rerank-v3.5 model
to surface genuinely relevant catalysts (not generic market noise).

Flow:
1. Fetch recent news from Finnhub (/company-news endpoint)
2. Rerank headlines using Cohere against relevance queries
3. Return top-k catalysts with relevance scores

Confidence Rules:
- Top catalyst relevance > 0.7: +3 conf
- Multiple catalysts > 0.5: +2 conf
- No relevant catalysts: 0 (neutral, not negative)

API Keys: FINNHUB_API_KEY + COHERE_API_KEY
Rate Limits: Finnhub 60/min, Cohere 10K/month

Author: Wave 2 Multi-API Edge (Nov 2026)
"""
from __future__ import annotations

import os
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from live_monitoring.enrichment.apis._http import get_session

logger = logging.getLogger(__name__)


@dataclass
class RankedCatalyst:
    """A news headline with semantic relevance score."""
    headline: str
    summary: str
    source: str
    url: str
    published: str
    relevance_score: float
    relevance_rank: int


class CatalystReranker:
    """
    Finnhub news + Cohere semantic reranking for catalyst detection.
    """

    FINNHUB_BASE = "https://finnhub.io/api/v1"
    COHERE_BASE = "https://api.cohere.com/v1"

    def __init__(
        self,
        finnhub_key: Optional[str] = None,
        cohere_key: Optional[str] = None,
        timeout: int = 15,
    ):
        self.finnhub_key = finnhub_key or os.environ.get("FINNHUB_API_KEY", "")
        self.cohere_key = cohere_key or os.environ.get("COHERE_API_KEY", "")
        self._timeout = timeout
        self.last_meta: Dict[str, Any] = {}

        if not self.finnhub_key:
            logger.warning("FINNHUB_API_KEY not set")
        if not self.cohere_key:
            logger.warning("COHERE_API_KEY not set")

    def _get_finnhub(self, path: str, params: Dict[str, Any] = None) -> Optional[Any]:
        """Make Finnhub API request."""
        params = params or {}
        params["token"] = self.finnhub_key
        url = f"{self.FINNHUB_BASE}{path}"

        try:
            r = get_session().get(url, params=params, timeout=self._timeout)
            self.last_meta["finnhub_status"] = r.status_code
            if r.status_code == 429:
                logger.warning("Finnhub rate limit hit")
                return None
            if r.status_code != 200:
                return None
            return r.json()
        except Exception as exc:
            logger.warning(f"Finnhub {path} failed: {exc}")
            return None

    def _post_cohere(self, endpoint: str, payload: Dict[str, Any]) -> Optional[Any]:
        """Make Cohere API request."""
        url = f"{self.COHERE_BASE}/{endpoint}"
        headers = {
            "Authorization": f"Bearer {self.cohere_key}",
            "Content-Type": "application/json",
        }

        try:
            r = get_session().post(
                url, headers=headers, json=payload, timeout=self._timeout
            )
            self.last_meta["cohere_status"] = r.status_code
            if r.status_code == 429:
                logger.warning("Cohere rate limit hit")
                return None
            if r.status_code not in (200, 201):
                logger.warning(f"Cohere {endpoint}: HTTP {r.status_code}")
                return None
            return r.json()
        except Exception as exc:
            logger.warning(f"Cohere {endpoint} failed: {exc}")
            return None

    def fetch_news(
        self, symbol: str, days: int = 3, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """
        Fetch recent company news from Finnhub.
        
        Args:
            symbol: Ticker symbol
            days: Look back period
            limit: Max news items
            
        Returns:
            List of news articles with headline, summary, url, datetime
        """
        end = datetime.now()
        start = end - timedelta(days=days)
        
        data = self._get_finnhub(
            "/company-news",
            {
                "symbol": symbol.upper(),
                "from": start.strftime("%Y-%m-%d"),
                "to": end.strftime("%Y-%m-%d"),
            },
        )

        if not isinstance(data, list):
            return []

        return data[:limit]

    def rerank_headlines(
        self,
        headlines: List[str],
        query: str = "significant trading catalyst, earnings surprise, upgrade, downgrade, acquisition, FDA approval",
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Rerank headlines using Cohere rerank-v3.5 model.
        
        Args:
            headlines: List of headline strings
            query: Relevance query
            top_k: Return top-k results
            
        Returns:
            List of dicts with index, text, relevance_score
        """
        if not headlines or not self.cohere_key:
            return []

        documents = [{"text": h} for h in headlines[:100]]

        payload = {
            "model": "rerank-v3.5",
            "query": query,
            "documents": documents,
            "top_n": min(top_k, len(documents)),
            "return_documents": True,
        }

        result = self._post_cohere("rerank", payload)
        if not result or "results" not in result:
            return []

        ranked = []
        for item in result["results"]:
            ranked.append({
                "index": item.get("index", 0),
                "text": item.get("document", {}).get("text", ""),
                "relevance_score": float(item.get("relevance_score", 0)),
            })

        return ranked

    def get_catalysts(
        self,
        symbol: str,
        days: int = 3,
        top_k: int = 5,
        min_relevance: float = 0.3,
    ) -> List[RankedCatalyst]:
        """
        Get top-k relevant catalysts for a symbol.
        
        Args:
            symbol: Ticker symbol
            days: News lookback
            top_k: Max catalysts to return
            min_relevance: Minimum relevance score
            
        Returns:
            List of RankedCatalyst objects
        """
        self.last_meta = {"symbol": symbol}
        
        news = self.fetch_news(symbol, days=days)
        if not news:
            return []

        headlines = [n.get("headline", "") for n in news if n.get("headline")]
        if not headlines:
            return []

        ranked = self.rerank_headlines(headlines, top_k=top_k * 2)
        
        catalysts = []
        for i, r in enumerate(ranked):
            if r["relevance_score"] < min_relevance:
                continue
            if len(catalysts) >= top_k:
                break

            orig_idx = r["index"]
            if orig_idx < len(news):
                article = news[orig_idx]
                catalysts.append(
                    RankedCatalyst(
                        headline=r["text"],
                        summary=article.get("summary", "")[:500],
                        source=article.get("source", ""),
                        url=article.get("url", ""),
                        published=datetime.fromtimestamp(
                            article.get("datetime", 0)
                        ).isoformat()
                        if article.get("datetime")
                        else "",
                        relevance_score=round(r["relevance_score"], 4),
                        relevance_rank=i + 1,
                    )
                )

        return catalysts

    def get_catalyst_signal(
        self, symbol: str, direction: str = "LONG"
    ) -> Dict[str, Any]:
        """
        Return catalyst-based confidence adjustment.
        
        Rules:
            - Top catalyst relevance > 0.7: +3 conf
            - Multiple (2+) catalysts > 0.5: +2 conf  
            - No relevant catalysts: 0 (neutral)
        """
        catalysts = self.get_catalysts(symbol, days=3, top_k=5, min_relevance=0.3)
        
        signal = {
            "symbol": symbol.upper(),
            "direction": direction.upper(),
            "adjustment": 0,
            "reason": [],
            "catalysts": [
                {
                    "headline": c.headline[:100],
                    "relevance": c.relevance_score,
                    "source": c.source,
                }
                for c in catalysts
            ],
            "finnhub_status": self.last_meta.get("finnhub_status", 0),
            "cohere_status": self.last_meta.get("cohere_status", 0),
        }

        if not catalysts:
            return signal

        top_relevance = catalysts[0].relevance_score
        high_relevance_count = sum(1 for c in catalysts if c.relevance_score > 0.5)

        if top_relevance > 0.7:
            signal["adjustment"] = 3
            signal["reason"].append(
                f"Strong catalyst: '{catalysts[0].headline[:60]}...' (rel={top_relevance:.2f}) → +3 conf"
            )
        elif high_relevance_count >= 2:
            signal["adjustment"] = 2
            signal["reason"].append(
                f"{high_relevance_count} relevant catalysts → +2 conf"
            )

        return signal


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    reranker = CatalystReranker()

    for sym in ["AAPL", "TSLA", "NVDA"]:
        print(f"\n=== {sym} Catalysts ===")
        catalysts = reranker.get_catalysts(sym, days=3, top_k=3)
        
        if catalysts:
            for i, c in enumerate(catalysts, 1):
                print(f"  {i}. [{c.relevance_score:.2f}] {c.headline[:70]}...")
                print(f"     Source: {c.source} | {c.published}")
        else:
            print("  No relevant catalysts found")

        sig = reranker.get_catalyst_signal(sym, "LONG")
        print(f"  Signal: {sig['adjustment']:+d} conf")
        if sig["reason"]:
            print(f"    → {sig['reason'][0][:80]}")
