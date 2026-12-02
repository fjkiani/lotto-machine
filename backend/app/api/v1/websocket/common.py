"""Shared WebSocket session loop (connect → welcome → ping/pong)."""
import json
import logging
from datetime import datetime

from fastapi import WebSocket, WebSocketDisconnect

from backend.app.core.websocket_manager import connection_manager

logger = logging.getLogger(__name__)


async def run_ws_session(websocket: WebSocket, channel: str, welcome: dict) -> None:
    """Connect, send welcome, then loop on client messages until disconnect."""
    await connection_manager.connect(websocket, channel=channel)
    try:
        payload = {
            **welcome,
            "timestamp": datetime.now().isoformat(),
        }
        await connection_manager.send_personal_message(payload, websocket)

        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
                if message.get("type") == "ping":
                    await connection_manager.send_personal_message(
                        {
                            "type": "pong",
                            "timestamp": datetime.now().isoformat(),
                        },
                        websocket,
                    )
            except json.JSONDecodeError:
                logger.warning(f"Invalid JSON received: {data}")
            except Exception as e:
                logger.error(f"Error handling message: {e}")

    except WebSocketDisconnect:
        connection_manager.disconnect(websocket)
        logger.info(f"Client disconnected from {channel}")
    except Exception as e:
        logger.error(f"WebSocket error: {e}", exc_info=True)
        connection_manager.disconnect(websocket)
