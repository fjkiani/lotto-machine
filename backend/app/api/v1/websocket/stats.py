"""WebSocket connection statistics HTTP endpoint."""
from backend.app.core.websocket_manager import connection_manager

from .router import router


@router.get("/ws/stats")
async def websocket_stats():
    """Get WebSocket connection statistics"""
    return connection_manager.get_stats()
