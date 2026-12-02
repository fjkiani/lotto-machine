"""Parametric squeeze route: /squeeze/{symbol} (after static /active and /scan)."""
import logging
from datetime import datetime

from fastapi import HTTPException, Depends

from backend.app.core.dependencies import get_monitor_bridge
from backend.app.integrations.unified_monitor_bridge import MonitorBridge

from .router import router
from .models import SqueezeCandidateResponse

logger = logging.getLogger(__name__)


@router.get("/squeeze/{symbol}", response_model=SqueezeCandidateResponse)
async def get_squeeze_analysis(
    symbol: str,
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge)
):
    """
    Get detailed squeeze analysis for a specific symbol.
    """
    try:
        if not monitor_bridge or not monitor_bridge.monitor:
            raise HTTPException(status_code=503, detail="Monitor not available")

        monitor = monitor_bridge.monitor

        if not hasattr(monitor, 'squeeze_detector') or not monitor.squeeze_detector:
            raise HTTPException(status_code=503, detail="SqueezeDetector not available")

        # Analyze the symbol
        squeeze_signal = monitor.squeeze_detector.analyze(symbol.upper())

        if not squeeze_signal:
            raise HTTPException(status_code=404, detail=f"No squeeze signal found for {symbol}")

        # Get additional metrics
        try:
            import yfinance as yf
            ticker = yf.Ticker(symbol.upper())
            hist = ticker.history(period="5d")

            if not hist.empty:
                current_price = float(hist['Close'].iloc[-1])
                price_5d_ago = float(hist['Close'].iloc[0])
                price_change_5d = ((current_price - price_5d_ago) / price_5d_ago) * 100

                current_volume = float(hist['Volume'].iloc[-1])
                avg_volume = float(hist['Volume'].mean())
                volume_ratio = current_volume / avg_volume if avg_volume > 0 else 1.0
            else:
                price_change_5d = None
                volume_ratio = None
        except Exception as e:
            logger.debug(f"Error fetching additional metrics: {e}")
            price_change_5d = None
            volume_ratio = None

        # Get days to cover
        try:
            api_key = monitor.dp_client.api_key if hasattr(monitor, 'dp_client') and monitor.dp_client else None
            if api_key:
                from core.data.ultimate_chartexchange_client import UltimateChartExchangeClient
                client = UltimateChartExchangeClient(api_key, tier=3)
                short_data = client.get_short_interest(symbol.upper())
                if short_data and 'days_to_cover' in short_data:
                    days_to_cover = float(short_data['days_to_cover'])
                else:
                    days_to_cover = None
            else:
                days_to_cover = None
        except Exception as e:
            logger.debug(f"Error fetching days to cover: {e}")
            days_to_cover = None

        return SqueezeCandidateResponse(
            symbol=symbol.upper(),
            score=squeeze_signal.score,
            si_score=squeeze_signal.si_score,
            borrow_fee_score=squeeze_signal.borrow_fee_score,
            ftd_score=squeeze_signal.ftd_score,
            dp_support_score=squeeze_signal.dp_support_score,
            short_interest_pct=squeeze_signal.short_interest_pct,
            borrow_fee_pct=squeeze_signal.borrow_fee_pct,
            ftd_spike_ratio=squeeze_signal.ftd_spike_ratio,
            dp_buying_pressure=squeeze_signal.dp_buying_pressure,
            entry_price=squeeze_signal.entry_price,
            stop_price=squeeze_signal.stop_price,
            target_price=squeeze_signal.target_price,
            risk_reward_ratio=squeeze_signal.risk_reward_ratio,
            reasoning=squeeze_signal.reasoning,
            warnings=squeeze_signal.warnings,
            nearest_dp_support=squeeze_signal.nearest_dp_support,
            nearest_dp_resistance=squeeze_signal.nearest_dp_resistance,
            days_to_cover=days_to_cover,
            volume_ratio=volume_ratio,
            price_change_5d=price_change_5d,
            timestamp=squeeze_signal.timestamp.isoformat() if squeeze_signal.timestamp else datetime.utcnow().isoformat()
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error getting squeeze analysis for {symbol}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error analyzing {symbol}: {str(e)}")
