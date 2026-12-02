"""Narrative brain routes + helpers."""
import logging
import threading
import time as _time
from datetime import datetime

from fastapi import Depends, HTTPException

from backend.app.core.dependencies import get_monitor_bridge, get_redis
from backend.app.integrations.unified_monitor_bridge import MonitorBridge

from .common import NarrativeAskRequest
from .router import router

logger = logging.getLogger(__name__)

# Cache for /agents/narrative/current — stale-while-revalidate pattern
_narrative_cache = {"result": None, "timestamp": 0, "computing": False}
_NARRATIVE_CACHE_TTL = 120  # Serve cached for 2 minutes

@router.get("/agents/narrative/current")
async def get_current_narrative(
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
    redis_client = Depends(get_redis)
):
    """
    Get current narrative brain synthesis.
    Uses stale-while-revalidate: returns cached result instantly,
    recomputes in background when stale.
    """
    now = _time.time()
    cached = _narrative_cache["result"]
    cache_age = now - _narrative_cache["timestamp"]

    # Return cached if fresh
    if cached and cache_age < _NARRATIVE_CACHE_TTL:
        return cached

    # Return stale cache immediately, trigger background refresh
    if cached and not _narrative_cache["computing"]:
        _narrative_cache["computing"] = True

        def _recompute():
            try:
                result = _compute_narrative(monitor_bridge)
                _narrative_cache["result"] = result
                _narrative_cache["timestamp"] = _time.time()
            except Exception as e:
                logger.error(f"Background narrative recompute failed: {e}")
            finally:
                _narrative_cache["computing"] = False

        threading.Thread(target=_recompute, daemon=True).start()
        return cached

    # No cache — compute synchronously (first request only)
    try:
        result = _compute_narrative(monitor_bridge)
        _narrative_cache["result"] = result
        _narrative_cache["timestamp"] = _time.time()
        return result
    except Exception as e:
        logger.error(f"Error synthesizing narrative: {e}", exc_info=True)
        raise HTTPException(500, f"Narrative synthesis failed: {str(e)}")


def _compute_narrative(monitor_bridge):
    """Heavy compute: gathers all data + LLM synthesis."""
    from backend.app.core.dependencies import get_savage_agents_service
    narrative_brain = get_savage_agents_service()

    symbol = "SPY"
    market_data = monitor_bridge.get_market_data(symbol)
    current_price = market_data.get('price', 0.0) if market_data else 0.0

    all_data = {
        "market": market_data,
        "signals": monitor_bridge.get_current_signals(symbol),
        "synthesis_result": monitor_bridge.get_synthesis_result(),
        "narrative_update": monitor_bridge.get_narrative_update(),
        "dp_data": {
            "levels": monitor_bridge.get_dp_levels(symbol),
            "prints": [],
            "battlegrounds": [],
            "summary": {},
            "symbol": symbol,
            "current_price": current_price
        },
        "gamma": monitor_bridge.get_gamma_data(symbol) or {},
        "squeeze": monitor_bridge.get_squeeze_data(symbol) or {},
        "options": monitor_bridge.get_options_data(symbol) or {},
        "reddit": {
            "symbol": symbol,
            "reddit_data": monitor_bridge.get_reddit_data(symbol) or {
                "mentions": 0,
                "sentiment": "NEUTRAL",
                "score": 0,
                "signal_type": "NONE"
            }
        },
        "macro": monitor_bridge.get_macro_data() or {}
    }

    return narrative_brain.synthesize(all_data)


