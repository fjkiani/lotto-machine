"""
Squeeze Checker - Detects short squeeze opportunities.

Extracted from unified_monitor.py for modularity.

This checker uses dynamic discovery to find high short interest stocks
and analyzes them for squeeze potential. Seeds candidates from AXLFI
short-interest leaderboard + fails-to-deliver when available.
"""

import logging
from datetime import datetime
from typing import List, Optional, Set, Any, Dict

from .base_checker import BaseChecker, CheckerAlert

logger = logging.getLogger(__name__)

# Static fallback when AXLFI SI feeds are empty / unavailable
_DEFAULT_SQUEEZE_WATCHLIST = [
    "GME", "AMC", "BBBY", "CLOV", "SPCE", "PLTR", "SOFI", "RIVN", "LCID", "NIO",
]


def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("data", "rows", "leaderboard", "fails", "tickers", "results"):
        rows = payload.get(key)
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    return []


def _row_ticker(row: Dict[str, Any]) -> Optional[str]:
    for key in ("ticker", "symbol", "Ticker", "Symbol"):
        val = row.get(key)
        if val:
            return str(val).upper().strip()
    return None


def _ftd_flags(row: Dict[str, Any]) -> Dict[str, Any]:
    """Detect spike / persistent FTD characteristics from AXLFI fails row."""
    spike = False
    persistent = False
    ratio = None
    for key in ("spike", "is_spike", "ftd_spike", "spike_flag"):
        if row.get(key) in (True, 1, "1", "true", "TRUE", "yes"):
            spike = True
    for key in ("persistent", "is_persistent", "ftd_persistent", "chronic"):
        if row.get(key) in (True, 1, "1", "true", "TRUE", "yes"):
            persistent = True
    for key in ("spike_ratio", "ftd_spike_ratio", "ratio", "fails_ratio"):
        try:
            if row.get(key) is not None:
                ratio = float(row[key])
                if ratio >= 1.5:
                    spike = True
                break
        except (TypeError, ValueError):
            continue
    # Heuristic: elevated fail quantity vs avg
    try:
        qty = float(row.get("fails") or row.get("ftd_quantity") or row.get("quantity") or 0)
        avg = float(row.get("avg_fails") or row.get("ftd_avg") or 0)
        if avg > 0 and qty / avg >= 1.5:
            spike = True
            ratio = qty / avg
        if row.get("days_to_cover") and float(row.get("days_to_cover") or 0) >= 5:
            persistent = True
    except (TypeError, ValueError):
        pass
    return {"spike": spike, "persistent": persistent, "ratio": ratio, "raw": row}


