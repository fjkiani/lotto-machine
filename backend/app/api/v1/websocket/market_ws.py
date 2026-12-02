"""Symbol-specific market data WebSocket channel."""
from fastapi import WebSocket

from .common import run_ws_session
from .router import router


@router.websocket("/ws/market/{symbol}")
async def websocket_market(websocket: WebSocket, symbol: str):
    """
    Symbol-specific market data WebSocket endpoint.

    Subscribe to real-time updates for a specific symbol:
    - Price updates
    - Volume updates
    - DP level alerts
    - Gamma updates
    """
    channel = f"market_{symbol.upper()}"
    await run_ws_session(
        websocket,
        channel=channel,
        welcome={
            "type": "welcome",
            "channel": channel,
            "symbol": symbol.upper(),
            "message": f"Connected to {symbol.upper()} market stream",
        },
    )
