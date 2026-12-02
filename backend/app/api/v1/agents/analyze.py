"""POST /agents/{agent_name}/analyze."""
import logging

from fastapi import Depends, HTTPException

from backend.app.core.dependencies import get_monitor_bridge, get_redis
from backend.app.integrations.unified_monitor_bridge import MonitorBridge

from .common import AgentAnalysisRequest, get_agent
from .router import router

logger = logging.getLogger(__name__)

@router.post("/agents/{agent_name}/analyze")
async def analyze_with_agent(
    agent_name: str,
    request: AgentAnalysisRequest,
    monitor_bridge: MonitorBridge = Depends(get_monitor_bridge),
    redis_client = Depends(get_redis)
):
    """
    Analyze data with a specific savage agent
    
    Request body:
    {
        "symbol": "SPY",  # Optional
        "data": {...},  # Optional - domain-specific data
        "context": {...}  # Optional - additional context
    }
    """
    agent = get_agent(agent_name, monitor_bridge, redis_client)
    
    # Get actual data from monitor bridge if not provided
    data = request.data or {}
    if not data:
        # Fetch from monitor bridge based on agent type
        if agent_name == "market":
            # Fetch market data
            market_data = monitor_bridge.get_market_data(request.symbol or "SPY")
            if market_data:
                data = market_data
            else:
                raise HTTPException(404, f"No market data available for {request.symbol}")
        
        elif agent_name == "signal":
            # Fetch signals
            signals = monitor_bridge.get_current_signals(request.symbol or "SPY")
            synthesis = monitor_bridge.get_synthesis_result()
            data = {
                "signals": signals,
                "synthesis": synthesis
            }
        
        elif agent_name == "darkpool":
            # Fetch DP data
            symbol = request.symbol or "SPY"
            levels = monitor_bridge.get_dp_levels(symbol)
            current_price = 0.0
            market_data = monitor_bridge.get_market_data(symbol)
            if market_data:
                current_price = market_data.get('price', 0.0)
            
            data = {
                "levels": levels,
                "prints": [],  # TODO: Fetch actual prints
                "battlegrounds": [],  # TODO: Fetch actual battlegrounds
                "summary": {
                    "buying_pressure": 0,  # TODO: Calculate from data
                    "dp_percent": 0,  # TODO: Calculate from data
                    "total_volume": 0  # TODO: Calculate from data
                },
                "symbol": symbol,
                "current_price": current_price
            }
        
        elif agent_name == "gamma":
            # Fetch gamma data
            symbol = request.symbol or "SPY"
            gamma_data = monitor_bridge.get_gamma_data(symbol)
            if gamma_data:
                data = gamma_data
            else:
                raise HTTPException(404, f"No gamma data available for {symbol}")
        
        elif agent_name == "squeeze":
            # Fetch squeeze data
            symbol = request.symbol or "SPY"
            squeeze_data = monitor_bridge.get_squeeze_data(symbol)
            if squeeze_data:
                data = squeeze_data
            else:
                raise HTTPException(404, f"No squeeze data available for {symbol}")
        
        elif agent_name == "options":
            # Fetch options data
            symbol = request.symbol or "SPY"
            options_data = monitor_bridge.get_options_data(symbol)
            if options_data:
                data = options_data
            else:
                raise HTTPException(404, f"No options data available for {symbol}")
        
        elif agent_name == "reddit":
            # Fetch Reddit data
            symbol = request.symbol or "SPY"
            reddit_data = monitor_bridge.get_reddit_data(symbol)
            if reddit_data:
                data = {
                    "symbol": symbol,
                    "reddit_data": reddit_data
                }
            else:
                # Return empty data if not available
                data = {
                    "symbol": symbol,
                    "reddit_data": {
                        "mentions": 0,
                        "sentiment": "NEUTRAL",
                        "score": 0,
                        "signal_type": "NONE"
                    }
                }
        
        elif agent_name == "macro":
            # Fetch macro data
            macro_data = monitor_bridge.get_macro_data()
            if macro_data:
                data = macro_data
            else:
                raise HTTPException(404, "No macro data available")
    
    context = request.context or {}
    
    # Add synthesis to context if available
    if not context.get('synthesis_result'):
        synthesis = monitor_bridge.get_synthesis_result()
        if synthesis:
            context['synthesis_result'] = synthesis
    
    # Analyze
    try:
        insight = agent.analyze(data, context)
        return insight
    except Exception as e:
        logger.error(f"Error in agent analysis: {e}", exc_info=True)
