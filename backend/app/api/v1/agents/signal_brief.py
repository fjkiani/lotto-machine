"""POST /agents/signal-brief."""
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import Body, HTTPException

from backend.app.graph.openrouter_client import _openrouter_post_async, NEMOTRON_MODEL

from .router import router

logger = logging.getLogger(__name__)

@router.post("/agents/signal-brief")
async def signal_brief(payload: Optional[Dict[str, Any]] = Body(default=None)):
    payload = payload or {}
    """
    Tactical signal briefing via active LLM provider (Gemini 3.8 Flash mid-tier by default).
    """
    from backend.app.graph.llm_client import active_provider, last_completion, provider_configured
    if not provider_configured():
        raise HTTPException(503, detail=f"{active_provider()} API key not configured")

    tickers = payload.get("tickers")
    if isinstance(tickers, list):
        tstr = ", ".join(str(x) for x in tickers)
    else:
        tstr = str(tickers or "N/A")

    user_block = (
        f"Action: {payload.get('action') or payload.get('type') or payload.get('signal') or 'N/A'}\n"
        f"Ticker: {payload.get('ticker') or tstr}\n"
        f"Actor: {payload.get('name') or payload.get('source') or 'Institutional'}\n"
        f"Detail: {payload.get('detail') or payload.get('logic') or payload.get('meaning') or 'N/A'}\n"
        f"Volume: {payload.get('size') or 'N/A'}\n"
        f"ID: {payload.get('slug') or payload.get('id') or 'N/A'}"
    )
    system = (
        "You are a macro-financial analyst for a quantitative desk. "
        "Analyze the signal: order flow / gamma / positioning context, risks, and catalysts. "
        "Concise bullets; no grounding URLs required."
    )
    model = NEMOTRON_MODEL
    try:
        text = await _openrouter_post_async(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_block},
            ],
            model=model,
            max_tokens=1200,
            timeout=45.0,
            tier="mid",
        )
        if not text or not text.strip():
            raise ValueError("empty LLM content")
        meta = last_completion()
        return {
            "analysis": text.strip(),
            "provider": meta.get("provider") or active_provider(),
            "model": meta.get("model") or model,
            "tier": meta.get("tier") or "mid",
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.error("signal-brief LLM failed: %s", e)
        raise HTTPException(502, detail=str(e)) from e
