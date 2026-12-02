"""POST /signals/deliberate — explicit brutal graph deliberation endpoint."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from fastapi import Body, HTTPException
from pydantic import BaseModel, Field

from backend.app.graph.signal_deliberation import deliberate_signal_before_fire

from .router import router

logger = logging.getLogger(__name__)


class DeliberateRequest(BaseModel):
    signal: Dict[str, Any] = Field(..., description="Candidate signal to gate")
    pit_context: Optional[Dict[str, Any]] = Field(default=None)
    allow_llm: Optional[bool] = Field(default=None)
    max_rounds: int = Field(default=2, ge=1, le=4)


@router.post("/signals/deliberate")
def deliberate_signal(payload: DeliberateRequest = Body(...)) -> Dict[str, Any]:
    """Run one candidate through the cyclic adversarial deliberation graph."""
    if not isinstance(payload.signal, dict) or not payload.signal:
        raise HTTPException(status_code=422, detail="signal must be a non-empty object")
    if payload.allow_llm is None:
        allow_llm = os.getenv("SIGNAL_GRAPH_ALLOW_LLM", "").lower() in ("1", "true", "yes")
    else:
        allow_llm = bool(payload.allow_llm)
    try:
        gated = deliberate_signal_before_fire(
            dict(payload.signal),
            pit_context=dict(payload.pit_context) if payload.pit_context else None,
            allow_llm=allow_llm,
            max_rounds=int(payload.max_rounds),
        )
    except Exception as exc:
        logger.error(f"deliberate endpoint failure: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"deliberation failed: {exc}")
    return {
        "signal": gated,
        "graph_deliberation": gated.get("graph_deliberation", {}),
        "audit_trail": (gated.get("graph_deliberation") or {}).get("audit_trail", []),
        "quant_ev_gate": (gated.get("graph_deliberation") or {}).get("quant_ev_gate", {}),
    }
