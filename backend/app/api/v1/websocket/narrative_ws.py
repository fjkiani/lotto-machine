"""Narrative Brain WebSocket channel."""
from fastapi import WebSocket

from .common import run_ws_session
from .router import router


@router.websocket("/ws/narrative")
async def websocket_narrative(websocket: WebSocket):
    """
    Narrative Brain WebSocket endpoint.

    Subscribe to real-time narrative updates:
    - Market narrative synthesis
    - Narrative updates (every 5 minutes)
    - Narrative Q&A responses
    """
    await run_ws_session(
        websocket,
        channel="narrative",
        welcome={
            "type": "welcome",
            "channel": "narrative",
            "message": "Connected to Narrative Brain stream",
        },
    )
