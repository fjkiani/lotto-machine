"""Kill Chain GEX parametric route: /killchain/gex/{symbol}."""
import logging
from datetime import datetime

from fastapi import HTTPException, Query

from .router import router
from .common import get_gex_calc

logger = logging.getLogger(__name__)


@router.get("/killchain/gex/{symbol}")
async def kill_chain_gex(
    symbol: str,
    as_levels: bool = Query(True, description="Return as TradingView-compatible DPLevel format"),
):
    """
    Get GEX (Gamma Exposure) data for a symbol.
    When as_levels=true, returns gamma walls as DPLevel[] compatible with TradingViewChart.
    """
    try:
        calc = get_gex_calc()
        result = calc.compute_gex(symbol.upper())

        if result is None:
            raise HTTPException(status_code=404, detail=f"No GEX data for {symbol}")

        if as_levels:
            # Convert gamma walls to TradingView-compatible DPLevel format
            levels = []

            # Gamma walls as SUPPORT levels (positive GEX = dealers absorb moves)
            for wall in (result.gamma_walls or [])[:5]:
                levels.append({
                    "price": wall.strike,
                    "volume": abs(int(wall.gex)),
                    "type": "SUPPORT",
                    "strength": "STRONG" if abs(wall.gex) > 200000 else "MODERATE" if abs(wall.gex) > 100000 else "WEAK",
                    "source": "GEX_WALL",
                    "gex": wall.gex,
                })

            # Negative zones as RESISTANCE levels (negative GEX = dealers amplify)
            for zone in (result.negative_zones or [])[:3]:
                levels.append({
                    "price": zone.strike,
                    "volume": abs(int(zone.gex)),
                    "type": "RESISTANCE",
                    "strength": "STRONG" if abs(zone.gex) > 500000 else "MODERATE" if abs(zone.gex) > 200000 else "WEAK",
                    "source": "GEX_NEGATIVE",
                    "gex": zone.gex,
                })

            return {
                "symbol": symbol.upper(),
                "spot_price": result.spot_price,
                "total_gex": result.total_gex,
                "gamma_regime": result.gamma_regime,
                "gamma_flip": result.gamma_flip,
                "max_pain": result.max_pain,
                "levels": levels,
                "timestamp": datetime.utcnow().isoformat(),
            }
        else:
            # Raw GEX data
            return {
                "symbol": symbol.upper(),
                "spot_price": result.spot_price,
                "total_gex": result.total_gex,
                "gamma_regime": result.gamma_regime,
                "gamma_flip": result.gamma_flip,
                "max_pain": result.max_pain,
                "gamma_walls": [
                    {"strike": w.strike, "gex": w.gex, "signal": w.signal}
                    for w in (result.gamma_walls or [])
                ],
                "negative_zones": [
                    {"strike": z.strike, "gex": z.gex}
                    for z in (result.negative_zones or [])
                ],
                "contracts_analyzed": result.contracts_analyzed,
                "timestamp": datetime.utcnow().isoformat(),
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"GEX calculation failed for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"GEX failed: {e}")
