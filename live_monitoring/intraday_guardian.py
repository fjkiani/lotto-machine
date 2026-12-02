"""
🛡️ INTRADAY GUARDIAN

15-minute market-hours loop that checks whether the morning thesis is still valid.
Writes /tmp/intraday_snapshot.json — the single source of truth during 9:30–16:00 ET.

Reads:
  - SPY live price (yfinance)
  - SPY call/put wall (StockgridClient)
  - Morning brief verdict (/tmp/morning_briefs/{today}.json)
  - Gate outcomes (data/gate_outcomes.json)
  - Gate signals (data/gate_signals_today.json)

Writes:
  - /tmp/intraday_snapshot.json
"""

import json
import logging
import os
from datetime import datetime, date, time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

SNAPSHOT_PATH = "/tmp/intraday_snapshot.json"
BRIEF_DIR = "/tmp/morning_briefs"
DATA_DIR = Path(__file__).resolve().parent / "orchestrator" / ".." / ".." / "data"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SIGNALS_TODAY = DATA_DIR / "gate_signals_today.json"
OUTCOMES_FILE = DATA_DIR / "gate_outcomes.json"


def _et_now():
    """Current time in US/Eastern."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("US/Eastern"))
    except ImportError:
        try:
            import pytz
            return datetime.now(pytz.timezone("US/Eastern"))
        except ImportError:
            from datetime import timedelta
            utc_now = datetime.utcnow()
            month = utc_now.month
            offset = 4 if 3 <= month <= 11 else 5
            return utc_now - timedelta(hours=offset)


class IntradayGuardian:
    """
    Market-hours watchdog. Detects when the morning thesis breaks.

    Usage:
        guardian = IntradayGuardian()
        snapshot = guardian.check()
        # snapshot['thesis_valid'] == False means STOP TRADING
    """

    def __init__(self):
        self._previous_thesis_valid: Optional[bool] = None
        self._wall_break_time: Optional[str] = None
        self._cached_walls: dict = {}

    def force_invalidate(self, reason: str = "Forced thesis invalidation") -> dict:
        """
        Force thesis to invalid — for E2E testing and external callers.
        Bypasses live data. Writes snapshot + invalidates signals + fires webhook.
        Returns the snapshot dict.
        """
        et = _et_now()
        snapshot = {
            "timestamp": et.isoformat(),
            "market_open": True,
            "spy_price": 0.0,
            "spy_call_wall": 0.0,
            "spy_put_wall": 0.0,
            "spy_poc": 0.0,
            "spy_vs_wall": "below",
            "wall_status": "broken",
            "wall_break_time": et.strftime("%I:%M %p"),
            "volume_character": "distribution",
            "volume_ratio": 0.0,
            "thesis_valid": False,
            "thesis_invalidation_reason": reason,
            "circuit_breaker_active": False,
            "circuit_breaker_reason": None,
            "consecutive_losses_today": 0,
            "signals_active": 0,
            "signals_invalidated": 0,
            "morning_verdict": None,
            "bearish_breakdown_building": False,
            "bearish_conditions_met": {
                "wall_broken": True,
                "sustained_break_bars": 0,
                "volume_elevated": False,
                "failed_retest": False
            },
            "bearish_conditions_count": 0,
            "last_check": et.strftime("%H:%M:%S"),
        }
        self._invalidate_signals(reason)
        active, invalidated = self._count_signals()
        snapshot["signals_active"] = active
        snapshot["signals_invalidated"] = invalidated
        self._write_snapshot(snapshot)
        self._previous_thesis_valid = False
        logger.info(f"🛡️ Guardian: FORCED thesis invalidation — {reason}")
        return snapshot

    def check(self) -> dict:
        """
        Run all intraday checks and write /tmp/intraday_snapshot.json.

        Returns the snapshot dict. Never crashes — returns safe defaults on any failure.
        """
        et = _et_now()
        now_str = et.isoformat()
        h, m = et.hour, et.minute

        # Check if market is open (9:30 - 16:00 ET, weekdays)
        market_open = (
            et.weekday() < 5
            and (
                (h == 9 and m >= 30)
                or (10 <= h <= 15)
                or (h == 16 and m == 0)
            )
        )

        # ── Defaults ──
        snapshot = {
            "timestamp": now_str,
            "market_open": market_open,
            "spy_price": 0.0,
            "spy_call_wall": 0.0,
            "spy_put_wall": 0.0,
            "spy_poc": 0.0,
            "spy_vs_wall": "unknown",
            "wall_status": "unknown",
            "wall_break_time": None,
            "volume_character": "unknown",
            "volume_ratio": 0.0,
            "thesis_valid": True,
            "thesis_invalidation_reason": None,
            "circuit_breaker_active": False,
            "circuit_breaker_reason": None,
            "consecutive_losses_today": 0,
            "signals_active": 0,
            "signals_invalidated": 0,
            "morning_verdict": None,
            "bearish_breakdown_building": False,
            "bearish_conditions_met": {
                "wall_broken": False,
                "sustained_break_bars": 0,
                "volume_elevated": False,
                "failed_retest": False
            },
            "bearish_conditions_count": 0,
            "last_check": et.strftime("%H:%M:%S"),
        }

        if not market_open:
            # Market closed — return safe defaults, don't attempt yfinance
            snapshot["thesis_valid"] = True
            self._write_snapshot(snapshot)
            return snapshot

        # ── Step 1: SPY Price ──
        spy_price = self._get_spy_price()
        snapshot["spy_price"] = spy_price

        # ── Step 2-4: Option Walls (with non-inversion sanity guard) ──
        call_wall, put_wall, poc = self._get_walls()
        walls_inverted = bool(call_wall > 0 and put_wall > 0 and put_wall > call_wall)
        if walls_inverted:
            logger.warning(
                f"🛡️ Guardian detected inverted option walls (call_wall={call_wall}, put_wall={put_wall}) — swapping to prevent false breach"
            )
            call_wall, put_wall = max(call_wall, put_wall), min(call_wall, put_wall)
        snapshot["spy_call_wall"] = call_wall
        snapshot["spy_put_wall"] = put_wall
        snapshot["spy_poc"] = poc

        # ── Step 5: SPY vs Wall ──
        # The primary support level is the Put Wall (or POC).
        # We consider the wall "holding" if SPY is above the Put Wall.
        if spy_price > 0 and put_wall > 0:
            diff = spy_price - put_wall
            if diff > 0.5:
                snapshot["spy_vs_wall"] = "above"
                snapshot["wall_status"] = "holding"
            elif diff < -0.5:
                snapshot["spy_vs_wall"] = "below"
                snapshot["wall_status"] = "broken"
                if self._wall_break_time is None:
                    self._wall_break_time = et.strftime("%I:%M %p")
                snapshot["wall_break_time"] = self._wall_break_time
            else:
                snapshot["spy_vs_wall"] = "at"
                snapshot["wall_status"] = "testing"

        # ── Step 6: Volume Character ──
        vol_char, vol_ratio = self._get_volume_character()
        snapshot["volume_character"] = vol_char
        snapshot["volume_ratio"] = vol_ratio

        # ── Step 7: Read Morning Brief ──
        morning_verdict = self._get_morning_verdict()
        snapshot["morning_verdict"] = morning_verdict

        # ── Step 8: Thesis Logic ──
        thesis_valid = True
        thesis_reason = None

        if snapshot["wall_status"] == "broken" and spy_price > 0:
            thesis_valid = False
            thesis_reason = (
                f"SPY \${spy_price:.2f} broke put wall \${put_wall:.0f} at {snapshot.get('wall_break_time', 'N/A')}"
            )

        # If call wall exists and we somehow gap massively above it, we don't invalidate, 
        # but if we have specific logic for call wall rejection, it could go here.
        # For now, put wall breach is the primary invalidator.

        snapshot["thesis_valid"] = thesis_valid
        snapshot["thesis_invalidation_reason"] = thesis_reason

        # ── Step 8.5: Bearish Breakdown Building Flag ──
        bearish_res = self._check_bearish_conditions(put_wall, snapshot["wall_status"])
        snapshot.update(bearish_res)

        # ── Step 9: Circuit Breaker ──
        cb_active, cb_reason, consec_losses = self._check_circuit_breaker()
        snapshot["circuit_breaker_active"] = cb_active
        snapshot["circuit_breaker_reason"] = cb_reason
        snapshot["consecutive_losses_today"] = consec_losses

        # If circuit breaker, also invalidate thesis
        if cb_active and thesis_valid:
            snapshot["thesis_valid"] = False
            snapshot["thesis_invalidation_reason"] = cb_reason

        # ── Step 10: Signal Counts + Invalidation ──
        active_count, invalidated_count = self._count_signals()
        snapshot["signals_active"] = active_count
        snapshot["signals_invalidated"] = invalidated_count

        # If thesis just flipped to invalid, invalidate all active signals
        if not snapshot["thesis_valid"] and self._previous_thesis_valid is not False:
            reason = snapshot["thesis_invalidation_reason"] or "Thesis invalidated"
            self._invalidate_signals(reason)
            # Recount after invalidation
            active_count, invalidated_count = self._count_signals()
            snapshot["signals_active"] = active_count
            snapshot["signals_invalidated"] = invalidated_count

        self._previous_thesis_valid = snapshot["thesis_valid"]

        # ── Write snapshot ──
        self._write_snapshot(snapshot)
        logger.info(
            f"🛡️ Guardian: thesis={'VALID' if snapshot['thesis_valid'] else 'INVALID'} "
            f"| SPY=${snapshot['spy_price']:.2f} | wall={snapshot['wall_status']} "
            f"| vol={snapshot['volume_character']}"
        )

        return snapshot

    # ── DATA SOURCES ──────────────────────────────────────────────────

    def _check_bearish_conditions(self, put_wall: float, wall_status: str) -> dict:
        """
        Evaluate the 4 conditions for bearish_breakdown_building.
        Returns a dict to merge into the snapshot.
        """
        result = {
            "bearish_breakdown_building": False,
            "bearish_conditions_met": {
                "wall_broken": (wall_status == "broken"),
                "sustained_break_bars": 0,
                "volume_elevated": False,
                "failed_retest": False
            },
            "bearish_conditions_count": 0
        }

        if put_wall <= 0:
            return result

        try:
            import yfinance as yf
            ticker = yf.Ticker("SPY")
            hist = ticker.history(period="5d", interval="15m")
            
            if hist is None or hist.empty or len(hist) < 2:
                result["bearish_conditions_count"] = sum(1 for v in result["bearish_conditions_met"].values() if v)
                return result
                
            current_close = float(hist["Close"].iloc[-1])
            if current_close > put_wall:
                result["bearish_conditions_count"] = sum(1 for v in result["bearish_conditions_met"].values() if v)
                return result
            
            sustained_bars = 0
            for i in range(len(hist)-1, -1, -1):
                if float(hist["Close"].iloc[i]) < put_wall:
                    sustained_bars += 1
                else:
                    break
            
            result["bearish_conditions_met"]["sustained_break_bars"] = sustained_bars
            
            volume_elevated = False
            if sustained_bars >= 2 and len(hist) >= 20:
                hist["vol_ma20"] = hist["Volume"].rolling(20).mean()
                recent_vol = hist["Volume"].iloc[-2:].mean()
                recent_ma = hist["vol_ma20"].iloc[-2:].mean()
                if recent_vol > 1.2 * recent_ma:
                    volume_elevated = True
                    
            result["bearish_conditions_met"]["volume_elevated"] = volume_elevated

            failed_retest = False
            if sustained_bars > 0:
                break_idx = len(hist) - sustained_bars
                for i in range(break_idx, len(hist)):
                    high = float(hist["High"].iloc[i])
                    close = float(hist["Close"].iloc[i])
                    if high >= put_wall and close < put_wall - 0.20:
                        failed_retest = True
                        break
                        
            result["bearish_conditions_met"]["failed_retest"] = failed_retest
            
            count = 0
            if result["bearish_conditions_met"]["wall_broken"]: count += 1
            if result["bearish_conditions_met"]["sustained_break_bars"] >= 2: count += 1
            if result["bearish_conditions_met"]["volume_elevated"]: count += 1
            if result["bearish_conditions_met"]["failed_retest"]: count += 1
            
            result["bearish_conditions_count"] = count
            result["bearish_breakdown_building"] = (count == 4)
            
        except Exception as e:
            logger.warning(f"Bearish conditions check failed: {e}")
            
        return result

    def _get_spy_price(self) -> float:
        """Fetch current SPY price from yfinance. Returns 0.0 on failure."""
        try:
            import yfinance as yf
            ticker = yf.Ticker("SPY")
            hist = ticker.history(period="1d", interval="1m")
            if hist is not None and not hist.empty:
                return round(float(hist["Close"].iloc[-1]), 2)
        except Exception as e:
            logger.warning(f"yfinance SPY price fetch failed: {e}")
        return 0.0

    def _get_walls(self) -> tuple:
        """Fetch SPY call wall, put wall, POC from Stockgrid. Returns cached on failure."""
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
            client = StockgridClient(cache_ttl=120)
            wall = client.get_option_walls_today("SPY")
            if wall:
                self._cached_walls = {
                    "call_wall": wall.call_wall,
                    "put_wall": wall.put_wall,
                    "poc": wall.poc,
                }
                return wall.call_wall, wall.put_wall, wall.poc
        except Exception as e:
            logger.warning(f"StockgridClient wall fetch failed: {e}")

        # Fallback to cached walls
        if self._cached_walls:
            return (
                self._cached_walls.get("call_wall", 0.0),
                self._cached_walls.get("put_wall", 0.0),
                self._cached_walls.get("poc", 0.0),
            )

        # Fallback to morning brief walls
        return self._get_walls_from_brief()

    def _get_walls_from_brief(self) -> tuple:
        """Extract walls from the morning brief cache."""
        try:
            today_str = date.today().isoformat()
            brief_path = os.path.join(BRIEF_DIR, f"{today_str}.json")
            if os.path.exists(brief_path):
                with open(brief_path) as f:
                    brief = json.load(f)
                levels = brief.get("key_levels", {}).get("SPY", {})
                return (
                    float(levels.get("call_wall", 0)),
                    float(levels.get("put_wall", 0)),
                    float(levels.get("poc", 0)),
                )
        except Exception as e:
            logger.debug(f"Brief wall fallback failed: {e}")
        return 0.0, 0.0, 0.0

    def _get_volume_character(self) -> tuple:
        """Compare today's volume vs 20-day average. Returns (character, ratio)."""
        try:
            import yfinance as yf
            ticker = yf.Ticker("SPY")

            # Today's volume
            today_hist = ticker.history(period="1d")
            if today_hist is None or today_hist.empty:
                return "unknown", 0.0
            today_vol = float(today_hist["Volume"].iloc[-1])

            # 20-day average volume
            hist_20d = ticker.history(period="21d")
            if hist_20d is None or len(hist_20d) < 2:
                return "unknown", 0.0
            avg_vol = float(hist_20d["Volume"].iloc[:-1].mean())

            if avg_vol <= 0:
                return "unknown", 0.0

            ratio = round(today_vol / avg_vol, 2)
            if ratio > 1.3:
                char = "accumulation"
            elif ratio < 0.7:
                char = "distribution"
            else:
                char = "neutral"

            return char, ratio
        except Exception as e:
            logger.warning(f"Volume character check failed: {e}")
            return "unknown", 0.0

    def _get_morning_verdict(self) -> Optional[str]:
        """Read today's morning brief verdict."""
        try:
            today_str = date.today().isoformat()
            brief_path = os.path.join(BRIEF_DIR, f"{today_str}.json")
            if os.path.exists(brief_path):
                with open(brief_path) as f:
                    brief = json.load(f)
                return brief.get("verdict") or brief.get("signal_intel", {}).get("verdict", {}).get("signal")
        except Exception as e:
            logger.debug(f"Morning brief read failed: {e}")
        return None

    # ── CIRCUIT BREAKER ───────────────────────────────────────────────

    def _check_circuit_breaker(self) -> tuple:
        """
        Check if circuit breaker should be active. Two sources:
        1. Consecutive losses today (2+ consecutive LOSS results)
        2. RiskManager PnL-based breaker (/tmp/risk_manager_circuit_breaker.json)
        Returns (active: bool, reason: str|None, consecutive_losses: int).
        """
        consec = 0

        # ── Source 1: Consecutive losses from gate outcomes ──
        try:
            if OUTCOMES_FILE.exists():
                with open(OUTCOMES_FILE) as f:
                    outcomes = json.load(f)

                if isinstance(outcomes, list):
                    today_str = date.today().isoformat()
                    today_outcomes = [
                        o for o in outcomes
                        if o.get("date") == today_str and not o.get("blocked")
                    ]

                    if len(today_outcomes) >= 2:
                        for o in reversed(today_outcomes):
                            if o.get("result") == "LOSS":
                                consec += 1
                            else:
                                break

                        if consec >= 2:
                            return True, f"Circuit breaker active — {consec} consecutive losses today", consec
        except Exception as e:
            logger.warning(f"Consecutive loss check failed: {e}")

        # ── Source 2: RiskManager PnL-based circuit breaker ──
        try:
            rm_state_path = "/tmp/risk_manager_circuit_breaker.json"
            if os.path.exists(rm_state_path):
                with open(rm_state_path) as f:
                    rm_state = json.load(f)
                if rm_state.get("triggered"):
                    pnl = rm_state.get("daily_pnl_pct", 0)
                    limit = rm_state.get("limit_pct", -0.03)
                    return True, f"RiskManager circuit breaker — daily PnL {pnl:.2%} <= {limit:.2%}", consec
        except Exception as e:
            logger.warning(f"RiskManager circuit breaker check failed: {e}")

        return False, None, consec

    # ── SIGNAL INVALIDATION ───────────────────────────────────────────

    def _invalidate_signals(self, reason: str):
        """
        When thesis flips to invalid: mark all active signals as invalidated.
        Only runs ONCE per thesis flip (tracked by _previous_thesis_valid).
        Also fires a Discord webhook alert to notify traders immediately.
        """
        try:
            if not SIGNALS_TODAY.exists():
                return

            with open(SIGNALS_TODAY) as f:
                signals = json.load(f)

            if not isinstance(signals, list):
                return

            now_str = datetime.now().isoformat()
            changed = False
            for sig in signals:
                status = sig.get("status", "active")
                if status == "active":
                    sig["status"] = "invalidated"
                    sig["invalidation_reason"] = reason
                    sig["invalidated_at"] = now_str
                    changed = True

            if changed:
                with open(SIGNALS_TODAY, "w") as f:
                    json.dump(signals, f, indent=2, default=str)
                invalidated = sum(1 for s in signals if s.get("status") == "invalidated")
                logger.info(f"🛡️ Guardian: {invalidated} signals invalidated — {reason}")

                # ── Task 3.2: Discord thesis invalidation webhook ──
                self._send_thesis_invalidation_webhook(reason, invalidated)
        except Exception as e:
            logger.error(f"Signal invalidation failed: {e}")

    def _send_thesis_invalidation_webhook(self, reason: str, invalidated_count: int):
        """Fire a Discord webhook when thesis flips to invalid."""
        try:
            import requests
            webhook_url = os.environ.get(
                "DISCORD_THESIS_WEBHOOK",
                os.environ.get("DISCORD_WEBHOOK_URL", ""),
            )
            if not webhook_url:
                logger.debug("No Discord webhook URL configured — skipping thesis alert")
                return

            payload = {
                "content": f"🚨 **THESIS INVALIDATED** — {reason}",
                "embeds": [{
                    "title": "🛡️ Intraday Guardian: Thesis Flipped INVALID",
                    "color": 0xFF0000,
                    "description": reason,
                    "fields": [
                        {"name": "Signals Invalidated", "value": str(invalidated_count), "inline": True},
                        {"name": "Action", "value": "All active signals marked INVALIDATED. No new signals will fire until thesis recovers.", "inline": False},
                    ],
                    "footer": {"text": "Intraday Guardian — automated thesis protection"},
                    "timestamp": datetime.now().isoformat(),
                }],
            }
            resp = requests.post(webhook_url, json=payload, timeout=5)
            if resp.ok:
                logger.info(f"📢 Discord thesis invalidation webhook sent ({invalidated_count} signals)")
            else:
                logger.warning(f"Discord webhook returned {resp.status_code}")
        except Exception as e:
            logger.warning(f"Discord thesis webhook failed: {e}")

    def _count_signals(self) -> tuple:
        """Count active vs invalidated signals. Returns (active, invalidated)."""
        try:
            if not SIGNALS_TODAY.exists():
                return 0, 0
            with open(SIGNALS_TODAY) as f:
                signals = json.load(f)
            if not isinstance(signals, list):
                return 0, 0
            active = sum(1 for s in signals if s.get("status", "active") == "active")
            invalidated = sum(1 for s in signals if s.get("status") == "invalidated")
            return active, invalidated
        except Exception:
            return 0, 0

    # ── OUTPUT ────────────────────────────────────────────────────────

    def _write_snapshot(self, snapshot: dict):
        """Write snapshot to /tmp/intraday_snapshot.json + archive to JSONL."""
        try:
            os.makedirs(os.path.dirname(SNAPSHOT_PATH) or "/tmp", exist_ok=True)
            with open(SNAPSHOT_PATH, "w") as f:
                json.dump(snapshot, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Snapshot write failed: {e}")

        # Archive: append to data/snapshot_history/{today}.jsonl
        try:
            archive_dir = DATA_DIR / "snapshot_history"
            archive_dir.mkdir(parents=True, exist_ok=True)
            today_str = date.today().isoformat()
            archive_path = archive_dir / f"{today_str}.jsonl"
            with open(archive_path, "a") as f:
                f.write(json.dumps(snapshot, default=str) + "\n")
        except Exception as e:
            logger.debug(f"Snapshot archive failed: {e}")
