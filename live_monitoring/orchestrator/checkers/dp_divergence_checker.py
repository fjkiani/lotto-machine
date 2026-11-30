"""
DP Divergence Checker — DP level confluence + options divergence (contrarian).

Legacy marketing claimed 89.8% bounce WR; production tier is UNPROVEN_BOUNCE_ARTIFACT
until Round-3-style OOS confirms.

Modes:
1. DP CONFLUENCE (SPY/QQQ): trade with nearby DP levels
2. OPTIONS DIVERGENCE (single names): trade against options/DP disagreement

Author: Zo (Alpha's AI)
Date: 2025-12-25
Status: PRODUCTION — edge evidence tier UNPROVEN_BOUNCE_ARTIFACT

Architecture:
  dp_signal_models.py  → DPDivergenceSignal dataclass + config constants
  dp_signal_analyzer.py → Pure analysis functions (bias, confluence, divergence, stats)
  dp_divergence_checker.py → This file: orchestrator (check loop, cooldown, alerts)
"""

import os
import logging
from datetime import datetime, timedelta

# S2.1: Multi-day DP trend analysis
try:
    from live_monitoring.dp_learning.dp_trend_analyzer import DPTrendAnalyzer
    _HAS_TREND_ANALYZER = True
except ImportError:
    _HAS_TREND_ANALYZER = False

# S2.4: Cached price context
try:
    from live_monitoring.enrichment.price_context_provider import PriceContextProvider
    _HAS_PRICE_CONTEXT = True
except ImportError:
    _HAS_PRICE_CONTEXT = False

from typing import List, Dict, Optional

from .base_checker import BaseChecker, CheckerAlert
from .dp_signal_models import DPDivergenceSignal, DP_SIGNAL_CONFIG, DP_EDGE_EVIDENCE_TIER
from .dp_signal_analyzer import (
    calculate_dp_bias,
    generate_confluence_signal,
    check_options_divergence,
    get_dp_learning_stats,
)

logger = logging.getLogger(__name__)


