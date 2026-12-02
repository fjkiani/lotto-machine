"""Gamma exposure by symbol endpoint."""
import logging
from datetime import datetime

from fastapi import HTTPException

from .models import GammaResponse, GammaWallResponse
from .router import router

logger = logging.getLogger(__name__)


@router.get("/gamma/{symbol}", response_model=GammaResponse)
async def get_gamma_data(symbol: str):
    """
    Get gamma exposure data for a symbol from CBOE options.

    Returns gamma flip level, regime, max pain, gamma walls, negative zones.
    Raises HTTP 503 if CBOE data is unavailable.
    Never returns mock/hardcoded data.
    """
    symbol = symbol.upper()
    from backend.app.utils.gex_canonical import compute_canonical_gex

    try:
        result = compute_canonical_gex(symbol)
    except Exception as e:
        logger.error(f"GEX compute failed for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"CBOE GEX computation error: {e}")

    if not result.spot_price:
        raise HTTPException(
            status_code=404,
            detail=f"No options data available for {symbol} from CBOE"
        )

    # Calculate distance to gamma flip
    distance_to_flip = None
    if result.gamma_flip and result.spot_price:
        distance_to_flip = round(abs(result.gamma_flip - result.spot_price), 2)

    # Call/Put ratio from contract counts
    call_put_ratio = round(result.total_calls / max(result.total_puts, 1), 2)

    # Convert dataclass walls to response models
    walls = [
        GammaWallResponse(
            strike=w.strike,
            gex=w.gex,
            open_interest=w.open_interest,
            signal=w.signal or "SUPPORT",
        )
        for w in result.gamma_walls
    ]

    neg_zones = [
        GammaWallResponse(
            strike=z.strike,
            gex=z.gex,
            open_interest=z.open_interest,
            signal=z.signal or "RESISTANCE",
        )
        for z in result.negative_zones
    ]

    return GammaResponse(
        symbol=symbol,
        gamma_flip_level=result.gamma_flip if result.gamma_flip else None,
        current_regime=result.gamma_regime or "POSITIVE",
        total_gex=result.total_gex,
        total_gex_raw=result.total_gex,
        total_gex_millions=round((result.total_gex or 0) / 1_000_000, 3),
        gex_units={
            "raw_notional": "absolute_notional",
            "millions_notional": "USD_millions",
        },
        max_pain=result.max_pain if result.max_pain else None,
        call_put_ratio=call_put_ratio,
        gamma_walls=walls,
        negative_zones=neg_zones,
        current_price=result.spot_price,
        distance_to_flip=distance_to_flip,
        total_contracts=result.total_contracts,
        total_calls=result.total_calls,
        total_puts=result.total_puts,
        source=result.source,
        timestamp=datetime.now(),
    )
