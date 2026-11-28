"""
Morning Brief Generator — Produces the trader's zero-click daily brief.

Reads from SignalIntelEngine + DP divergence flags.
Any ticker with SV% > 55 AND negative DP position trend = BLOCKED.
Only tickers that pass DP + signal confluence = APPROVED.

Output: morning_brief.json in /tmp/morning_briefs/YYYY-MM-DD.json
"""

import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date
from typing import Dict, Any, List, Tuple, Optional

logger = logging.getLogger(__name__)

BRIEF_DIR = "/tmp/morning_briefs"
CACHE_TTL_SECONDS = 300  # 5-minute cache TTL


class MorningBriefGeneratorAPI:
    """Generates the trader brief from SignalIntelEngine output."""

    def __init__(self):
        os.makedirs(BRIEF_DIR, exist_ok=True)

    def _is_cache_valid(self, brief_path: str) -> bool:
        """Check if cached brief is within TTL (5 minutes)."""
        if not os.path.exists(brief_path):
            return False
        try:
            mtime = os.path.getmtime(brief_path)
            age = time.time() - mtime
            if age < CACHE_TTL_SECONDS:
                logger.info(f"📋 Morning brief cache hit ({age:.0f}s old)")
                return True
            logger.info(f"📋 Morning brief cache expired ({age:.0f}s old > {CACHE_TTL_SECONDS}s TTL)")
        except Exception as e:
            logger.warning(f"Cache check failed: {e}")
        return False

    def generate(self, force: bool = False) -> Dict[str, Any]:
        """Generate today's brief. Returns the brief dict and writes to disk."""
        today = date.today().isoformat()
        brief_path = os.path.join(BRIEF_DIR, f"{today}.json")

        # If cache is valid and not forcing, return cached
        if not force and self._is_cache_valid(brief_path):
            with open(brief_path) as f:
                return json.load(f)

        # ── Stage 1: Get signal intel ────────────────────────────────
        from live_monitoring.enrichment.apis.signal_intel_engine import SignalIntelEngine
        engine = SignalIntelEngine()
        intel = engine.generate_report()

        # ── Stage 2: Get DP divergence for bull tickers (CONCURRENT) ──
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        client = StockgridClient(cache_ttl=120)

        bull_tickers = intel.get("bull_signals", {}).get("tickers", [])[:25]  # Top 25 max
        ticker_intel = intel.get("bull_signals", {}).get("intel", {})

        approved = []
        blocked = []

        def _enrich_ticker(t: str) -> Optional[Tuple[str, Tuple[str, Dict[str, Any]]]]:
            """Enrich a single ticker with live DP data. Thread-safe."""
            info = dict(ticker_intel.get(t, {}) or {})
            if not info:
                try:
                    dp_live = client.get_ticker_latest(t)
                    if dp_live:
                        sv_live = float(dp_live.short_volume_pct)
                        info = {
                            "sv_pct": round(sv_live, 1),
                            "dp_position_dollars": float(dp_live.dp_position_dollars),
                            "bias": (
                                "HEAVY_SHORT_VOL" if sv_live > 55
                                else "ELEVATED" if sv_live > 50
                                else "NEUTRAL" if sv_live > 45
                                else "LOW_SHORT_VOL_BULLISH"
                            ),
                        }
                except Exception:
                    pass

            if not info:
                return None

            sv = float(info.get("sv_pct", 50))
            dp_dollars = float(info.get("dp_position_dollars", 0))
            bias = info.get("bias", "UNKNOWN")

            # Fetch current price for penny-stock gating + share-to-dollar scaling validation
            current_price = None
            try:
                import yfinance as yf
                ticker_obj = yf.Ticker(t)
                hist = ticker_obj.history(period="5d")
                if len(hist) > 0:
                    current_price = float(hist["Close"].iloc[-1])
            except Exception:
                pass

            # Exclude sub-$2 penny/microcap reverse-split artifacts from institutional brief
            if current_price is not None and current_price < 2.0:
                return None

            # Check SV trend + compute realistic 5d net dollar flow when cumulative share series is inflated
            sv_rising = False
            recent_5d_net_dollars = None
            try:
                raw = client.get_ticker_detail_raw(t, window=5)
                sv_table = raw.get("individual_short_volume_table", {}) if raw else {}
                items = sv_table.get("data", []) if isinstance(sv_table, dict) else sv_table if isinstance(sv_table, list) else []
                sorted_items = sorted(items, key=lambda x: x.get("date", ""))
                if len(sorted_items) >= 2:
                    prev_sv = float(sorted_items[-2].get("short_volume_pct", sorted_items[-2].get("short_volume%", 0)) or 0)
                    curr_sv = float(sorted_items[-1].get("short_volume_pct", sorted_items[-1].get("short_volume%", 0)) or 0)
                    if prev_sv <= 1: prev_sv *= 100
                    if curr_sv <= 1: curr_sv *= 100
                    sv_rising = curr_sv > prev_sv + 2
                if sorted_items and current_price and current_price > 0:
                    net_shares_5d = sum(
                        float(r.get("total_volume", 0) or 0) - 2.0 * float(r.get("short_volume", 0) or 0)
                        for r in sorted_items[-5:]
                    )
                    recent_5d_net_dollars = net_shares_5d * current_price
            except Exception:
                pass

            # Sanitize cumulative share-vs-dollar outliers (e.g. $96.3B on small/midcaps)
            megacaps = {"SPY", "QQQ", "IWM", "NVDA", "AAPL", "MSFT", "AMZN", "META", "GOOG", "GOOGL", "TSLA", "AMD", "AVGO", "TSM"}
            if t.upper() not in megacaps and abs(dp_dollars) > 15_000_000_000:
                if recent_5d_net_dollars is not None:
                    dp_dollars = recent_5d_net_dollars
                elif current_price and current_price > 0:
                    dp_dollars = (dp_dollars / 1_000.0) * current_price

            # DP sign convention (AXLFI/Stockgrid)
            is_dp_distributing = dp_dollars < 0
            dp_magnitude_b = abs(dp_dollars) / 1e9
            dp_magnitude_m = abs(dp_dollars) / 1e6

            # SV divergence gate
            is_sv_diverging = sv > 55

            def _fmt_dp(mag_b: float, mag_m: float, side: str) -> str:
                if mag_b >= 0.1:
                    return f"${mag_b:.1f}B {side}"
                if mag_m >= 1.0:
                    return f"${mag_m:.1f}M {side}"
                return f"${mag_m * 1000:.0f}K {side}"

            # Build DP label
            if is_dp_distributing and abs(dp_dollars) >= 100_000:
                dp_label = f"DISTRIBUTION ({_fmt_dp(dp_magnitude_b, dp_magnitude_m, 'net short')})"
            elif dp_dollars >= 100_000:
                dp_label = f"ACCUMULATION ({_fmt_dp(dp_magnitude_b, dp_magnitude_m, 'net long')})"
            else:
                dp_label = "FLAT"

            entry = {
                "ticker": t,
                "sv_pct": sv,
                "bias": bias,
                "dp_position_dollars": dp_dollars,
                "dp_label": dp_label,
                "dp_distributing": is_dp_distributing,
                "current_price": current_price,
            }

            # Gate decision logic
            reasons = []
            should_block = False

            if is_sv_diverging:
                reasons.append(f"SV {sv:.1f}% (heavy short)")
                should_block = True
            if sv_rising:
                reasons.append("SV rising")
            if is_dp_distributing and dp_magnitude_b > 5:
                reasons.append(f"DP {dp_label}")
                should_block = True

            if should_block:
                entry["reason"] = " + ".join(reasons) if reasons else "Flagged"
                entry["flag"] = "DP_DIVERGING"
                return t, ("blocked", entry)
            elif is_dp_distributing and dp_magnitude_b > 1:
                entry["reason"] = f"SV {sv:.1f}% OK but {dp_label} — verify before entry"
                entry["flag"] = "DP_WARNING"
                return t, ("approved", entry)
            elif bias in ("LOW_SHORT_VOL_BULLISH",):
                entry["reason"] = f"SV {sv:.1f}% (bullish flow), {dp_label}"
                entry["flag"] = "CLEAN"
                return t, ("approved", entry)
            else:
                entry["reason"] = f"SV {sv:.1f}% (neutral), {dp_label}"
                entry["flag"] = "NEUTRAL"
                return t, ("approved", entry)

        # Enrich tickers CONCURRENTLY (max 8 workers)
        enriched_results = []
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = {executor.submit(_enrich_ticker, t): t for t in bull_tickers}
            for future in as_completed(futures, timeout=30):
                try:
                    item = future.result(timeout=5)
                    if item is not None:
                        enriched_results.append(item)
                except Exception as e:
                    ticker = futures[future]
                    logger.warning(f"Enrichment failed for {ticker}: {e}")

        # Sort results and filter — ONLY genuinely actionable/verified tickers in approved
        for ticker, (bucket, entry) in enriched_results:
            if bucket == "blocked":
                blocked.append(entry)
            else:
                sv_pct = float(entry.get("sv_pct", 50))
                dp_label = entry.get("dp_label", "")
                flag = entry.get("flag", "NEUTRAL")
                dp_dollars_val = float(entry.get("dp_position_dollars", 0) or 0)

                # Never approve FLAT / unverified NEUTRAL rows without real bullish SV (<48%) or real net long DP
                if dp_label == "FLAT" or (flag == "NEUTRAL" and not (sv_pct < 48.0 and dp_dollars_val > 100_000)):
                    continue

                approved.append(entry)

        # Limit approved to max 12 tickers (prioritize CLEAN over DP_WARNING over NEUTRAL)
        def sort_key(e):
            flag = e.get("flag", "NEUTRAL")
            if flag == "CLEAN":
                return 0
            elif flag == "DP_WARNING":
                return 1
            return 2
        
        approved = sorted(approved, key=sort_key)[:12]

        # ── Stage 3: Build brief ─────────────────────────────────────
        spy_wall = intel.get("spy_vs_wall", {})
        close_def = intel.get("close_defense", {})
        verdict_data = intel.get("verdict", {})
        walls = intel.get("walls", {})

        # SPY summary
        spy_summary = {
            "price": spy_wall.get("current_price"),
            "call_wall": walls.get("SPY", {}).get("call_wall"),
            "put_wall": walls.get("SPY", {}).get("put_wall"),
            "delta_from_wall": spy_wall.get("delta_from_wall"),
            "trend": spy_wall.get("trend"),
            "close_defense": close_def.get("defense"),
            "close_vol_ratio": close_def.get("vol_ratio"),
        }

        # QQQ summary
        qqq_sv = intel.get("qqq_sv_trend", {})
        qqq_summary = {
            "call_wall": walls.get("QQQ", {}).get("call_wall"),
            "put_wall": walls.get("QQQ", {}).get("put_wall"),
            "sv_direction": qqq_sv.get("direction"),
            "sv_read": qqq_sv.get("read"),
        }

        # IWM summary
        iwm_summary = {
            "call_wall": walls.get("IWM", {}).get("call_wall"),
            "put_wall": walls.get("IWM", {}).get("put_wall"),
        }

        # Volume profile
        vol_profile = intel.get("volume_profile", {})

        # Build the summary sentence
        approved_names = [t["ticker"] for t in approved if t.get("flag") == "CLEAN"]
        blocked_names = [t["ticker"] for t in blocked]

        summary_parts = []
        if close_def.get("defense") == "DEFENDED":
            summary_parts.append(f"Wall defended at ${walls.get('SPY', {}).get('call_wall', '?')} with {close_def.get('vol_ratio', '?')}x close volume")
        elif close_def.get("defense") == "BREACHED":
            summary_parts.append(f"Wall BREACHED — caution")

        if qqq_sv.get("direction") == "FALLING":
            summary_parts.append("QQQ loading complete")
        elif qqq_sv.get("direction") == "RISING":
            summary_parts.append("QQQ still accumulating")

        if approved_names:
            summary_parts.append(f"Clean entries: {', '.join(approved_names)}")
        if blocked_names:
            summary_parts.append(f"Blocked (DP diverging): {', '.join(blocked_names)}")

        # ── Wall breach detection ─────────────────────────────────
        spy_price = spy_wall.get("current_price")
        call_wall = walls.get("SPY", {}).get("call_wall")
        wall_breached = False
        wall_breach_details = None
        if spy_price and call_wall:
            try:
                if float(spy_price) < float(call_wall) - 0.5:
                    wall_breached = True
                    wall_breach_details = {
                        "spy_price": spy_price,
                        "call_wall": call_wall,
                        "delta": round(float(spy_price) - float(call_wall), 2),
                        "breach_time": datetime.now().isoformat(),
                    }
            except (TypeError, ValueError):
                pass

        # ── COT positioning snapshot ─────────────────────────────
        cot_summary = {}
        try:
            from live_monitoring.enrichment.apis.cot_client import COTClient
            _cot = COTClient(cache_ttl=3600)
            _cot_sig = _cot.get_divergence_signal("ES")
            if _cot_sig:
                _specs = _cot_sig.get("specs_net", 0)
                _comms = _cot_sig.get("comm_net", 0)
                _divergent = _cot_sig.get("divergent", False)
                cot_summary = {
                    "specs_net": _specs,
                    "comms_net": _comms,
                    "divergent": _divergent,
                    "signal": (
                        "EXTREME_SQUEEZE_FUEL" if _divergent and _specs < -100_000
                        else "SQUEEZE_FUEL" if _divergent and _specs < -50_000
                        else "CROWDED_SHORT" if _specs < -50_000
                        else "NEUTRAL"
                    ),
                    "read": (
                        f"{_specs:,} specs net short — maximum squeeze fuel when catalyst hits"
                        if _specs < -80_000
                        else f"{_specs:,} specs net short — moderate squeeze setup"
                        if _specs < -50_000
                        else "No significant COT divergence"
                    ),
                }
        except Exception:
            pass

        brief = {
            "date": today,
            "generated_at": datetime.now().isoformat(),
            "verdict": verdict_data.get("signal", "UNKNOWN"),
            "signals": verdict_data.get("signals", []),
            "cot": cot_summary,
            "wall_breached": wall_breached,
            "wall_breach_details": wall_breach_details,
            "spy": spy_summary,
            "qqq": qqq_summary,
            "iwm": iwm_summary,
            "volume_profile": {
                "pattern": vol_profile.get("pattern"),
                "first_hour_pct": vol_profile.get("first_hour_pct"),
                "front_back_ratio": vol_profile.get("front_back_ratio"),
                "data_error": vol_profile.get("data_error", False),
            },
            "approved_tickers": approved,
            "blocked_tickers": blocked,
            "data_warnings": intel.get("data_warnings", []),
            "summary": ". ".join(summary_parts) + ".",
        }

        # Write to disk
        with open(brief_path, "w") as f:
            json.dump(brief, f, indent=2, default=str)
        logger.info(f"📋 Morning brief written: {brief_path}")

        return brief

    @staticmethod
    def get_latest() -> Dict[str, Any]:
        """Read the most recent brief from disk (no generation)."""
        if not os.path.exists(BRIEF_DIR):
            return {"error": "No briefs generated yet"}

        files = sorted(f for f in os.listdir(BRIEF_DIR) if f.endswith(".json"))
        if not files:
            return {"error": "No briefs generated yet"}

        latest = os.path.join(BRIEF_DIR, files[-1])
        with open(latest) as f:
            return json.load(f)
