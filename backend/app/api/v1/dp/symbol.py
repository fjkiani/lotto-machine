"""Parametric DP routes: prediction/{symbol}, trends/{symbol}."""
import os
import sqlite3
import logging
from datetime import datetime, timedelta

from fastapi import HTTPException, Query

from .router import router

logger = logging.getLogger(__name__)


@router.get("/dp/prediction/{symbol}")
async def get_dp_prediction(
    symbol: str,
    days: int = Query(90, description="Lookback window in days"),
):
    """
    Get a DP-based prediction for a symbol.

    Queries recent interactions to assess current level proximity,
    then applies pattern bounce rates to produce a weighted prediction.
    Returns: bounce_probability, confidence, action (BUY/SELL/HOLD), reasoning.
    """
    try:
        db_path = 'data/dp_learning.db'
        if not os.path.exists(db_path):
            raise HTTPException(status_code=404, detail="DP learning database not found")

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Get interactions for this symbol within lookback window
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        cursor.execute('''
            SELECT level_type, outcome, approach_direction, distance_pct,
                   touch_count, volume_vs_avg, max_move_pct, timestamp
            FROM dp_interactions
            WHERE symbol = ? AND timestamp >= ?
            ORDER BY timestamp DESC
            LIMIT 20
        ''', (symbol.upper(), cutoff))

        recent = cursor.fetchall()

        if not recent:
            conn.close()
            return {
                "symbol": symbol.upper(),
                "bounce_probability": None,
                "confidence": 0,
                "action": "NO_DATA",
                "reasoning": f"No DP interactions in last 7 days for {symbol.upper()}",
                "recent_interactions": 0,
                "timestamp": datetime.utcnow().isoformat(),
            }

        # Get pattern bounce rates for weighting
        cursor.execute('SELECT pattern_name, bounce_count, total_samples FROM dp_patterns')
        pattern_rates = {}
        for row in cursor.fetchall():
            if row['total_samples'] > 0:
                pattern_rates[row['pattern_name']] = row['bounce_count'] / row['total_samples']

        conn.close()

        # Calculate weighted bounce probability from recent interactions
        bounce_scores = []
        for interaction in recent:
            level_type = interaction['level_type'].lower() if interaction['level_type'] else ''
            # Match to closest pattern
            rate = pattern_rates.get(level_type, pattern_rates.get('support', 0.8))
            bounce_scores.append(rate)

        # Recent outcome tracking
        recent_bounces = sum(1 for r in recent if r['outcome'] == 'BOUNCE')
        recent_breaks = sum(1 for r in recent if r['outcome'] == 'BREAK')
        recent_total = recent_bounces + recent_breaks

        # Weighted probability: combine pattern rates with recent outcomes
        pattern_prob = sum(bounce_scores) / len(bounce_scores) if bounce_scores else 0.5
        recent_prob = recent_bounces / recent_total if recent_total > 0 else 0.5

        bounce_probability = round((pattern_prob * 0.6 + recent_prob * 0.4) * 100, 1)

        # Confidence based on sample size
        confidence = min(round(len(recent) / 20 * 100, 0), 100)

        # Action
        if bounce_probability >= 75:
            action = "BUY"
            reasoning = f"High bounce probability ({bounce_probability}%) based on {len(recent)} recent DP interactions. Level type pattern history favors support holding."
        elif bounce_probability <= 35:
            action = "SELL"
            reasoning = f"Low bounce probability ({bounce_probability}%) — DP levels breaking down. {recent_breaks}/{recent_total} recent interactions resulted in breaks."
        else:
            action = "HOLD"
            reasoning = f"Mixed signals ({bounce_probability}% bounce probability). Waiting for clearer conviction from DP data."

        return {
            "symbol": symbol.upper(),
            "bounce_probability": bounce_probability,
            "confidence": confidence,
            "action": action,
            "reasoning": reasoning,
            "recent_interactions": len(recent),
            "recent_bounces": recent_bounces,
            "recent_breaks": recent_breaks,
            "level_type_rates": {k: round(v * 100, 1) for k, v in pattern_rates.items()},
            "timestamp": datetime.utcnow().isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error computing DP prediction for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Prediction error: {str(e)}")


@router.get("/dp/trends/{symbol}")
async def get_dp_trends(
    symbol: str,
    days: int = Query(30, description="Days of history to analyze"),
):
    """
    Get multi-day DP accumulation trends for a symbol.

    Fetches fresh data from Stockgrid, persists to dp_trends.db,
    and runs trend analysis (5d cumulative, 20d rolling, acceleration, divergence).
    """
    try:
        from live_monitoring.dp_learning.dp_trend_analyzer import DPTrendAnalyzer
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient

        analyzer = DPTrendAnalyzer()
        sg = StockgridClient()

        # Ingest fresh data
        raw = sg.get_ticker_detail_raw(symbol.upper(), window=days)
        if raw:
            analyzer.ingest_stockgrid_data(symbol.upper(), raw)

        # Analyze
        analysis = analyzer.analyze(symbol.upper())
        history = analyzer.get_trend_history(symbol.upper(), days=days)

        return {
            "analysis": analysis,
            "history": history,
            "timestamp": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        logger.error(f"Error computing DP trends for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"DP trends error: {str(e)}")
