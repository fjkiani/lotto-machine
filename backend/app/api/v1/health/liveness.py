"""Liveness probe for /api/v1/health."""
from datetime import datetime

from .router import router


@router.get("/health")
async def api_v1_health():
    """Liveness for probes expecting /api/v1/health (mirrors root /health shape)."""
    try:
        import live_monitoring.orchestrator.unified_monitor  # noqa: F401 — probe importability
        monitor_available = True
    except ImportError:
        monitor_available = False
    return {
        "status": "healthy",
        "monitor_available": monitor_available,
        "timestamp": datetime.now().isoformat(),
    }
