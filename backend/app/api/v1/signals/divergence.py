"""GET /signals/divergence."""
import logging
from datetime import datetime

from fastapi import Depends, HTTPException

from backend.app.core.dependencies import get_monitor_bridge
from backend.app.integrations.unified_monitor_bridge import MonitorBridge
from backend.app.signals.models import DivergenceResponse, DivergenceSignal

from .router import router

logger = logging.getLogger(__name__)

@router.get("/signals/divergence", response_model=DivergenceResponse)
async def get_divergence_signals(
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
):
    """DP confluence / options divergence signals from DPDivergenceChecker.

    Raises 503 if monitor not initialized. Never returns hardcoded data.
    """
    if not monitor_bridge or not monitor_bridge.monitor:
        raise HTTPException(status_code=503, detail="Monitor not initialized")

    monitor = monitor_bridge.monitor
    dp_div_checker = (
        getattr(monitor, "dp_divergence_checker", None)
        or getattr(monitor, "divergence_checker", None)
    )
    if not dp_div_checker:
        raise HTTPException(
            status_code=503,
            detail="DPDivergenceChecker not registered on monitor",
        )

    edge_stats: dict = {}
    try:
        edge_stats = dp_div_checker.get_dp_learning_stats()
    except Exception as exc:
        logger.warning(f"dp_learning stats unavailable: {exc}")

    try:
        raw_alerts = dp_div_checker.check()
    except Exception as exc:
        logger.error(f"DPDivergenceChecker.check() failed: {exc}", exc_info=True)
        raise HTTPException(status_code=502, detail=str(exc))

    signals = []
    for alert in (raw_alerts or []):
        try:
            embed = alert.embed or {}
            fields = {f["name"]: f["value"] for f in embed.get("fields", [])}

            entry_raw = fields.get("📊 Entry", "0").replace("$", "").strip()
            stop_raw = fields.get("🛑 Stop", "0.0%").replace("-", "").replace("%", "").strip()
            target_raw = fields.get("🎯 Target", "0.0%").replace("+", "").replace("%", "").strip()
            confidence_raw = fields.get("💪 Confidence", "0%").replace("%", "").strip()
            dp_bias_raw = fields.get("📈 DP Bias", "NEUTRAL").split(" ")[0]
            strength_raw = fields.get("📈 DP Bias", "0.0%").split("(")[-1].replace(")", "").replace("%", "").strip()
            signal_type_str = "DP_CONFLUENCE" if "CONFLUENCE" in embed.get("title", "") else "OPTIONS_DIVERGENCE"
            direction = "LONG" if "LONG" in embed.get("title", "") else "SHORT"

            signals.append(DivergenceSignal(
                symbol=alert.symbol or "UNKNOWN",
                signal_type=signal_type_str,
                direction=direction,
                confidence=float(confidence_raw) if confidence_raw else 0.0,
                entry_price=float(entry_raw) if entry_raw else 0.0,
                stop_pct=float(stop_raw) if stop_raw else 0.0,
                target_pct=float(target_raw) if target_raw else 0.0,
                reasoning=embed.get("description", ""),
                dp_bias=dp_bias_raw,
                dp_strength=float(strength_raw) / 100 if strength_raw else 0.0,
                has_divergence=signal_type_str == "OPTIONS_DIVERGENCE",
                options_bias=fields.get("📉 Options Bias"),
            ))
        except Exception as parse_err:
            logger.warning(f"Divergence alert parse error: {parse_err}")
            continue

    return DivergenceResponse(
        signals=signals,
        count=len(signals),
        dp_edge_stats=edge_stats,
        timestamp=datetime.utcnow().isoformat(),
    )
