"""
📰 Catalyst Reranker — Finnhub News + Tavily Search + Cohere Semantic Reranking
===============================================================================
Combines Finnhub's real-time news feed with Tavily web search and Cohere's
rerank-v3.5 model to surface genuinely relevant catalysts (not generic noise).

Flow:
1. Fetch recent news from Finnhub (/company-news endpoint)
2. Search Tavily for additional catalyst-related content
3. Merge candidates and rerank using Cohere rerank-v3.5
4. Return top-k catalysts with relevance scores and source counts

Confidence Rules:
- Top catalyst relevance > 0.7: +3 conf
- Multiple catalysts > 0.5: +2 conf
- No relevant catalysts: 0 (neutral, not negative)

API Keys: FINNHUB_API_KEY + TAVILY_API_KEY + COHERE_API_KEY
Rate Limits: Finnhub 60/min, Tavily 30/day, Cohere 10K/month

Author: Wave 2 Multi-API Edge (Nov 2026)
Updated: Wave 3 Tavily Integration (Nov 2026)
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
    Finnhub news + Tavily search + Cohere semantic reranking for catalyst detection.
    
    Combines multiple sources:
    - Finnhub: Real-time company news feed
    - Tavily: Web search for additional catalyst-related content
    - Cohere: rerank-v3.5 model for semantic relevance scoring
    """

    FINNHUB_BASE = "https://finnhub.io/api/v1"
    COHERE_BASE = "https://api.cohere.com/v1"

    def __init__(
        self,
        finnhub_key: Optional[str] = None,
        cohere_key: Optional[str] = None,
        tavily_key: Optional[str] = None,
        timeout: int = 15,
    ):
        self.finnhub_key = finnhub_key or os.environ.get("FINNHUB_API_KEY", "")
        self.cohere_key = cohere_key or os.environ.get("COHERE_API_KEY", "")
        self.tavily_key = tavily_key or os.environ.get("TAVILY_API_KEY", "")
        self._timeout = timeout
        self.last_meta: Dict[str, Any] = {}
        self._tavily_client = None

        if not self.finnhub_key:
            logger.warning("FINNHUB_API_KEY not set")
        if not self.cohere_key:
            logger.warning("COHERE_API_KEY not set")
        if not self.tavily_key:
            logger.debug("TAVILY_API_KEY not set — Tavily search disabled")
        else:
            try:
                from live_monitoring.enrichment.apis.tavily_client import TavilySearchClient
                self._tavily_client = TavilySearchClient(api_key=self.tavily_key)
            except Exception as e:
                logger.warning(f"Tavily client init failed: {e}")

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

    def fetch_tavily_news(
        self, symbol: str, direction: str = "LONG", max_results: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Fetch catalyst-related search results from Tavily.
        
        Args:
            symbol: Ticker symbol
            direction: Trade direction (LONG/SHORT) for query context
            max_results: Max search results
            
        Returns:
            List of search results with headline-like structure
        """
        if not self._tavily_client:
            return []
        
        try:
            # Build search query based on direction
            direction_context = "bullish catalyst" if direction.upper() == "LONG" else "bearish risk"
            query = f"{symbol} stock {direction_context} news today earnings upgrade catalyst"
            
            result = self._tavily_client.search(query, max_results=max_results)
            
            self.last_meta["tavily_status"] = 200
            
            # Convert to news-like format for merging with Finnhub
            tavily_news = []
            for citation in result.get("citations", []):
                tavily_news.append({
                    "headline": citation.get("title", ""),
                    "summary": citation.get("snippet", ""),
                    "url": citation.get("url", ""),
                    "source": "tavily",
                    "datetime": datetime.now().timestamp(),
                })
            
            return tavily_news
        except Exception as e:
            logger.warning(f"Tavily search failed for {symbol}: {e}")
            self.last_meta["tavily_status"] = 0
            return []

    def get_reranked_catalyst(
        self,
        symbol: str,
        direction: str = "LONG",
        days: int = 3,
        top_k: int = 5,
        min_relevance: float = 0.3,
    ) -> Dict[str, Any]:
        """
        Get reranked catalysts combining Finnhub news + Tavily search.
        
        This is the primary method for catalyst detection with multi-source support.
        
        Args:
            symbol: Ticker symbol
            direction: Trade direction (LONG/SHORT)
            days: Finnhub news lookback
            top_k: Max catalysts to return
            min_relevance: Minimum relevance score
            
        Returns:
            Dict with:
                - catalysts: List of RankedCatalyst objects
                - source_counts: Dict with counts per source
                - top_relevance: Highest relevance score
                - adjustment: Confidence adjustment
                - reason: List of reasoning strings
        """
        self.last_meta = {"symbol": symbol, "direction": direction}
        
        # Fetch from both sources
        finnhub_news = self.fetch_news(symbol, days=days)
        tavily_news = self.fetch_tavily_news(symbol, direction=direction)
        
        # Merge candidates
        all_candidates = []
        source_counts = {"finnhub": len(finnhub_news), "tavily": len(tavily_news)}
        
        # Add Finnhub news
        for n in finnhub_news:
            if n.get("headline"):
                all_candidates.append({
                    "headline": n.get("headline", ""),
                    "summary": n.get("summary", "")[:500],
                    "url": n.get("url", ""),
                    "source": n.get("source", "finnhub"),
                    "datetime": n.get("datetime", 0),
                })
        
        # Add Tavily results
        for t in tavily_news:
            if t.get("headline"):
                all_candidates.append({
                    "headline": t.get("headline", ""),
                    "summary": t.get("summary", "")[:500],
                    "url": t.get("url", ""),
                    "source": "tavily",
                    "datetime": t.get("datetime", 0),
                })
        
        if not all_candidates:
            return {
                "symbol": symbol.upper(),
                "direction": direction.upper(),
                "catalysts": [],
                "source_counts": source_counts,
                "top_relevance": 0.0,
                "adjustment": 0,
                "reason": [],
                "finnhub_status": self.last_meta.get("finnhub_status", 0),
                "tavily_status": self.last_meta.get("tavily_status", 0),
                "cohere_status": self.last_meta.get("cohere_status", 0),
            }
        
        # Rerank all candidates with Cohere
        headlines = [c["headline"] for c in all_candidates]
        
        # Build direction-aware query
        if direction.upper() == "LONG":
            query = "bullish trading catalyst: earnings beat, upgrade, acquisition, FDA approval, positive guidance"
        else:
            query = "bearish trading risk: earnings miss, downgrade, lawsuit, recall, negative guidance"
        
        ranked = self.rerank_headlines(headlines, query=query, top_k=top_k * 2)
        
        # Build ranked catalyst list
        catalysts = []
        for i, r in enumerate(ranked):
            if r["relevance_score"] < min_relevance:
                continue
            if len(catalysts) >= top_k:
                break
            
            orig_idx = r["index"]
            if orig_idx < len(all_candidates):
                candidate = all_candidates[orig_idx]
                catalysts.append(
                    RankedCatalyst(
                        headline=r["text"],
                        summary=candidate.get("summary", "")[:500],
                        source=candidate.get("source", ""),
                        url=candidate.get("url", ""),
                        published=datetime.fromtimestamp(
                            candidate.get("datetime", 0)
                        ).isoformat()
                        if candidate.get("datetime")
                        else "",
                        relevance_score=round(r["relevance_score"], 4),
                        relevance_rank=i + 1,
                    )
                )
        
        # Calculate adjustment
        adjustment = 0
        reason = []
        top_relevance = catalysts[0].relevance_score if catalysts else 0.0
        high_relevance_count = sum(1 for c in catalysts if c.relevance_score > 0.5)
        
        if top_relevance > 0.7:
            adjustment = 3
            reason.append(
                f"Strong catalyst: '{catalysts[0].headline[:60]}...' (rel={top_relevance:.2f}) → +3 conf"
            )
        elif high_relevance_count >= 2:
            adjustment = 2
            reason.append(
                f"{high_relevance_count} relevant catalysts → +2 conf"
            )
        
        return {
            "symbol": symbol.upper(),
            "direction": direction.upper(),
            "catalysts": [
                {
                    "headline": c.headline[:100],
                    "relevance": c.relevance_score,
                    "source": c.source,
                    "url": c.url,
                    "rank": c.relevance_rank,
                }
                for c in catalysts
            ],
            "source_counts": source_counts,
            "top_relevance": top_relevance,
            "adjustment": adjustment,
            "reason": reason,
            "finnhub_status": self.last_meta.get("finnhub_status", 0),
            "tavily_status": self.last_meta.get("tavily_status", 0),
            "cohere_status": self.last_meta.get("cohere_status", 0),
        }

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
            "tavily_status": self.last_meta.get("tavily_status", 0),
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
