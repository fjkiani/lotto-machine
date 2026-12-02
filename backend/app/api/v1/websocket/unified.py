"""Unified WebSocket channel."""
from fastapi import WebSocket

from .common import run_ws_session
from .router import router


@router.websocket("/ws/unified")
async def websocket_unified(websocket: WebSocket):
    """
    Unified WebSocket endpoint - receives all alerts and signals.

    Subscribe to all real-time updates:
    - Alerts from all checkers
    - Trading signals
    - Market data updates
    - Agent insights
    - Narrative updates
    """
    await run_ws_session(
        websocket,
        channel="unified",
        welcome={
            "type": "welcome",
            "channel": "unified",
            "message": "Connected to Alpha Terminal unified stream",
        },
    )
