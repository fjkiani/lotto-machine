"""Trading signals WebSocket channel."""
from fastapi import WebSocket

from .common import run_ws_session
from .router import router


@router.websocket("/ws/signals")
async def websocket_signals(websocket: WebSocket):
    """
    Trading signals WebSocket endpoint.

    Subscribe to real-time trading signals:
    - Master signals (75%+ confidence)
    - High confidence signals (60-74%)
    - Signal updates (entry/exit)
    """
    await run_ws_session(
        websocket,
        channel="signals",
        welcome={
            "type": "welcome",
            "channel": "signals",
            "message": "Connected to signals stream",
        },
    )