class SqueezeChecker(BaseChecker):
    """
    Checks for short squeeze setups using dynamic discovery.
    
    Responsibilities:
    - Seed candidates from AXLFI SI leaderboard + FTD fails
    - Dynamically discover high SI stocks via opportunity scanner
    - Run squeeze detector on candidates
    - Generate alerts for high-score signals (>=60)
    - Enrich FTD spike alerts when AXLFI fails show spike/persistent FTDs
    - Fallback to seed list if scanner / AXLFI unavailable
    """
    
    def __init__(
        self,
        alert_manager,
        squeeze_detector=None,
        opportunity_scanner=None,
        squeeze_candidates=None,
        unified_mode=False,
        confluence_gate=None,
        stockgrid_client=None,
    ):
        """
        Initialize Squeeze checker.
        
        Args:
            alert_manager: AlertManager instance for deduplication
            squeeze_detector: SqueezeDetector instance
            opportunity_scanner: OpportunityScanner instance for dynamic discovery
            squeeze_candidates: Seed list of squeeze candidates (fallback)
            unified_mode: If True, suppresses individual alerts
            confluence_gate: ConfluenceGate instance (blocks blind signals)
            stockgrid_client: Optional StockgridClient (injected for tests)
        """
        super().__init__(alert_manager, unified_mode)
        self.squeeze_detector = squeeze_detector
        self.opportunity_scanner = opportunity_scanner
        self.squeeze_candidates = squeeze_candidates or list(_DEFAULT_SQUEEZE_WATCHLIST)
        self.confluence_gate = confluence_gate
        self._client = stockgrid_client
        self._ftd_enrichment: Dict[str, Dict[str, Any]] = {}
    
    @property
    def name(self) -> str:
        """Return checker name for identification."""
        return "squeeze_checker"

    def _get_client(self):
        if self._client is not None:
            return self._client
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            self._client = StockgridClient(cache_ttl=300)
        except Exception as e:
            logger.warning(f"   ⚠️ StockgridClient unavailable for squeeze seeding: {e}")
            self._client = None
        return self._client

    def _seed_from_axlfi(self, limit: int = 15) -> Set[str]:
        """
        Seed candidates from get_short_interest_leaderboard + get_short_interest_fails.
        Also builds FTD enrichment map for spike/persistent flags.
        """
        client = self._get_client()
        seeded: Set[str] = set()
        self._ftd_enrichment = {}
        if not client:
            return seeded

        try:
            lb = client.get_short_interest_leaderboard()
            for row in _extract_rows(lb)[:limit]:
                ticker = _row_ticker(row)
                if ticker:
                    seeded.add(ticker)
        except Exception as e:
            logger.warning(f"   ⚠️ SI leaderboard seed failed: {e}")

        try:
            fails = client.get_short_interest_fails()
            for row in _extract_rows(fails)[:limit]:
                ticker = _row_ticker(row)
                if not ticker:
                    continue
                seeded.add(ticker)
                flags = _ftd_flags(row)
                if flags["spike"] or flags["persistent"]:
                    self._ftd_enrichment[ticker] = flags
        except Exception as e:
            logger.warning(f"   ⚠️ SI fails seed failed: {e}")

        if seeded:
            logger.info(
                f"   📡 AXLFI SI seed: {len(seeded)} tickers "
                f"({len(self._ftd_enrichment)} FTD spike/persistent)"
            )
        return seeded

    def _candidate_universe(self) -> Set[str]:
        """AXLFI seeds first; fall back to static watchlist when empty."""
        seeded = self._seed_from_axlfi(limit=15)
        if seeded:
            return seeded
        fallback = set(self.squeeze_candidates or _DEFAULT_SQUEEZE_WATCHLIST)
        logger.info(f"   📊 Using static watchlist fallback: {len(fallback)} candidates")
        return fallback

    def check(self) -> List[CheckerAlert]:
        """
        Check for short squeeze setups using dynamic discovery.
        
        Returns:
            List of CheckerAlert objects (empty if no signals)
        """
        if not self.squeeze_detector:
            return []
        
        logger.info("🔥 Checking for SQUEEZE setups (DYNAMIC DISCOVERY)...")
        
        try:
            alerts = []
            axlfi_seeds = self._candidate_universe()
            
            # STEP 1: DYNAMIC DISCOVERY - Use opportunity scanner to find ALL high SI stocks
            if self.opportunity_scanner:
                logger.info("   🔍 Running FULL dynamic squeeze scan...")
                try:
                    squeeze_opportunities = self.opportunity_scanner.scan_for_squeeze_candidates(
                        self.squeeze_detector,
                        min_score=55  # Slightly lower for discovery, will filter at 60 for alerts
                    )
                    
                    if squeeze_opportunities:
                        logger.info(f"   📡 Found {len(squeeze_opportunities)} squeeze candidates!")
                        for opp in squeeze_opportunities:
                            logger.info(f"      • {opp.symbol}: Score {opp.score:.0f} | SI: {opp.short_interest:.1f}%")
                    else:
                        logger.info("   📊 No squeeze candidates found above threshold")
                    
                    # Merge AXLFI seeds into opportunity symbols for coverage
                    seen = {getattr(o, "symbol", None) for o in (squeeze_opportunities or [])}
                    for symbol in axlfi_seeds:
                        if symbol not in seen:
                            try:
                                signal = self.squeeze_detector.analyze(symbol)
                                if signal and signal.score >= 55:
                                    # Lightweight adapter matching opportunity shape
                                    class _Opp:
                                        pass
                                    opp = _Opp()
                                    opp.symbol = symbol
                                    opp.score = signal.score
                                    opp.short_interest = getattr(signal, "short_interest_pct", 0)
                                    squeeze_opportunities = list(squeeze_opportunities or []) + [opp]
                            except Exception:
                                continue

                    # Process signals directly from scan results
                    for opp in squeeze_opportunities:
                        if opp.score >= 60:  # Alert threshold
                            # ═══ CONFLUENCE GATE ═══
                            gate_multiplier = 1.0
                            if self.confluence_gate:
                                gate_result = self.confluence_gate.should_fire(
                                    signal_direction="LONG",
                                    symbol=opp.symbol,
                                    raw_confidence=min(90, opp.score),
                                )
                                if gate_result.blocked:
                                    logger.warning(f"   ⛔ SQUEEZE BLOCKED: {opp.symbol} LONG — {gate_result.reason}")
                                    continue
                                gate_multiplier = gate_result.sizing_multiplier
                            # ═══ END GATE ═══
                            # Get full signal for detailed alert
                            signal = self.squeeze_detector.analyze(opp.symbol)
                            if signal:
                                alert = self._create_squeeze_alert(signal, gate_multiplier)
                                if alert:
                                    alerts.append(alert)
                    
                    return alerts  # Dynamic scan complete
                    
                except Exception as e:
                    logger.warning(f"   ⚠️ Dynamic scan failed, falling back to seed list: {e}")
            
            # FALLBACK: Use AXLFI seeds or static watchlist
            candidates_to_check = axlfi_seeds or set(self.squeeze_candidates or _DEFAULT_SQUEEZE_WATCHLIST)
            logger.info(f"   📊 Using seed list: {len(candidates_to_check)} candidates")
            
            # STEP 2: Run squeeze detector on all candidates
            for symbol in candidates_to_check:
                signal = self.squeeze_detector.analyze(symbol)
                
                if signal and signal.score >= 60:
                    # ═══ CONFLUENCE GATE ═══
                    gate_multiplier = 1.0
                    if self.confluence_gate:
                        gate_result = self.confluence_gate.should_fire(
                            signal_direction="LONG",
                            symbol=symbol,
                            raw_confidence=min(90, signal.score),
                        )
                        if gate_result.blocked:
                            logger.warning(f"   ⛔ SQUEEZE BLOCKED: {symbol} LONG — {gate_result.reason}")
                            continue
                        gate_multiplier = gate_result.sizing_multiplier
                    # ═══ END GATE ═══
                    alert = self._create_squeeze_alert(signal, gate_multiplier)
                    if alert:
                        alerts.append(alert)
            
            logger.info(f"   📊 Squeeze check complete: {len(alerts)} signals found")
            return alerts
                    
        except Exception as e:
            logger.error(f"   ❌ Squeeze check error: {e}")
            return []
    
    def _create_squeeze_alert(self, signal, multiplier: float = 1.0) -> Optional[CheckerAlert]:
        """Create a CheckerAlert from a squeeze signal."""
        # Check for duplicate alert
        alert_key = f"squeeze_{signal.symbol}_{datetime.now().strftime('%Y-%m-%d')}"
        if self.alert_manager.is_alert_duplicate(alert_key, cooldown_minutes=60):
            logger.debug(f"   ⏭️ Skipping duplicate squeeze alert for {signal.symbol}")
            return None
        
        # Create Discord embed
        score_color = 3066993 if signal.score >= 80 else 16776960  # Green if high, yellow otherwise
        
        ftd_value = f"{signal.ftd_spike_ratio:.1f}x ({signal.ftd_score:.0f} pts)"
        ftd_extra = self._ftd_enrichment.get(str(signal.symbol).upper())
        if ftd_extra:
            tags = []
            if ftd_extra.get("spike"):
                tags.append("AXLFI SPIKE")
            if ftd_extra.get("persistent"):
                tags.append("PERSISTENT")
            if ftd_extra.get("ratio") is not None:
                tags.append(f"fails {ftd_extra['ratio']:.1f}x")
            if tags:
                ftd_value = f"{ftd_value} · {' / '.join(tags)}"

        embed = {
            "title": f"🔥 SQUEEZE SETUP: {signal.symbol}",
            "color": score_color,
            "description": f"**Score: {signal.score:.0f}/100** | Short Interest {signal.short_interest_pct:.1f}%",
            "fields": [
                {"name": "📊 SI%", "value": f"{signal.short_interest_pct:.1f}% ({signal.si_score:.0f} pts)", "inline": True},
                {"name": "💰 Borrow Fee", "value": f"{signal.borrow_fee_pct:.1f}% ({signal.borrow_fee_score:.0f} pts)", "inline": True},
                {"name": "📈 FTD Spike", "value": ftd_value, "inline": True},
                {"name": "🔒 DP Buying", "value": f"{signal.dp_buying_pressure:.0%} ({signal.dp_support_score:.0f} pts)", "inline": True},
                {"name": "🎯 Entry", "value": f"${signal.entry_price:.2f}", "inline": True},
                {"name": "⚖️ Sizing", "value": f"{multiplier}x", "inline": True},
                {"name": "🛑 Stop", "value": f"${signal.stop_price:.2f}", "inline": True},
                {"name": "🚀 Target", "value": f"${signal.target_price:.2f}", "inline": True},
                {"name": "📐 R/R", "value": f"{signal.risk_reward_ratio:.1f}:1", "inline": True},
                {"name": "💡 Action", "value": "**LONG** (Squeeze Play)", "inline": True},
            ],
            "footer": {"text": f"Exploitation Phase 1 • Dynamic Squeeze Detection"},
            "timestamp": datetime.utcnow().isoformat()
        }
        
        # Add reasoning
        reasoning = list(signal.reasoning or [])
        if ftd_extra and (ftd_extra.get("spike") or ftd_extra.get("persistent")):
            reasoning = [
                f"AXLFI FTD enrichment: spike={ftd_extra.get('spike')} persistent={ftd_extra.get('persistent')}"
            ] + reasoning
        if reasoning:
            embed["fields"].append({
                "name": "📝 Reasoning",
                "value": "\n".join([f"• {r}" for r in reasoning[:3]]),
                "inline": False
            })
        
        # Add warnings
        if signal.warnings:
            embed["fields"].append({
                "name": "⚠️ Warnings",
                "value": "\n".join([f"• {w}" for w in signal.warnings[:3]]),
                "inline": False
            })
        
        content = f"🔥 **SQUEEZE ALERT** 🔥 | {signal.symbol} Score: {signal.score:.0f}/100"
        if ftd_extra and ftd_extra.get("spike"):
            content += " | AXLFI FTD SPIKE"
        
        self.alert_manager.add_alert_to_history(alert_key)
        logger.info(f"   🔥 Squeeze signal sent for {signal.symbol}!")
        
        return CheckerAlert(
            embed=embed,
            content=content,
            alert_type="squeeze_signal",
            source="squeeze_checker",
            symbol=signal.symbol
        )
