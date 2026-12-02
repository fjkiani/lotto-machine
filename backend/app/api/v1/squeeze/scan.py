"""Static squeeze routes: /active and /scan (before /{symbol})."""
import logging
from datetime import datetime

from fastapi import Query

from .router import router
from .models import SqueezeCandidateResponse, SqueezeScanResponse
from .scoring import SQUEEZE_WATCHLIST, score_squeeze_yfinance

logger = logging.getLogger(__name__)


@router.get('/squeeze/active', response_model=SqueezeScanResponse)
async def get_active_squeezes(
    min_score: float = Query(55.0, description='Minimum score for active squeeze (0-100)'),
    max_results: int = Query(10, le=20, description='Maximum number of active squeezes'),
):
    """
    Get currently active squeeze candidates — stocks with high SI% that are actively squeezing.

    Active = score >= 55 + volume surge (1.5x) + positive 5D momentum.
    Returns sorted by score descending.
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    logger.info(f'🔥 Fetching active squeezes (min_score={min_score})...')
    loop = asyncio.get_event_loop()

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = await asyncio.gather(
            *[loop.run_in_executor(ex, score_squeeze_yfinance, sym) for sym in SQUEEZE_WATCHLIST],
            return_exceptions=True
        )

    # Filter for ACTIVE squeezes: high score + volume surge + positive momentum
    active = []
    for r in results:
        if not isinstance(r, SqueezeCandidateResponse):
            continue
        if r.score < min_score:
            continue
        # Active squeeze: volume ratio >= 1.5 OR 5D momentum > 5%
        is_active = (r.volume_ratio and r.volume_ratio >= 1.5) or (r.price_change_5d and r.price_change_5d > 5.0)
        if is_active:
            active.append(r)

    active.sort(key=lambda x: x.score, reverse=True)
    active = active[:max_results]

    logger.info(f'✅ Found {len(active)} active squeezes')
    return SqueezeScanResponse(
        candidates=active,
        count=len(active),
        timestamp=datetime.utcnow().isoformat()
    )


@router.get('/squeeze/scan', response_model=SqueezeScanResponse)
async def scan_squeeze_candidates(
    min_score: float = Query(40.0, description='Minimum squeeze score (0-100)'),
    max_results: int = Query(20, le=50, description='Maximum number of results'),
):
    """
    Scan for short squeeze candidates using yfinance (no paid API required).
    Scores the curated watchlist on SI%, days-to-cover, volume surge, and 5D momentum.
    """
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    logger.info(f'🔥 Scanning {len(SQUEEZE_WATCHLIST)} watchlist stocks (min_score={min_score})...')
    loop = asyncio.get_event_loop()
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = await asyncio.gather(
            *[loop.run_in_executor(ex, score_squeeze_yfinance, sym) for sym in SQUEEZE_WATCHLIST],
            return_exceptions=True
        )
    candidates = [r for r in results if isinstance(r, SqueezeCandidateResponse) and r.score >= min_score]
    candidates.sort(key=lambda x: x.score, reverse=True)
    candidates = candidates[:max_results]
    logger.info(f'✅ Found {len(candidates)} squeeze candidates')
    return SqueezeScanResponse(candidates=candidates, count=len(candidates), timestamp=datetime.utcnow().isoformat())