@router.post("/agents/narrative/ask")
async def ask_narrative_brain(
    request: NarrativeAskRequest,
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
    redis_client = Depends(get_redis)
):
    """
    Ask the Narrative Brain a question
    
    Request body:
    {
        "question": "What's happening with SPY right now?"
    }
    """
    question = request.question
    if not question or not question.strip():
        raise HTTPException(400, "Question is required")
    
    # Use the service from dependencies (includes all agents)
    from backend.app.core.dependencies import get_savage_agents_service
    narrative_brain = get_savage_agents_service()
    
    # Gather current data
    symbol = "SPY"
    market_data = monitor_bridge.get_market_data(symbol)
    current_price = market_data.get('price', 0.0) if market_data else 0.0
    
    all_data = {
        "market": market_data,
        "signals": monitor_bridge.get_current_signals(symbol),
        "synthesis_result": monitor_bridge.get_synthesis_result(),
        "narrative_update": monitor_bridge.get_narrative_update(),
        "dp_data": {
            "levels": monitor_bridge.get_dp_levels(symbol),
            "prints": [],
            "battlegrounds": [],
            "summary": {},
            "symbol": symbol,
            "current_price": current_price
        },
        "gamma": monitor_bridge.get_gamma_data(symbol) or {},
        "squeeze": monitor_bridge.get_squeeze_data(symbol) or {},
        "options": monitor_bridge.get_options_data(symbol) or {},
        "reddit": {
            "symbol": symbol,
            "reddit_data": monitor_bridge.get_reddit_data(symbol) or {
                "mentions": 0,
                "sentiment": "NEUTRAL",
                "score": 0,
                "signal_type": "NONE"
            }
        },
        "macro": monitor_bridge.get_macro_data() or {}
    }
    
    # Build question prompt
    from src.data.llm_api import query_llm_savage
    
    # Format all data for prompt
    data_summary = f"""
Market Data: {all_data.get('market', {})}
Signals: {len(all_data.get('signals', []))} active
Synthesis: {all_data.get('synthesis_result', {})}
Narrative: {all_data.get('narrative_update', {})}
"""
    
    prompt = f"""You are the Narrative Brain - the master savage intelligence agent.

USER QUESTION: {question}

CURRENT MARKET DATA:
{data_summary}

YOUR MISSION:
Answer the user's question with brutal honesty. Use ALL available data.
Be specific. Reference numbers. Connect dots. Be actionable.

Answer:"""
    
    # Call savage LLM
    try:
        response = query_llm_savage(prompt, level="chained_pro")
        answer = response.get('response', '') if isinstance(response, dict) else str(response)
        
        return {
            "question": question,
            "answer": answer,
            "timestamp": datetime.now().isoformat(),
            "data_sources": list(all_data.keys())
        }
    except Exception as e:
        logger.error(f"Error asking narrative brain: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to answer question: {str(e)}")


@router.get("/narrative/memory")
async def get_narrative_memory():
    """
    Get cross-session narrative memory.

    Returns daily context, market regime, narrative chain, and recent events
    from the NarrativeMemory database — the data that persists across restarts.
    """
    try:
        from live_monitoring.agents.narrative_brain.narrative_brain import NarrativeMemory
        memory = NarrativeMemory()

        today = datetime.now().strftime('%Y-%m-%d')
        daily_context = memory.get_daily_context(today)
        regime = memory.get_market_regime(today)
        chain = memory.get_narrative_chain(days=7)
        recent_events = memory.get_recent_events(hours=24)
        recent_narratives = memory.get_recent_narratives(hours=24)
        sentiment = memory.get_sentiment_history(days=7)

        return {
            "daily_context": daily_context,
            "market_regime": regime,
            "narrative_chain": chain,
            "recent_events": recent_events,
            "recent_narratives": recent_narratives,
            "sentiment_history": sentiment,
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        logger.error(f"Error fetching narrative memory: {e}", exc_info=True)
        return {
            "daily_context": None,
            "market_regime": None,
            "narrative_chain": [],
            "recent_events": [],
            "recent_narratives": [],
            "sentiment_history": [],
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }


@router.get("/narrative/previous-session")
async def get_previous_session():
    """
    Get yesterday's session context for morning seeding.
    
    Returns daily context, market regime, and narrative chain from the previous day.
    This is the cross-session bridge — what the system remembers from yesterday.
    """
    try:
        from live_monitoring.agents.narrative_brain.narrative_brain import NarrativeBrain
        brain = NarrativeBrain()
        prev = brain.load_previous_session()

        if prev:
            return {
                "has_data": True,
                "daily_context": prev.get('daily_context'),
                "market_regime": prev.get('market_regime'),
                "narrative_chain": prev.get('narrative_chain', []),
                "timestamp": datetime.now().isoformat()
            }
        return {
            "has_data": False,
            "daily_context": None,
            "market_regime": None,
            "narrative_chain": [],
            "note": "No previous session data (first day or no data saved yesterday)",
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        logger.error(f"Error fetching previous session: {e}", exc_info=True)
        return {
            "has_data": False,
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }
