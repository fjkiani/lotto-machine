"""Macro regime + Cleveland Fed nowcast routes."""
import logging
from datetime import datetime

from fastapi import HTTPException

from .router import router
from .common import get_macro_regime, get_nowcast_client

logger = logging.getLogger(__name__)


@router.get("/economic/macro-regime")
async def get_macro_regime_route():
    """
    Current macroeconomic regime classification.
    Returns: STAGFLATION, GOLDILOCKS, INFLATIONARY_BOOM, etc.
    """
    try:
        detector = get_macro_regime()
        regime = detector.get_regime()
        return {
            "regime": regime,
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"Macro regime failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Macro regime failed: {e}")


@router.get("/economic/nowcast")
async def get_nowcast():
    """
    Cleveland Fed Inflation Nowcast — real-time CPI/PCE estimates.
    Updated daily by the Fed's model. Pre-release intelligence.
    """
    try:
        client = get_nowcast_client()
        data = client.to_dict()
        return {
            "nowcast": data,
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        logger.error(f"Nowcast failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Nowcast failed: {e}")
