"""Static DP routes: edge-stats, interactions/recent, patterns."""
import os
import sqlite3
import logging
from typing import Optional
from datetime import datetime, timedelta

from fastapi import HTTPException, Query

from .router import router
from .models import DPEdgeStats

logger = logging.getLogger(__name__)


@router.get("/dp/edge-stats")
async def get_dp_edge_stats():
    """
    Get DP edge statistics from dp_learning.db.

    Returns historical bounce/break counts from dp_learning.db plus honesty metadata.
    """
    try:
        db_path = 'data/dp_learning.db'
        if not os.path.exists(db_path):
            raise HTTPException(status_code=404, detail="DP learning database not found")

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Get outcome counts
        cursor.execute('''
            SELECT outcome, COUNT(*)
            FROM dp_interactions
            WHERE outcome IN ('BOUNCE', 'BREAK')
            GROUP BY outcome
        ''')

        results = dict(cursor.fetchall())
        bounces = results.get('BOUNCE', 0)
        breaks = results.get('BREAK', 0)
        total = bounces + breaks

        if total == 0:
            conn.close()
            stats = DPEdgeStats(
                win_rate=0,
                total_interactions=0,
                bounces=0,
                breaks=0,
                breakeven_rr=0,
                expected_pnl_per_trade=0,
                cumulative_pnl=0
            )
            return {
                **stats.model_dump(),
                "edge_evidence_tier": "UNPROVEN_BOUNCE_ARTIFACT",
                "round3_metadata": {
                    "verdict": "NO_PROVEN_EDGE",
                    "prior_claim_correction": (
                        "Legacy 89.77%/89.8% PROVEN EDGE bounce-rate claims withdrawn"
                    ),
                },
            }

        win_rate = bounces / total * 100
        breakeven_rr = breaks / bounces if bounces > 0 else 0

        # Calculate expected P&L with 0.15% target, 0.25% stop
        target_pct = 0.15
        stop_pct = 0.25
        expected_pnl = (win_rate / 100 * target_pct) - ((100 - win_rate) / 100 * stop_pct)
        cumulative_pnl = expected_pnl * total

        conn.close()

        stats = DPEdgeStats(
            win_rate=win_rate,
            total_interactions=total,
            bounces=bounces,
            breaks=breaks,
            breakeven_rr=breakeven_rr,
            expected_pnl_per_trade=expected_pnl,
            cumulative_pnl=cumulative_pnl
        )
        return {
            **stats.model_dump(),
            "edge_evidence_tier": "UNPROVEN_BOUNCE_ARTIFACT",
            "round3_metadata": {
                "verdict": "NO_PROVEN_EDGE",
                "prior_claim_correction": (
                    "Legacy 89.77%/89.8% PROVEN EDGE bounce-rate claims withdrawn; "
                    "bounce reaction labeling artifact per artifacts/round3_summary.json"
                ),
            },
        }

    except Exception as e:
        logger.error(f"Error fetching DP edge stats: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error fetching DP edge stats: {str(e)}")


@router.get("/dp/interactions/recent")
async def get_recent_interactions(
    days: int = Query(1, description="Number of days to look back"),
    symbol: Optional[str] = Query(None, description="Filter by symbol")
):
    """
    Get recent DP interactions from dp_learning.db.
    """
    try:
        db_path = 'data/dp_learning.db'
        if not os.path.exists(db_path):
            return {"interactions": []}

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cutoff_date = (datetime.now() - timedelta(days=days)).isoformat()

        query = '''
            SELECT timestamp, symbol, level_price, level_type, outcome, max_move_pct
            FROM dp_interactions
            WHERE timestamp >= ?
        '''
        params = [cutoff_date]

        if symbol:
            query += ' AND symbol = ?'
            params.append(symbol)

        query += ' ORDER BY timestamp DESC LIMIT 100'

        cursor.execute(query, params)

        interactions = []
        for row in cursor.fetchall():
            interactions.append({
                "timestamp": row[0],
                "symbol": row[1],
                "level_price": row[2],
                "level_type": row[3],
                "outcome": row[4],
                "max_move_pct": row[5] if row[5] else 0
            })

        conn.close()

        return {"interactions": interactions}

    except Exception as e:
        logger.error(f"Error fetching recent interactions: {e}", exc_info=True)
        return {"interactions": []}


@router.get("/dp/patterns")
async def get_dp_patterns():
    """
    Get all learned DP patterns from dp_learning.db.

    Returns pattern name, sample count, bounce/break/fade splits, bounce rate.
    This is the raw output from the PatternLearner — 13 patterns of real market behavior.
    """
    try:
        db_path = 'data/dp_learning.db'
        if not os.path.exists(db_path):
            raise HTTPException(status_code=404, detail="DP learning database not found")

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT pattern_name, total_samples, bounce_count, break_count,
                   fade_count, last_updated
            FROM dp_patterns
            ORDER BY total_samples DESC
        ''')

        patterns = []
        for row in cursor.fetchall():
            name, samples, bounces, breaks, fades, updated = row
            bounce_rate = round(bounces / samples * 100, 1) if samples > 0 else 0.0
            break_rate = round(breaks / samples * 100, 1) if samples > 0 else 0.0
            fade_rate = round((fades or 0) / samples * 100, 1) if samples > 0 else 0.0
            patterns.append({
                "pattern_name": name,
                "total_samples": samples,
                "bounce_count": bounces,
                "break_count": breaks,
                "fade_count": fades or 0,
                "bounce_rate": bounce_rate,
                "break_rate": break_rate,
                "fade_rate": fade_rate,
                "last_updated": updated,
            })

        conn.close()

        return {
            "patterns": patterns,
            "count": len(patterns),
            "timestamp": datetime.utcnow().isoformat(),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching DP patterns: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error fetching DP patterns: {str(e)}")
