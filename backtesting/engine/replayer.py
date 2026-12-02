import pandas as pd
from typing import List, Dict, Any
from datetime import datetime

from .data.market_data import MarketDataProvider
from .data.context_data import ContextDataProvider
from .registry import DetectorRegistry
from backtesting.simulation.base_detector import BaseDetector, Signal, TradeResult
from live_monitoring.core.signal_generator import SignalGenerator
from core.ultra_institutional_engine import InstitutionalContext

class SessionReplayer:
    """
    Core engine for replaying a specific trading session.
    It feeds 1m OHLC data into active detectors bar-by-bar, simulating the live environment.
    """
    
    def __init__(self, symbols: List[str] = None):
        self.symbols = symbols or ["SPY", "QQQ"]
        
        self.market_provider = MarketDataProvider()
        self.context_provider = ContextDataProvider()
        
        self.registry = DetectorRegistry()
        self.registry.load_all()
        
        # Instantiate SignalGenerator strictly for the kill shot hook
        self.signal_generator = SignalGenerator(use_narrative=True)
        
    def replay_session(self, date_str: str, fast_pit: bool = False) -> Dict[str, Any]:
        """
        Replays the given date bar-by-bar over all active detectors.
        When fast_pit=True (used by HTTP /signals/replay?date=...), uses stored PIT context
        instead of launching live RSS/Diffbot/Tavily/Cohere web crawls.
        """
        print(f"\n{'='*60}")
        print(f"🔄 SESSION REPLAY: {date_str}")
        print(f"{'='*60}")
        self.registry.print_status()
        
        # 1. Load context
        dp_snap = self.context_provider.get_dp_snapshot(date_str)
        if fast_pit:
            narrative = self.context_provider.get_narrative_context(date_str)
        else:
            from live_monitoring.enrichment.narrative_engine import run_narrative_engine
            try:
                print("\n🧠 SYNTHESIZING LIVE NARRATIVE FOR SESSION REPLAY...")
                narrative = run_narrative_engine(self.symbols[0], date_str, verbose=False)
            except Exception as e:
                print(f"  ❌ Narrative Engine failed: {e}")
                narrative = self.context_provider.get_narrative_context(date_str)
            
        market_ctx = self.market_provider.get_market_context(date_str)
        
        print(f"\n📊 PRE-MARKET CONTEXT (Simulated)")
        print(f"  VIX: {market_ctx['vix']} | Trend: {market_ctx['direction']}")
        print(f"  Narrative: {narrative.get('direction', 'UNKNOWN')} | Conviction: {narrative.get('conviction', 'LOW')}")
        print(f"  Dark Pool Alerts (09:00): {dp_snap.get('alerts', 0)}")
        
        all_raw_signals = []
        all_raw_trades = []
        all_signals = []
        all_trades = []
        vetoed_signals = []
        
        # Build InstitutionalContext from context snapshot for the kill shots
        inst_context = InstitutionalContext(
            symbol="",
            date=date_str,
            dp_battlegrounds=dp_snap.get("levels", []),
            dp_total_volume=dp_snap.get("total_volume", 0),
            dp_buy_sell_ratio=dp_snap.get("buy_sell_ratio", 1.0),
            dp_avg_print_size=0.0,
            dark_pool_pct=dp_snap.get("pct", 50.0),
            short_volume_pct=0.0,
            short_interest=0,
            days_to_cover=0.0,
            borrow_fee_rate=0.0,
            max_pain=0.0,
            put_call_ratio=1.0,
            total_option_oi=0,
            institutional_buying_pressure=0.5,
            squeeze_potential=0.5,
            gamma_pressure=market_ctx.get("gex_proxy", 0.5),
        )
        setattr(inst_context, "_historical_pit_replay", True)
        raw_divergences = narrative.get("divergences")
        if isinstance(raw_divergences, list) and raw_divergences:
            inst_context.narrative = type('NarrativeMock', (), {
                'thesis': narrative.get('thesis', ''),
                'conviction': narrative.get('conviction', 'NONE'),
                'divergences': raw_divergences,
            })
        elif narrative.get("conviction") == "HIGH" and narrative.get("thesis"):
            inst_context.narrative = type('NarrativeMock', (), {
                'thesis': narrative.get('thesis', ''),
                'conviction': 'HIGH',
                'divergences': [{'severity': 'HIGH'}],
            })
        
        # 2. Replay loop over symbols
        for symbol in self.symbols:
            # 1m OHLC isolated to this specific date
            data = self.market_provider.get_historical_bars(symbol, date_str, interval="1m")
            if data.empty:
                print(f"  ⚠️ No 1m data found for {symbol} on {date_str}. Skipping.")
                continue
                
            print(f"\n▶️ REPLAYING: {symbol} ({len(data)} bars)")
            
            # 3. Bar-by-bar evaluation 
            for name, detector in self.registry.get_all().items():
                try:
                    signals = detector.detect_signals(symbol, data)
                    for sig in signals:
                        setattr(sig, "_detector_name", name)
                    all_raw_signals.extend(signals)

                    # Simulate raw detector trades (unfiltered bar-by-bar ground truth)
                    for sig in signals:
                        r_idx = _find_bar_idx(data, sig.timestamp)
                        if r_idx is not None:
                            r_trade = detector.simulate_trade(sig, data, r_idx)
                            setattr(r_trade, "_detector_name", name)
                            all_raw_trades.append(r_trade)
                    
                    # RUN ALPHA'S KILL SHOTS per-signal using PIT entry_price (NO end-of-day lookahead!)
                    inst_context.symbol = symbol
                    valid_signals = []
                    for sig in signals:
                        pit_price = float(sig.entry_price) if getattr(sig, "entry_price", 0) else float(data["Close"].iloc[0])
                        passed = self.signal_generator._apply_holistic_kill_shots(
                            symbol, pit_price, inst_context, [sig]
                        )
                        if passed:
                            valid_signals.extend(passed)
                        else:
                            vetoed_signals.append({
                                "symbol": sig.symbol,
                                "detector": name,
                                "signal_type": getattr(sig, "signal_type", name),
                                "direction": sig.direction,
                                "timestamp": sig.timestamp.isoformat() if hasattr(sig.timestamp, "isoformat") else str(sig.timestamp),
                                "entry_price": round(float(sig.entry_price), 2),
                            })
                    
                    all_signals.extend(valid_signals)
                    
                    # Convert to trades for the VALID signals only
                    for signal in valid_signals:
                        entry_idx = _find_bar_idx(data, signal.timestamp)
                        if entry_idx is not None:
                            trade = detector.simulate_trade(signal, data, entry_idx)
                            setattr(trade, "_detector_name", name)
                            
                            # Attach Narrative context AND Divergence to the trade for reporting
                            if hasattr(inst_context, 'narrative') and inst_context.narrative is not None:
                                trade._narrative_thesis = inst_context.narrative.thesis
                                trade._narrative_conviction = inst_context.narrative.conviction
                            else:
                                trade._narrative_thesis = narrative.get("thesis") or "No narrative available."
                                trade._narrative_conviction = narrative.get("conviction") or "NONE"
                                
                            trade._divergence_score = getattr(signal, 'divergence_score', 0)
                            trade._is_paper_trade = getattr(signal, 'is_paper_trade', False)
                            
                            all_trades.append(trade)
                            
                except Exception as e:
                    import traceback
                    print(f"  ❌ {name} detector failed on {symbol}: {e}")
                    traceback.print_exc()
                    
        # RUN MISSION WALLET HOOK
        from live_monitoring.core.mission_wallet import MissionWallet
        wallet = MissionWallet()
        net_pnl = sum([t.pnl_pct for t in all_trades])
        donation_usd = wallet.record(date_str, net_pnl, len(all_trades))
                    
        # 4. Compile results structure identical to DailyBacktestResult + raw bar-by-bar audit
        compiled = self._compile_daily_results(date_str, market_ctx, all_signals, all_trades, donation_usd)
        raw_wins = len([t for t in all_raw_trades if t.outcome == "WIN"])
        raw_losses = len([t for t in all_raw_trades if t.outcome == "LOSS"])
        compiled["raw_detector_summary"] = {
            "raw_signals_count": len(all_raw_signals),
            "raw_trades_count": len(all_raw_trades),
            "raw_wins": raw_wins,
            "raw_losses": raw_losses,
            "raw_win_rate": round((raw_wins / (raw_wins + raw_losses) * 100), 1) if (raw_wins + raw_losses) > 0 else 0.0,
            "raw_total_pnl": round(sum(t.pnl_pct for t in all_raw_trades), 2),
            "vetoed_by_kill_shots_count": len(vetoed_signals),
            "vetoed_signals": vetoed_signals[:50],
            "loaded_detectors": list(self.registry.get_all().keys()),
            "skipped_detectors": dict(self.registry._failed_loads),
        }
        return compiled
        
    def _compile_daily_results(self, date_str: str, market_ctx: Dict, signals: List[Signal], trades: List[TradeResult], donation_usd: float = 0.0) -> Dict[str, Any]:
        """
        Groups the flat list of trades back into the expected structure.
        """
        wins = len([t for t in trades if t.outcome == "WIN"])
        losses = len([t for t in trades if t.outcome == "LOSS"])
        pnl = sum([t.pnl_pct for t in trades])
        
        return {
            "date": date_str,
            "market_direction": market_ctx["direction"],
            "vix": market_ctx["vix"],
            "total_signals": len(signals),
            "total_trades": len(trades),
            "total_wins": wins,
            "total_losses": losses,
            "win_rate": (wins / len(trades) * 100) if trades else 0,
            "total_pnl": pnl,
            "mission_wallet_donation_usd": donation_usd,
            "trades": [
                {
                    "symbol": t.signal.symbol,
                    "detector": getattr(t, "_detector_name", getattr(t.signal, "_detector_name", "unknown")),
                    "signal_type": getattr(t.signal, "signal_type", "unknown"),
                    "timestamp": t.signal.timestamp.isoformat() if hasattr(t.signal.timestamp, "isoformat") else str(t.signal.timestamp),
                    "direction": t.signal.direction,
                    "entry_price": round(float(t.signal.entry_price), 2),
                    "exit_price": round(float(t.exit_price), 2),
                    "pnl_pct": round(float(t.pnl_pct), 2),
                    "outcome": t.outcome,
                    "narrative_conviction": getattr(t, '_narrative_conviction', 'NONE'),
                    "narrative_thesis": getattr(t, '_narrative_thesis', ''),
                    "divergence_score": getattr(t, '_divergence_score', 0),
                    "is_paper_trade": getattr(t, '_is_paper_trade', False)
                } 
                for t in trades
            ]
        }

def _find_bar_idx(data: pd.DataFrame, target_time: datetime) -> int:
    """Helper to match a signal timestamp to the closest dataframe index."""
    for i, idx in enumerate(data.index):
        if hasattr(idx, 'timestamp') and idx >= target_time:
            return i
    return None
