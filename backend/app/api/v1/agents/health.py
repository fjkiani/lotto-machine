"""GET /agents/health."""
from datetime import datetime

from .common import _agents
from .router import router

@router.get("/agents/health")
async def agents_health():
    """Health check for agents"""
    return {
        "status": "healthy",
        "agents_available": list(_agents.keys()),
        "timestamp": datetime.now().isoformat()
    }