class DPDivergenceChecker(BaseChecker):
    """
    DP level interaction checker (UNPROVEN_BOUNCE_ARTIFACT on historical bounce WR).

    EXPLOITATION MODES:
    1. DP_CONFLUENCE: trade bounces at DP levels (SPY/QQQ)
    2. OPTIONS_DIVERGENCE: contrarian when options disagree with DP
    """

    edge_evidence_tier = DP_EDGE_EVIDENCE_TIER
    
    def __init__(
        self,
        alert_manager,
        chartexchange_client=None,
        options_client=None,
        symbols: List[str] = None,
        unified_mode: bool = False,
        learning_engine=None
    ):
        super().__init__(alert_manager, unified_mode)
        self.ce_client = chartexchange_client
        self.options_client = options_client
        self.symbols = symbols or ['SPY', 'QQQ']
        self.config = DP_SIGNAL_CONFIG
        self.learning_engine = learning_engine
        
        # S2.1: Multi-day trend analyzer
        self.trend_analyzer = DPTrendAnalyzer() if _HAS_TREND_ANALYZER else None
        
        # S2.4: Cached price context
        self.price_provider = PriceContextProvider() if _HAS_PRICE_CONTEXT else None
        
        # State tracking
        self.last_signals: Dict[str, datetime] = {}
        self.signal_cooldown = timedelta(minutes=30)
        
        if self.learning_engine:
            pattern_count = len(self.learning_engine.learner.patterns)
            logger.info(f"🧠 DPDivergenceChecker wired with PatternLearner ({pattern_count} patterns)")
        else:
            logger.info("⚠️ DPDivergenceChecker running WITHOUT PatternLearner predictions")
    
    @property
    def name(self) -> str:
        return "dp_divergence_checker"
    
    # ── Main check loop ─────────────────────────────────────────────────
    
    def check(self) -> List[CheckerAlert]:
        """
        Run DP divergence analysis and generate signals.
        
        Returns:
            List of CheckerAlert objects
        """
        alerts = []
        
        if not self.ce_client:
            logger.warning("No ChartExchange client - skipping DP divergence check")
            return alerts
        
        logger.info("🔥 Running DP Divergence Check (tier=%s)...", DP_EDGE_EVIDENCE_TIER)
        
        try:
            # Get yesterday's date (T+1 DP data)
            yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
            
            for symbol in self.symbols:
                signal = self._analyze_symbol(symbol, yesterday)
                
                if signal and self._passes_cooldown(signal):
                    # ── Gate check: route through ConfluenceGate ──
                    gate_multiplier = 1.0
                    try:
                        from live_monitoring.orchestrator.confluence_gate import ConfluenceGate
                        gate = ConfluenceGate()
                        gate_result = gate.should_fire(
                            signal_direction=signal.direction.upper(),
                            symbol=signal.symbol,
                            raw_confidence=signal.confidence,
                        )
                        if gate_result.blocked:
                            logger.info(f"   ⛔ Gate blocked {signal.symbol} {signal.direction}: {gate_result.reason}")
                            continue
                        gate_multiplier = gate_result.sizing_multiplier
                        regime_kill = int(getattr(signal, "regime_kill_count", 0) or 0)
                        if regime_kill >= 3:
                            try:
                                from backend.app.signals.high_vix_regime_engine import (
                                    apply_triple_kill_sizing,
                                )

                                sk = apply_triple_kill_sizing(regime_kill)
                                if sk.get("no_trade"):
                                    logger.info(
                                        "   ⛔ triple_kill sizing blocks %s %s",
                                        signal.symbol,
                                        signal.direction,
                                    )
                                    continue
                                gate_multiplier = min(
                                    gate_multiplier, float(sk["recommended_size"])
                                )
                            except Exception as sk_exc:
                                logger.debug("triple_kill sizing skipped: %s", sk_exc)
                    except Exception as e:
                        logger.debug(f"Gate check skipped for {signal.symbol}: {e}")

                    # ── Phase 1: Enrich with pattern prediction ──
                    prediction = self._get_prediction(signal)
                    # ── S2.1: Enrich with multi-day trend ──
                    trend_data = self._get_trend_enrichment(symbol)
                    # ── S2.4: Enrich with price context ──
                    price_ctx = self._get_price_context(symbol)
                    alert = self._create_alert(signal, prediction=prediction, trend_data=trend_data, price_ctx=price_ctx, multiplier=gate_multiplier)
                    alerts.append(alert)
                    self._record_signal(signal)
            
            if alerts:
                logger.info(f"   ✅ Generated {len(alerts)} DP divergence signals")
            else:
                logger.info("   📊 No actionable signals (waiting for setup)")
                
        except Exception as e:
            logger.error(f"   ❌ DP divergence check error: {e}")
        
        return alerts
    
    # ── Symbol analysis (routes to confluence or divergence) ────────────
    
    def _analyze_symbol(self, symbol: str, date: str) -> Optional[DPDivergenceSignal]:
        """
        Analyze a symbol for DP confluence or divergence opportunities.
        """
        try:
            # Get DP levels from data source
            dp_levels = self.ce_client.get_dark_pool_levels(symbol, date)
            if not dp_levels:
                return None
            
            # Get current price
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            hist = ticker.history(period='1d', interval='1m')
            if hist.empty:
                return None
            
            current_price = float(hist['Close'].iloc[-1])
            
            # Analyze DP bias (pure function)
            dp_bias, dp_strength, nearest_level = calculate_dp_bias(
                dp_levels, current_price, self.config
            )
            
            if dp_bias == 'NEUTRAL':
                return None
            
            # For SPY/QQQ, use DP confluence (bounce WR = UNPROVEN_BOUNCE_ARTIFACT)
            if symbol in ['SPY', 'QQQ']:
                return generate_confluence_signal(
                    symbol, current_price, dp_bias, dp_strength,
                    nearest_level, self.config,
                )
            
            # For other symbols, check for options divergence
            return check_options_divergence(
                symbol, current_price, dp_bias, dp_strength,
                nearest_level, self.options_client, self.config,
            )
            
        except Exception as e:
            logger.debug(f"Error analyzing {symbol}: {e}")
            return None
    
    # ── Cooldown ────────────────────────────────────────────────────────
    
    def _passes_cooldown(self, signal: DPDivergenceSignal) -> bool:
        """Check if signal passes cooldown."""
        key = f"{signal.symbol}_{signal.signal_type}_{signal.direction}"
        last_time = self.last_signals.get(key)
        
        if last_time and datetime.now() - last_time < self.signal_cooldown:
            return False
        return True
    
    def _record_signal(self, signal: DPDivergenceSignal):
        """Record signal for cooldown tracking."""
        key = f"{signal.symbol}_{signal.signal_type}_{signal.direction}"
        self.last_signals[key] = datetime.now()
    
    # ── S2.1: Multi-day trend enrichment ────────────────────────────────

    def _get_trend_enrichment(self, symbol: str) -> Optional[Dict]:
        """Get multi-day DP trend data from DPTrendAnalyzer."""
        if not self.trend_analyzer:
            return None
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            sg = StockgridClient()
            raw = sg.get_ticker_detail_raw(symbol, window=30)
            if raw:
                self.trend_analyzer.ingest_stockgrid_data(symbol, raw)
            analysis = self.trend_analyzer.analyze(symbol)
            if analysis.get('has_data'):
                logger.info(f"📊 Trend enrichment for {symbol}: 5d_cum={analysis.get('cumulative_5d', 0):+,.0f} "
                            f"divergence={analysis.get('has_divergence')}")
                return analysis
        except Exception as e:
            logger.warning(f"⚠️ Trend enrichment failed for {symbol}: {e}")
        return None

    # ── S2.4: Price context enrichment ──────────────────────────────────

    def _get_price_context(self, symbol: str) -> Optional[Dict]:
        """Get cached price context for the symbol."""
        if not self.price_provider:
            return None
        try:
            ctx = self.price_provider.get_context(symbol)
            if ctx.get('has_data'):
                return ctx
        except Exception as e:
            logger.warning(f"⚠️ Price context failed for {symbol}: {e}")
        return None

    # ── Pattern prediction (Phase 1) ─────────────────────────────────────
    
    def _get_prediction(self, signal: DPDivergenceSignal) -> Optional[Dict]:
        """Get pattern-based prediction for this signal."""
        if not self.learning_engine:
            return None
        try:
            level_type = 'RESISTANCE' if signal.dp_bias == 'BEARISH' else 'SUPPORT'
            approach = 'FROM_BELOW' if signal.dp_bias == 'BULLISH' else 'FROM_ABOVE'
            pred = self.learning_engine.learner.predict_from_context(
                level_type=level_type,
                approach_direction=approach
            )
            logger.info(f"🧠 Pattern prediction for {signal.symbol}: {pred['predicted_outcome']} "
                       f"(bounce={pred['bounce_probability']:.1%}, conf={pred['confidence']})")
            return pred
        except Exception as e:
            logger.warning(f"⚠️ Pattern prediction failed: {e}")
            return None
    
    # ── Alert formatting ────────────────────────────────────────────────
    
    def _create_alert(self, signal: DPDivergenceSignal, prediction: Dict = None, trend_data: Dict = None, price_ctx: Dict = None, multiplier: float = 1.0) -> CheckerAlert:
        """Create a CheckerAlert from a signal."""
        
        # Different colors for different signal types
        if signal.signal_type == 'DP_CONFLUENCE':
            color = 0x00FF88
            emoji = "🎯"
            title = f"{emoji} DP CONFLUENCE: {signal.symbol} {signal.direction}"
        else:
            color = 0xFF9500  # Orange for divergence
            emoji = "⚡"
            title = f"{emoji} OPTIONS DIVERGENCE: {signal.symbol} {signal.direction}"
        
        embed = {
            "title": title,
            "color": color,
            "description": signal.reasoning,
            "fields": [
                {
                    "name": "📊 Entry",
                    "value": f"${signal.entry_price:.2f}",
                    "inline": True
                },
                {
                    "name": "⚖️ Sizing",
                    "value": f"{multiplier}x",
                    "inline": True
                },
                {
                    "name": "🛑 Stop",
                    "value": f"-{signal.stop_pct:.2f}%",
                    "inline": True
                },
                {
                    "name": "🎯 Target",
                    "value": f"+{signal.target_pct:.2f}%",
                    "inline": True
                },
                {
                    "name": "💪 Confidence",
                    "value": f"{signal.confidence}%",
                    "inline": True
                },
                {
                    "name": "📈 DP Bias",
                    "value": f"{signal.dp_bias} ({signal.dp_strength:.0%})",
                    "inline": True
                },
            ],
            "footer": {
                "text": f"Type: {signal.signal_type} | Edge tier: {DP_EDGE_EVIDENCE_TIER}"
            },
            "timestamp": datetime.utcnow().isoformat()
        }
        
        if signal.options_bias:
            embed["fields"].append({
                "name": "📉 Options Bias",
                "value": signal.options_bias,
                "inline": True
            })
        
        # S2.1: Add multi-day trend data to embed
        if trend_data and trend_data.get('has_data'):
            trend_lines = []
            trend_lines.append(f"5d Cumulative: {trend_data.get('cumulative_5d', 0):+,.0f}")
            trend_lines.append(f"20d Avg: {trend_data.get('rolling_avg_20d', 0):+,.0f}")
            trend_lines.append(f"Acceleration: {trend_data.get('acceleration', 0):+,.0f}")
            trend_lines.append(f"Short Vol 5d: {trend_data.get('short_volume_pct_5d', 0)}%")
            if trend_data.get('has_divergence'):
                trend_lines.append("🚨 DP ACCUMULATION DIVERGENCE (bullish)")
            if trend_data.get('has_reverse_divergence'):
                trend_lines.append("🚨 DP DISTRIBUTION DIVERGENCE (bearish)")
            for sig in trend_data.get('signals', []):
                trend_lines.append(f"Signal: {sig['type']} → {sig['direction']}")
            embed['fields'].append({
                'name': '📊 Multi-Day DP Trend',
                'value': '\n'.join(trend_lines),
                'inline': False,
            })

        # S2.4: Add price context to embed
        if price_ctx and price_ctx.get('has_data'):
            price_lines = [
                f"Price: ${price_ctx.get('current_price', 0)}",
                f"1d: {price_ctx.get('change_1d_pct', 'N/A')}%  |  5d: {price_ctx.get('change_5d_pct', 'N/A')}%",
                f"Volume: {price_ctx.get('volume_ratio', 0)}x avg  |  Range: {price_ctx.get('range_position', 0):.0%}",
            ]
            embed['fields'].append({
                'name': '💰 Price Context',
                'value': '\n'.join(price_lines),
                'inline': False,
            })

        # Phase 1: Add pattern prediction to embed
        if prediction:
            bounce = prediction.get('bounce_probability', 0)
            conf = prediction.get('confidence', 'N/A')
            outcome = prediction.get('predicted_outcome', 'N/A')
            patterns = prediction.get('supporting_patterns', [])
            embed["fields"].append({
                "name": "🧠 Pattern Prediction",
                "value": f"{outcome} ({bounce:.0%} bounce, {conf} conf)\n"
                         f"Patterns: {', '.join(patterns[:3]) if patterns else 'none'}",
                "inline": False
            })
        
        content = f"🔥 **{signal.signal_type}**: {signal.symbol} {signal.direction} @ ${signal.entry_price:.2f} | {signal.confidence}% confidence"
        
        return CheckerAlert(
            embed=embed,
            content=content,
            alert_type="dp_divergence",
            source="dp_divergence_checker",
            symbol=signal.symbol
        )
    
    # ── Learning stats (delegates to pure function) ─────────────────────
    
    def get_dp_learning_stats(self) -> Dict:
        """Get statistics from dp_learning.db (UNPROVEN_BOUNCE_ARTIFACT bounce WR labels)."""
        return get_dp_learning_stats()
