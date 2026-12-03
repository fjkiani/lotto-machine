"""
🔥 ALPHA TERMINAL - FastAPI Application

Main entry point for the backend API with Savage LLM Agent integration.
"""

import os
import logging
from datetime import datetime

try:
    from dotenv import load_dotenv

    _BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
    _REPO_ROOT = os.path.abspath(os.path.join(_BACKEND_DIR, "..", ".."))
    load_dotenv(os.path.join(_REPO_ROOT, ".env"), override=True)
    load_dotenv(os.path.join(_BACKEND_DIR, "..", ".env"), override=True)
except ImportError:
    pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import uvicorn

from backend.app.api import llm_routes
from backend.app.api.v1 import agents, websocket, dp, health, market, killchain, signals, darkpool, gamma, options, squeeze, charts, agentx, calendar, enrichment, economic, pivots, cot, ta, axlfi, gate, intraday, brief, oracle, morningstar, training, memstats
from backend.app.core.dependencies import set_monitor_bridge

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Try to import and initialize monitor
try:
    from live_monitoring.orchestrator.unified_monitor import UnifiedAlphaMonitor
    MONITOR_AVAILABLE = True
except ImportError:
    logger.warning("UnifiedAlphaMonitor not available - running without monitor")
    MONITOR_AVAILABLE = False
    UnifiedAlphaMonitor = None

# Create FastAPI app
app = FastAPI(
    title="Alpha Terminal API",
    description="Real-time institutional intelligence with Savage LLM Agents",
    version="1.0.0"
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # TODO: Configure properly for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(agents.router, prefix="/api/v1", tags=["agents"])
app.include_router(websocket.router, prefix="/api/v1", tags=["websocket"])
app.include_router(dp.router, prefix="/api/v1", tags=["dp"])
app.include_router(health.router, prefix="/api/v1", tags=["health"])
app.include_router(market.router, prefix="/api/v1", tags=["market"])
app.include_router(killchain.router, prefix="/api/v1", tags=["killchain"])
app.include_router(signals.router, prefix="/api/v1", tags=["signals"])
app.include_router(darkpool.router, prefix="/api/v1", tags=["darkpool"])
app.include_router(gamma.router, prefix="/api/v1", tags=["gamma"])
app.include_router(options.router, prefix="/api/v1", tags=["options"])
app.include_router(squeeze.router, prefix="/api/v1", tags=["squeeze"])
app.include_router(charts.router, prefix="/api/v1", tags=["charts"])
app.include_router(agentx.router, prefix="/api/v1", tags=["agentx"])
app.include_router(calendar.router, prefix="/api/v1", tags=["calendar"])
app.include_router(enrichment.router, prefix="/api/v1", tags=["enrichment"])
app.include_router(economic.router, prefix="/api/v1", tags=["economic"])
app.include_router(pivots.router, prefix="/api/v1", tags=["pivots"])
app.include_router(cot.router, prefix="/api/v1", tags=["cot"])
app.include_router(ta.router, prefix="/api/v1", tags=["ta"])
app.include_router(axlfi.router, prefix="/api/v1", tags=["axlfi"])
app.include_router(gate.router, prefix="/api/v1", tags=["gate"])
app.include_router(intraday.router, prefix="/api/v1", tags=["intraday"])
app.include_router(brief.router, prefix="/api/v1", tags=["brief"])
app.include_router(oracle.router, prefix="/api/v1", tags=["oracle"])
app.include_router(morningstar.router, prefix="/api/v1", tags=["morningstar"])
app.include_router(training.router, prefix="/api/v1", tags=["training"])
app.include_router(llm_routes.router, prefix="/api", tags=["llm-aliases"])
app.include_router(memstats.router, tags=["memstats"])  # /debug/memory + /debug/memory/history


@app.get("/debug/git")
async def debug_git():
    """Diagnostic endpoint to see current git status/SHA."""
    import subprocess
    try:
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
        last_log = subprocess.check_output(["git", "log", "-1", "--format=%cd", "--date=iso"]).decode().strip()
        return {"sha": sha, "last_commit_date": last_log}
    except Exception as e:
        return {"error": str(e)}


@app.get("/kill-chain")
async def kill_chain_monitor():
    """Kill Chain monitor endpoint — returns live layer state for the Exploit page dashboard."""
    from backend.app.signals.kill_chain import compute_kill_chain
    import json
    from pathlib import Path

    try:
        kc = compute_kill_chain()

        # Load the signal log (last 20 entries)
        state_path = Path("live_monitoring/data/kill_chain/kill_chain_signal_log.json")
        history = []
        if state_path.exists():
            try:
                with open(state_path) as f:
                    history = json.load(f)
                    if not isinstance(history, list):
                        history = []
            except Exception:
                history = []

        # Build current_state in the shape the dashboard expects
        layer_1 = kc.get("layer_1", {})
        layer_2 = kc.get("layer_2", {})
        layer_3 = kc.get("layer_3", {})
        position = kc.get("position", {})

        # Get spy_price from multiple sources with fallback chain
        spy_price = kc.get("layer_4", {}).get("value", 0) or position.get("entry_price", 0)
        if spy_price == 0:
            # Fallback: try layer_2 (GEX has spot_price in signal data)
            layer_2_data = kc.get("layer_2", {})
            if layer_2_data.get("raw_value"):
                # layer_2 has spot in the signals
                for sig in kc.get("signals", []):
                    if sig.get("source") == "GEX" and sig.get("data", {}).get("spot"):
                        spy_price = sig["data"]["spot"]
                        break
        if spy_price == 0:
            # Fallback: fetch live from yfinance
            try:
                import yfinance as yf
                ticker = yf.Ticker("SPY")
                hist = ticker.history(period="1d", interval="1m")
                if hist is not None and not hist.empty:
                    spy_price = round(float(hist["Close"].iloc[-1]), 2)
            except Exception as e:
                logging.getLogger(__name__).warning(f"yfinance fallback failed: {e}")

        current_state = {
            "timestamp": kc.get("timestamp", ""),
            "type": "CHECK",
            "spy_price": spy_price,
            # Real layer values
            "cot_specs_net": layer_1.get("value", 0),
            "layer_1_triggered": layer_1.get("triggered", False),
            "layer_1_signal": layer_1.get("signal", "NEUTRAL"),
            "gex_vix_ratio": layer_2.get("value", 0),
            "layer_2_triggered": layer_2.get("triggered", False),
            "layer_2_signal": layer_2.get("signal", "NEUTRAL"),
            "dvr_ratio": layer_3.get("value", 0) / 100.0,  # normalize to 0-1
            "layer_3_triggered": layer_3.get("triggered", False),
            "layer_3_signal": layer_3.get("signal", "WATCHING"),
            # Confluence (5-layer system)
            "triple_active": kc.get("armed", False),
            "confluence": kc.get("confluence", "WAITING"),
            "triggered_count": kc.get("triggered_count", 0),
            "layers_active": kc.get("triggered_count", 0),
            "layers_total": 5,
            # Layer 4 + 5 data
            "layer_4_signal": kc.get("layer_4", {}).get("signal", "NEUTRAL"),
            "layer_4_triggered": kc.get("layer_4", {}).get("triggered", False),
            "pts_above_call_wall": kc.get("layer_4", {}).get("pts_above_call_wall"),
            "layer_5_signal": kc.get("layer_5", {}).get("signal", "NEUTRAL"),
            "layer_5_triggered": kc.get("layer_5", {}).get("triggered", False),
            "qqq_sv_delta": kc.get("layer_5", {}).get("value"),
            # P&L
            "entry_price": position.get("entry_price", 0),
            "current_pnl": position.get("current_pnl", 0),
            "pnl_percent": position.get("current_pnl", 0),
        }

        activations = sum(1 for h in history if h.get("type") == "ACTIVATION")

        return {
            "total_checks": len(history),
            "activations": activations,
            "current_state": current_state,
            "history": history[-20:],
            "kill_chain": kc,
        }
    except Exception as exc:
        import logging
        logging.getLogger(__name__).error(f"/kill-chain error: {exc}", exc_info=True)
        return {
            "total_checks": 0,
            "activations": 0,
            "current_state": {
                "type": "CHECK", "triple_active": False, "confluence": "WAITING",
                "triggered_count": 0, "layers_active": 0, "layers_total": 3,
                "cot_specs_net": 0, "gex_vix_ratio": 0, "dvr_ratio": 0,
                "spy_price": 0, "entry_price": 0, "pnl_percent": 0,
            },
            "history": [],
            "error": str(exc),
        }



@app.get("/debug/supabase")
async def debug_supabase():
    """Diagnostic endpoint: check Supabase env vars, connectivity, and alert count."""
    import os
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_KEY")
    result = {
        "env_SUPABASE_URL": url[:30] + "..." if url else "MISSING",
        "env_SUPABASE_KEY": key[:8] + "..." if key else "MISSING",
        "is_available": False,
        "alert_count": None,
        "error": None,
    }
    try:
        from core.utils.supabase_storage import is_supabase_available, read_alerts
        result["is_available"] = is_supabase_available()
        if result["is_available"]:
            alerts = read_alerts(limit=5)
            result["alert_count"] = len(alerts)
            result["latest_5"] = [
                {"type": a.get("alert_type"), "sym": a.get("symbol"), "ts": a.get("timestamp", "")[:19]}
                for a in alerts
            ]
    except Exception as e:
        result["error"] = str(e)
    return result




# Global thread status tracking
_thread_status = {}
_pipe_instances = {}
_startup_errors = {}  # Captures init failures at startup for /startup-errors

# ── In-process RSS burn monitor ──
# Populated by _rss_burn_logger() which runs every 60s regardless of API_LIGHT_MODE.
# Exposed via GET /debug/memory/history — full burn curve from startup to now.
from collections import deque as _deque
_rss_history: _deque = _deque(maxlen=200)  # 200 × 60s = 3.3 hours of history
_rss_start_time: float = 0.0  # set at startup

def _run_pipe(name, instance, method_name, interval, first_capture_method=None):
    """Wrapper that tracks thread status and does immediate first capture."""
    import traceback as tb
    _thread_status[name] = {'status': 'starting', 'started': datetime.now().isoformat()}
    try:
        # Immediate first capture
        if first_capture_method:
            try:
                result = first_capture_method()
                _thread_status[name]['first_capture'] = 'ok'
                _thread_status[name]['first_result'] = str(result)[:200]
                logger.info(f"✅ {name}: first capture complete")
            except Exception as e:
                _thread_status[name]['first_capture'] = f'error: {e}'
                logger.error(f"⚠️ {name} first capture failed: {e}")
        # Start continuous loop
        _thread_status[name]['status'] = 'running'
        getattr(instance, method_name)(interval)
    except Exception as e:
        _thread_status[name]['status'] = f'crashed: {e}'
        _thread_status[name]['traceback'] = tb.format_exc()
        logger.error(f"💀 {name} thread crashed: {e}")


@app.on_event("startup")
async def startup():
    """Initialize monitor bridge + start background data capture threads."""
    import asyncio
    import threading

    # NOTE: API_LIGHT_MODE=1 is intentionally honoured on Railway (and Render).
    # Setting API_LIGHT_MODE=1 skips UnifiedAlphaMonitor (~300-400MB startup bomb)
    # while keeping all API endpoints functional — kill-chain data is served by
    # compute_kill_chain() in the API layer, not the monitor.
    # The old Render guard that forced API_LIGHT_MODE=0 has been removed (2026-05-29).
    # To re-enable the monitor on a specific platform, unset API_LIGHT_MODE or set it to 0.

    # Lightweight API mode for local diagnostics: skip UnifiedAlphaMonitor only.
    if os.getenv("API_LIGHT_MODE", "0") == "1":
        # 🔥 OOM FIX (2026-05-29): Full light mode — ALL background threads disabled.
        # Previously this block still launched 4 staggered threads + brain + alpha-graph
        # + auto-snapshot, causing RSS to grow from 110MB → 400MB+ in 35 minutes.
        # In true light mode, ONLY the FastAPI request handlers run.
        # No background data fetches, no polling loops, no thread memory accumulation.
        _thread_status['monitor_run_loop'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['paper_trade_scheduler'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['econ_release_capture'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['dp_recorder'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['signal_differ'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['volume_spikes'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['premarket_scheduler'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['brain_polling'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['alpha_graph_polling'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        _thread_status['auto_snapshot'] = {'status': 'disabled (API_LIGHT_MODE=1)'}
        logger.info(
            "⚡ API_LIGHT_MODE=1 — ALL background threads disabled. "
            "Only FastAPI request handlers are active. True idle baseline mode."
        )
        _port = os.getenv("PORT", "8000")
        logger.info(
            "📡 Local smoke: curl -sS -m 90 http://127.0.0.1:%s/api/v1/health && "
            "scripts/smoke_signals.sh (first /signals can take 10–25s; not a 3s endpoint)",
            _port,
        )
        # Always start the RSS burn logger — zero overhead, needed for burn curve
        asyncio.create_task(_rss_burn_logger())
        return

    if MONITOR_AVAILABLE:
        try:
            monitor = UnifiedAlphaMonitor()
            set_monitor_bridge(monitor)
            logger.info("✅ Monitor bridge initialized")

            # Start the monitor's main run loop as a daemon thread.
            _thread_status['monitor_run_loop'] = {'status': 'starting', 'started': datetime.now().isoformat()}
            def _monitor_run_wrapper():
                import traceback as _tb
                try:
                    _thread_status['monitor_run_loop']['status'] = 'running'
                    monitor.run()
                    _thread_status['monitor_run_loop']['status'] = 'exited'
                except Exception as _e:
                    _thread_status['monitor_run_loop']['status'] = f'crashed: {_e}'
                    _thread_status['monitor_run_loop']['traceback'] = _tb.format_exc()
                    _startup_errors['monitor_run_loop'] = str(_e)
                    logger.error(f"💀 monitor-run-loop crashed: {_e}")
            threading.Thread(target=_monitor_run_wrapper, daemon=True, name="monitor-run-loop").start()
            logger.info("✅ Monitor run loop thread launched")

            # 🔥 OOM FIX: Kill Chain Logger thread REMOVED.
            # Its data is already computed by compute_kill_chain() in the API layer.
            # Saved ~60MB by eliminating duplicate COT/GEX/yfinance downloads.
            _thread_status['kill_chain_logger'] = {'status': 'disabled (OOM fix — data served by /kill-chain API)'}

            # 🔥 FIX #3: Share the monitor's health registry with the health API.
            # health.py creates its own orphan CheckerHealthRegistry() — replace it with
            # the live one that the monitor's checkers actually write to.
            try:
                from backend.app.api.v1 import health as health_module
                health_module.health_registry = monitor.health_registry
                logger.info("✅ Health registry connected to monitor's live registry")
            except Exception as hr_e:
                logger.warning(f"⚠️ Could not connect health registry: {hr_e}")

            # 🔥 FIX #4: Start the paper trade scheduler (built but never started locally).
            # Watches TE calendar for CPI/Housing releases, runs SurpriseEngine,
            # pulls 30m Alpaca bars, logs to Discord. 476 lines — fully sandbagged.
            try:
                from live_monitoring.paper_trade_scheduler import start_scheduler_thread
                pt_thread, pt_scheduler = start_scheduler_thread()
                _pipe_instances['paper_trade_scheduler'] = pt_scheduler
                _thread_status['paper_trade_scheduler'] = {
                    'status': 'running',
                    'started': datetime.now().isoformat(),
                }
                logger.info("✅ Paper trade scheduler thread launched")
            except Exception as pt_e:
                logger.warning(f"⚠️ Paper trade scheduler failed to init: {pt_e}")
                _thread_status['paper_trade_scheduler'] = {'status': f'init_failed: {pt_e}'}

            # 🔥 FIX #5: Start the FRED economic release capture thread.
            # Polls FRED every 15 min for CPI, PCE, GDP, PPI, unemployment, etc.
            # Writes new releases to economic_intelligence.db + alerts_history.db.
            try:
                from live_monitoring.core.econ_release_capture import start_capture_thread
                econ_thread, _ = start_capture_thread(interval_minutes=15)
                _thread_status['econ_release_capture'] = {
                    'status': 'running',
                    'started': datetime.now().isoformat(),
                }
                logger.info("✅ Economic release capture thread launched (FRED → DB)")
            except Exception as econ_e:
                logger.warning(f"⚠️ Economic release capture failed to init: {econ_e}")
                _thread_status['econ_release_capture'] = {'status': f'init_failed: {econ_e}'}

        except Exception as e:
            import traceback as _tb
            _startup_errors['monitor_init'] = str(e)
            _startup_errors['monitor_init_traceback'] = _tb.format_exc()
            _thread_status['monitor_run_loop'] = {'status': f'init_failed: {e}'}
            _thread_status['paper_trade_scheduler'] = {'status': 'skipped (monitor init failed)'}
            _thread_status['econ_release_capture'] = {'status': 'skipped (monitor init failed)'}
            logger.error(f"Error initializing monitor: {e}", exc_info=True)
    else:
        logger.warning("⚠️ Running without monitor - agent endpoints will have limited functionality")

    # 🔥 OOM FIX: Stagger remaining thread launches to prevent concurrent memory spikes.
    # Each thread gets 30s to finish its initial downloads before the next one starts.
    asyncio.create_task(_staggered_thread_launcher())

    # Background brain polling — keeps intelligence warm every 15 min (delayed 120s)
    asyncio.create_task(_brain_polling_loop())

    # Background alpha graph polling — runs LangGraph pipeline every 10min, caches result
    asyncio.create_task(_alpha_graph_polling_loop())

    # Autonomous training snapshot capture — saves kill-shots result every 30min during market hours
    asyncio.create_task(_auto_snapshot_loop())

    # Always start the RSS burn logger — zero overhead, needed for burn curve
    asyncio.create_task(_rss_burn_logger())

    _port = os.getenv("PORT", "8000")
    logger.info(
        "📡 Signals smoke: curl -sS -m 90 http://127.0.0.1:%s/api/v1/signals | "
        "repo: PORT=%s ./scripts/smoke_signals.sh",
        _port,
        _port,
    )


async def _rss_burn_logger():
    """Always-on in-process RSS logger. Runs every 60s regardless of API_LIGHT_MODE.
    Appends to _rss_history deque (maxlen=200, ~3.3h at 1-min intervals).
    Also emits RSS_BURN log lines captured by Railway log stream.
    Zero meaningful memory overhead — one psutil call per minute.
    """
    import asyncio, os, time
    global _rss_start_time
    _rss_start_time = time.time()
    await asyncio.sleep(10)  # Let uvicorn finish binding before first read
    while True:
        try:
            rss_b, vms_b = 0, 0
            try:
                import psutil
                mi = psutil.Process(os.getpid()).memory_info()
                rss_b, vms_b = mi.rss, mi.vms
            except Exception:
                try:
                    with open("/proc/self/status") as _f:
                        for _line in _f:
                            if _line.startswith("VmRSS:"):
                                rss_b = int(_line.split()[1]) * 1024
                            elif _line.startswith("VmSize:"):
                                vms_b = int(_line.split()[1]) * 1024
                except Exception:
                    pass

            rss_mb  = round(rss_b / 1024 / 1024, 2)
            vms_mb  = round(vms_b / 1024 / 1024, 2)
            elapsed = round((time.time() - _rss_start_time) / 60, 1)

            entry = {
                "ts": datetime.utcnow().isoformat() + "Z",
                "elapsed_min": elapsed,
                "rss_mb": rss_mb,
                "vms_mb": vms_mb,
            }
            _rss_history.append(entry)
            # Emit structured log line — captured by Railway log stream
            logger.info("RSS_BURN elapsed=%.1fmin rss_mb=%.2f vms_mb=%.2f", elapsed, rss_mb, vms_mb)
        except Exception as _e:
            logger.warning("RSS logger error: %s", _e)
        await asyncio.sleep(60)


async def _staggered_thread_launcher():
    """🔥 OOM FIX: Launch background threads one-by-one with 30s gaps.
    Prevents concurrent memory spikes from all threads downloading data at once.
    """
    import asyncio
    import threading

    await asyncio.sleep(30)  # Let monitor finish initializing first

    # --- Thread 1: DP snapshot recorder (5min cycle) ---
    try:
        from live_monitoring.enrichment.apis.dp_snapshot_recorder import DPSnapshotRecorder
        dp = DPSnapshotRecorder(db_path='/tmp/dp_timeseries.db')
        _pipe_instances['dp_recorder'] = dp
        threading.Thread(
            target=_run_pipe,
            args=('dp_recorder', dp, 'run_continuous', 5, lambda: dp.capture_snapshot(symbols=['SPY'])),
            daemon=True
        ).start()
        logger.info("✅ [staggered] DP snapshot recorder thread launched")
    except Exception as e:
        logger.error(f"⚠️ DP snapshot recorder failed to init: {e}")
        _thread_status['dp_recorder'] = {'status': f'init_failed: {e}'}

    await asyncio.sleep(30)

    # --- Thread 2: AXLFI signal differ (60min cycle) ---
    try:
        from live_monitoring.enrichment.apis.axlfi_signal_differ import AXLFISignalDiffer
        sd = AXLFISignalDiffer()
        _pipe_instances['signal_differ'] = sd
        threading.Thread(
            target=_run_pipe,
            args=('signal_differ', sd, 'run_continuous', 60, sd.capture_and_diff),
            daemon=True
        ).start()
        logger.info("✅ [staggered] AXLFI signal differ thread launched")
    except Exception as e:
        logger.error(f"⚠️ AXLFI signal differ failed to init: {e}")
        _thread_status['signal_differ'] = {'status': f'init_failed: {e}'}

    await asyncio.sleep(30)

    # --- Thread 3: Volume spike detector (5min cycle) ---
    try:
        from live_monitoring.enrichment.apis.volume_spike_detector import VolumeSpikeDetector
        vs = VolumeSpikeDetector(symbol='SPY')
        _pipe_instances['volume_spikes'] = vs
        threading.Thread(
            target=_run_pipe,
            args=('volume_spikes', vs, 'run_continuous', 5, vs.check_for_spikes),
            daemon=True
        ).start()
        logger.info("✅ [staggered] Volume spike detector thread launched")
    except Exception as e:
        logger.error(f"⚠️ Volume spike detector failed to init: {e}")
        _thread_status['volume_spikes'] = {'status': f'init_failed: {e}'}

    await asyncio.sleep(30)

    # --- Thread 4: Pre-market scheduler ---
    try:
        from live_monitoring.premarket_scheduler import start_scheduler_thread
        pm_thread = start_scheduler_thread()
        _thread_status['premarket_scheduler'] = {
            'status': 'running',
            'started': datetime.now().isoformat(),
        }
        logger.info("✅ [staggered] Pre-market scheduler thread launched")
    except Exception as pm_e:
        logger.warning(f"⚠️ Pre-market scheduler failed to init: {pm_e}")
        _thread_status['premarket_scheduler'] = {'status': f'init_failed: {pm_e}'}

    # 🔥 OOM FIX: Option wall tracker thread REMOVED.
    # Duplicate of GammaTracker inside ExploitationManager.
    # Saved ~80MB by eliminating redundant yf.Ticker().option_chain() downloads.
    _thread_status['option_walls'] = {'status': 'disabled (OOM fix — duplicate of GammaTracker)'}

    logger.info("✅ All staggered threads launched (4 threads over 2 minutes)")


# ── Alpha Graph result cache (populated by background loop) ──
_alpha_graph_cache: dict = {}  # symbol → {verdict, confidence, thesis, ...}
_last_kill_shots_result: dict = {}  # cached for autonomous snapshot loop and /kill-shots-live
_last_kill_shots_at: float = 0.0
_kill_shots_running: bool = False
_KILL_SHOTS_TTL_SEC = 120.0


def _compute_regime(layers: dict, kill_chain_result: dict | None) -> str:
    """
    Compute authoritative market regime from already-fetched data in layers.
    No new API calls — uses spy_change_pct, vix, rsi_14, kill_chain verdict.

    Returns: STRONG_UPTREND | UPTREND | CHOPPY | DOWNTREND | STRONG_DOWNTREND
    """
    try:
        kc_verdict = (kill_chain_result or {}).get('verdict', '')
        vix = float(layers.get('vix') or layers.get('vix_level') or 20.0)
        rsi = float(layers.get('rsi_14') or layers.get('tech_rsi') or 50.0)

        # Derive SPY daily change from layers (gex_spot_price vs prior close proxy)
        # Use tech scorer data if available
        spy_chg = float(layers.get('spy_change_pct') or layers.get('tech_spy_change') or 0.0)

        # WAR_VETO always = strong downtrend
        if kc_verdict == 'WAR_VETO':
            return 'STRONG_DOWNTREND'

        # VIX spike + down move
        if vix > 28 and spy_chg < -0.8:
            return 'STRONG_DOWNTREND'
        if vix > 22 and spy_chg < -0.4:
            return 'DOWNTREND'
        if spy_chg < -0.3 or rsi < 38:
            return 'DOWNTREND'

        # Choppy: small move + moderate VIX
        if abs(spy_chg) < 0.15 and vix < 22:
            return 'CHOPPY'

        # Uptrend
        if spy_chg > 0.6 and rsi > 62:
            return 'STRONG_UPTREND'
        if spy_chg > 0.25 or rsi > 55:
            return 'UPTREND'

        return 'CHOPPY'
    except Exception:
        return 'UNKNOWN'


async def _auto_snapshot_loop():
    """
    Autonomous training snapshot capture — runs every 30 min during market hours.
    Saves kill-shots-live result to training JSONL without operator action.

    Market hours: 9:30am–4:00pm ET, Mon–Fri.
    Guard: skips if last auto-snapshot was < 25 min ago (prevents duplicates).
    """
    import asyncio
    from datetime import datetime, timezone, timedelta
    import pytz

    ET = pytz.timezone('America/New_York')
    INTERVAL_MIN = 30

    await asyncio.sleep(90)  # Let startup + alpha graph finish first
    logger.info("🤖 Auto-snapshot loop started")

    _last_auto_ts: datetime | None = None

    while True:
        try:
            now_et = datetime.now(ET)
            is_weekday = now_et.weekday() < 5
            market_open = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
            market_close = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
            in_market_hours = is_weekday and market_open <= now_et <= market_close

            if in_market_hours:
                # Check guard: don't save if we saved < 25 min ago
                too_soon = (_last_auto_ts is not None and 
                           (datetime.now(timezone.utc) - _last_auto_ts).total_seconds() < 25 * 60)

                if not too_soon and _last_kill_shots_result:
                    result = _last_kill_shots_result
                    result_age_s = (datetime.now(timezone.utc) - 
                                   datetime.fromisoformat(result.get('timestamp', '2000-01-01T00:00:00'))
                                   .replace(tzinfo=timezone.utc)).total_seconds()

                    # Only save if result is fresh (< 35 min old)
                    if result_age_s < 35 * 60:
                        try:
                            from backend.app.api.v1.training import save_snapshot, SnapshotRequest
                            regime = _compute_regime(result.get('layers', {}), result.get('kill_chain'))
                            req = SnapshotRequest(
                                payload=result,
                                label=result.get('reconciled_verdict') or result.get('verdict') or 'UNKNOWN',
                                note=f'Auto-captured at {now_et.strftime("%H:%M ET")}',
                                regime=regime,
                                symbol='SPY',
                                confidence=float((result.get('kill_chain') or {}).get('score') or 
                                                result.get('divergence_score') or 0),
                                signal_type='KILL_CHAIN_AUTO',
                                direction=(
                                    'BLOCKED' if 'VETO' in (result.get('reconciled_verdict') or '') else
                                    'LONG' if 'BOOST' in (result.get('reconciled_verdict') or '') else
                                    None
                                ),
                                source='auto',
                            )
                            saved = await save_snapshot(req)
                            _last_auto_ts = datetime.now(timezone.utc)
                            logger.info(f"🤖 Auto-snapshot saved: {saved.get('snapshot_id')} regime={regime} label={req.label}")
                        except Exception as snap_e:
                            logger.warning(f"⚠️ Auto-snapshot failed: {snap_e}")
                    else:
                        logger.debug(f"Auto-snapshot: result too old ({result_age_s:.0f}s), skipping")
                elif too_soon:
                    logger.debug("Auto-snapshot: too soon since last save, skipping")
        except Exception as loop_e:
            logger.warning(f"Auto-snapshot loop error: {loop_e}")

        await asyncio.sleep(INTERVAL_MIN * 60)

# ── Module-level BrainManager singleton for polling ──
_brain_singleton = None
_brain_lock = __import__('threading').Lock()

def _get_brain_manager():
    global _brain_singleton
    if _brain_singleton is None:
        with _brain_lock:
            if _brain_singleton is None:
                from live_monitoring.core.brain_manager import BrainManager
                _brain_singleton = BrainManager()
    return _brain_singleton


async def _brain_polling_loop():
    """Continuous brain polling — agents run even with zero frontend traffic."""
    import asyncio
    await asyncio.sleep(120)  # 🔥 OOM FIX: Increased from 10s to 120s to let startup finish
    while True:
        try:
            bm = _get_brain_manager()  # 🔥 OOM FIX: Singleton instead of fresh BrainManager()
            report = bm.get_report(use_cache=False)
            boost = report.get("divergence_boost", 0) if report else "N/A"
            logger.info(f"🧠 Background brain poll complete — divergence_boost={boost}")
        except Exception as e:
            logger.error(f"Brain poll failed: {e}")
        finally:
            # OOM FIX: reclaim memory after each brain poll (Finnhub + feedparser objects)
            import gc as _gc; _gc.collect()
        # OOM FIX: 30min on Render (512MB), 15min elsewhere
        _brain_interval = 1800 if os.getenv("RENDER") else 900
        await asyncio.sleep(_brain_interval)  # 30min on Render, 15min local



async def _alpha_graph_polling_loop():
    """Background loop: runs alpha graph every 10min (30min on Render), caches result for /kill-shots-live.

    OOM FIX: gated behind OPENROUTER_API_KEY — if not set, the LangGraph nodes call
    OpenRouter and fail anyway, but the enrichment fetches (yfinance×3 + StockgridClient)
    still consume ~40-80MB per cycle. Skip entirely if no key configured.
    """
    import asyncio
    # OOM FIX: skip alpha graph polling if no LLM key — enrichment fetches waste memory
    if not os.getenv("OPENROUTER_API_KEY"):
        logger.warning("⚠️ Alpha graph polling disabled — OPENROUTER_API_KEY not set")
        return
    await asyncio.sleep(60)  # Let startup finish first
    while True:
        try:
            from backend.app.graph.pipeline import run_alpha_pipeline

            # Fetch enrichment data to seed the graph state
            def _fetch_enrichment_for_graph():
                _enrich = {}
                try:
                    from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient as _SG
                    _sg = _SG(cache_ttl=300)
                    # QQQ SV delta
                    _qqq_raw = _sg.get_ticker_detail_raw("QQQ")
                    if _qqq_raw:
                        _sv_table = _qqq_raw.get("individual_short_volume_table", {})
                        _sv_items = _sv_table.get("data", []) if isinstance(_sv_table, dict) else _sv_table
                        if _sv_items and len(_sv_items) >= 2:
                            _sv_sorted = sorted(_sv_items, key=lambda x: x.get("date", "") if isinstance(x, dict) else "")
                            def _sv_val(row):
                                v = float(row.get("short_volume_pct", row.get("short_volume%", row.get("short_volume_percent", 0))) or 0)
                                return v if v > 1.0 else v * 100.0
                            _latest = round(_sv_val(_sv_sorted[-1]), 1)
                            _prev = round(_sv_val(_sv_sorted[-2]), 1)
                            _delta = round(_latest - _prev, 1)
                            _enrich["qqq_sv_delta"] = _delta
                    # SPY SV%
                    _spy_detail = _sg.get_ticker_detail("SPY")
                    if _spy_detail:
                        _enrich["spy_short_vol_pct"] = round(_spy_detail.short_volume_pct or 50.0, 2)
                    # AXLFI walls + pts_above_call_wall
                    _walls = _sg.get_option_walls_today("SPY")
                    if _walls:
                        _call_wall = getattr(_walls, "call_wall", None) or 0
                        try:
                            import yfinance as _yf
                            _spot = round(float(_yf.Ticker("SPY").fast_info.get("lastPrice") or 0), 2)
                            if _spot and _call_wall:
                                _enrich["pts_above_call_wall"] = round(_spot - _call_wall, 2)
                                if _delta and _delta > 10 and _spot > _call_wall:
                                    _enrich["qqq_reshort_spike"] = True
                        except Exception:
                            pass
                except Exception as _ee:
                    logger.warning(f"Graph enrichment fetch failed: {_ee}")
                # VIX
                try:
                    import yfinance as _yf2
                    _vix_data = _yf2.Ticker("^VIX").history(period="1d")
                    if not _vix_data.empty:
                        _enrich["vix"] = round(float(_vix_data["Close"].iloc[-1]), 2)
                except Exception:
                    pass
                return _enrich

            _enrichment = await asyncio.to_thread(_fetch_enrichment_for_graph)
            result = await asyncio.to_thread(run_alpha_pipeline, symbol="SPY", enrichment=_enrichment)
            _alpha_graph_cache["SPY"] = {
                "verdict": result.get("verdict"),
                "confidence": result.get("confidence"),
                "thesis": result.get("thesis"),
                "direction": result.get("direction"),
                "primary_risk": result.get("primary_risk"),
                "gate_result": result.get("gate_result", {}),
                "timestamp": datetime.now().isoformat(),
            }
            logger.info(f"Alpha graph cache updated: {result.get('verdict')} @ {result.get('confidence'):.2f}")
        except Exception as e:
            logger.warning(f"Alpha graph background poll failed: {e}")
        finally:
            # OOM FIX: reclaim memory after each alpha graph run
            import gc as _gc; _gc.collect()
        # OOM FIX: 30min on Render (512MB), 10min elsewhere
        _alpha_interval = 1800 if os.getenv("RENDER") else 600
        await asyncio.sleep(_alpha_interval)  # 30min on Render, 10min local


@app.get("/alpha-graph/models")
async def list_models():
    """Diagnostic: show which OpenRouter models are assigned to which roles."""
    try:
        from backend.app.graph.openrouter_client import MODEL_REGISTRY, OPENROUTER_API_KEY as _OR_KEY
        from backend.app.graph.llm_client import active_provider, provider_configured, resolve_model
        return {
            "openrouter_configured": bool(_OR_KEY),
            "llm_provider": active_provider(),
            "provider_configured": provider_configured(),
            "resolved_model": resolve_model(None),
            "gemini_mid": resolve_model(provider="gemini", tier="mid"),
            "gemini_top": resolve_model(provider="gemini", tier="top"),
            "model_registry": MODEL_REGISTRY,
            "openrouter": bool(os.getenv("OPENROUTER_API_KEY")),
            "gemini": bool(os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")),
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        return {"error": str(e), "openrouter_configured": False}


@app.post("/alpha-graph/run")
async def run_alpha_graph(payload: dict = None):
    """Run the full LangGraph alpha pipeline. Returns verdict, confidence, thesis within ~30s."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from backend.app.graph.pipeline import run_alpha_pipeline

    payload = payload or {}
    symbol = payload.get("symbol", "SPY")
    thread_id = payload.get("thread_id", None)

    # Fetch enrichment for on-demand graph run
    def _fetch_enrich_sync():
        _e = {}
        try:
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient as _SG
            _sg = _SG(cache_ttl=300)
            _qqq_raw = _sg.get_ticker_detail_raw("QQQ")
            if _qqq_raw:
                _sv_table = _qqq_raw.get("individual_short_volume_table", {})
                _sv_items = _sv_table.get("data", []) if isinstance(_sv_table, dict) else _sv_table
                if _sv_items and len(_sv_items) >= 2:
                    _sv_sorted = sorted(_sv_items, key=lambda x: x.get("date", "") if isinstance(x, dict) else "")
                    def _sv_val(row):
                        v = float(row.get("short_volume_pct", row.get("short_volume%", row.get("short_volume_percent", 0))) or 0)
                        return v if v > 1.0 else v * 100.0
                    _delta = round(_sv_val(_sv_sorted[-1]) - _sv_val(_sv_sorted[-2]), 1)
                    _e["qqq_sv_delta"] = _delta
            _walls = _sg.get_option_walls_today(symbol)
            if _walls:
                _call_wall = getattr(_walls, "call_wall", None) or 0
                try:
                    import yfinance as _yf
                    _spot = round(float(_yf.Ticker(symbol).fast_info.get("lastPrice") or 0), 2)
                    if _spot and _call_wall:
                        _e["pts_above_call_wall"] = round(_spot - _call_wall, 2)
                        if _e.get("qqq_sv_delta", 0) > 10 and _spot > _call_wall:
                            _e["qqq_reshort_spike"] = True
                except Exception:
                    pass
        except Exception:
            pass
        try:
            import yfinance as _yf2
            _vix = _yf2.Ticker("^VIX").history(period="1d")
            if not _vix.empty:
                _e["vix"] = round(float(_vix["Close"].iloc[-1]), 2)
        except Exception:
            pass
        return _e

    loop = asyncio.get_event_loop()
    with ThreadPoolExecutor(max_workers=1) as pool:
        _enrichment_data = await loop.run_in_executor(pool, _fetch_enrich_sync)
        final_state = await loop.run_in_executor(
            pool, lambda: run_alpha_pipeline(symbol=symbol, thread_id=thread_id, enrichment=_enrichment_data)
        )

    return {
        "run_id": final_state.get("run_id"),
        "symbol": final_state.get("symbol"),
        "verdict": final_state.get("verdict"),
        "confidence": final_state.get("confidence"),
        "thesis": final_state.get("thesis"),
        "primary_risk": final_state.get("primary_risk"),
        "direction": final_state.get("direction"),
        "gate_result": final_state.get("gate_result"),
        "errors": final_state.get("errors", []),
        "node_timings": final_state.get("node_timings", {}),
    }


@app.get("/alpha-graph/state/{thread_id}")
async def get_alpha_graph_state(thread_id: str):
    """Retrieve the last checkpointed state for a given thread_id."""
    from backend.app.graph.pipeline import get_pipeline_state
    state = get_pipeline_state(thread_id)
    if not state:
        return {"error": "No state found for thread_id", "thread_id": thread_id}
    return {
        "thread_id": thread_id,
        "verdict": state.get("verdict"),
        "confidence": state.get("confidence"),
        "thesis": state.get("thesis"),
        "node_timings": state.get("node_timings", {}),
        "errors": state.get("errors", []),
    }

@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "status": "ALPHA TERMINAL API ONLINE",
        "version": "1.0.0",
        "savage_agents": "enabled",
        "timestamp": datetime.now().isoformat()
    }


@app.get("/health")
async def health():
    """Health check"""
    return {
        "status": "healthy",
        "monitor_available": MONITOR_AVAILABLE,
        "timestamp": datetime.now().isoformat()
    }


# Removed duplicate /kill-chain route (was dead code — FastAPI uses first match)


@app.get("/paper-trades")
async def paper_trades():
    """Paper trade log for economic surprise signals."""
    try:
        from live_monitoring.paper_trade_scheduler import get_paper_trades
        trades = get_paper_trades()
        clean = [t for t in trades if t.get('correct') is not None and not t.get('macro_filtered')]
        wins = sum(1 for t in clean if t['correct'])
        return {
            'total_trades': len(trades),
            'clean_trades': len(clean),
            'clean_accuracy': f'{wins}/{len(clean)}={wins/len(clean)*100:.0f}%' if clean else 'N/A',
            'trades': trades,
        }
    except Exception as e:
        return {"error": str(e), "trades": []}


@app.get("/dp-snapshots")
async def dp_snapshots():
    """Dark pool snapshot timeseries."""
    try:
        import sqlite3
        db_path = '/tmp/dp_timeseries.db'
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            rows = conn.execute(
                "SELECT timestamp, symbol, short_vol_pct, json_data FROM dp_snapshots ORDER BY id DESC LIMIT 20"
            ).fetchall()
            conn.close()
            import json as _json
            snapshots = [{"timestamp": r[0], "symbol": r[1], "short_vol_pct": r[2], "data": _json.loads(r[3])} for r in rows]
            return {"total": len(snapshots), "snapshots": snapshots}
        return {"total": 0, "snapshots": [], "note": "recorder not yet started"}
    except Exception as e:
        return {"error": str(e)}


@app.get("/signal-diffs")
async def signal_diffs():
    """AXLFI signal regime changes."""
    try:
        inst = _pipe_instances.get('signal_differ')
        if inst:
            return inst.get_latest()
        from live_monitoring.enrichment.apis.axlfi_signal_differ import AXLFISignalDiffer
        return AXLFISignalDiffer().get_latest()
    except Exception as e:
        return {"error": str(e)}


@app.get("/volume-spikes")
async def volume_spikes():
    """SPY intraday volume spike events."""
    try:
        inst = _pipe_instances.get('volume_spikes')
        if inst:
            return inst.get_latest()
        from live_monitoring.enrichment.apis.volume_spike_detector import VolumeSpikeDetector
        return VolumeSpikeDetector().get_latest()
    except Exception as e:
        return {"error": str(e)}


@app.get("/option-walls")
async def option_walls():
    """SPY/QQQ/IWM option wall levels."""
    try:
        inst = _pipe_instances.get('option_walls')
        if inst:
            return inst.get_latest()
        from live_monitoring.enrichment.apis.option_wall_tracker import OptionWallTracker
        return OptionWallTracker().get_latest()
    except Exception as e:
        return {"error": str(e)}


@app.get("/startup-errors")
async def startup_errors():
    """Expose startup init errors — use this when thread-status shows missing/failed threads."""
    return {
        "errors": _startup_errors,
        "has_errors": len(_startup_errors) > 0,
        "timestamp": datetime.now().isoformat(),
    }


@app.get("/thread-status")
async def thread_status():
    """Diagnostic: status of all background data capture threads."""
    return {
        "threads": _thread_status,
        "instances": {k: type(v).__name__ for k, v in _pipe_instances.items()},

        "timestamp": datetime.now().isoformat(),
    }


@app.get("/signal-intel")
async def signal_intel():
    """Full tactical signal intelligence — answers all manager questions in one call."""
    try:
        from live_monitoring.enrichment.apis.signal_intel_engine import SignalIntelEngine
        engine = SignalIntelEngine()
        return engine.generate_report()
    except Exception as e:
        logger.error(f"Signal intel failed: {e}", exc_info=True)
        return {"error": str(e)}


@app.get("/morning-brief")
async def morning_brief():
    """Today's trader brief — zero-click, auto-generated by pre-market scheduler."""
    try:
        from live_monitoring.enrichment.apis.morning_brief_generator import MorningBriefGeneratorAPI
        return MorningBriefGeneratorAPI.get_latest()
    except Exception as e:
        logger.error(f"Morning brief failed: {e}", exc_info=True)
        return {"error": str(e)}


@app.get("/morning-brief/generate")
async def morning_brief_generate():
    """Force-generate today's brief (for testing / manual trigger)."""
    try:
        from live_monitoring.enrichment.apis.morning_brief_generator import MorningBriefGeneratorAPI
        gen = MorningBriefGeneratorAPI()
        return gen.generate(force=True)
    except Exception as e:
        logger.error(f"Morning brief generate failed: {e}", exc_info=True)
        return {"error": str(e)}


@app.get("/kill-shots-live")
async def kill_shots_live():
    """
    Pulse bar and Signal Chain read this on every page.
    A fresh payload is returned immediately. A cold compute runs off the event
    loop so it cannot freeze /signals and the rest of the terminal.
    """
    import threading
    import time as _time
    global _kill_shots_running
    now = _time.time()
    fresh = bool(
        _last_kill_shots_result
        and _last_kill_shots_at
        and (now - _last_kill_shots_at) < _KILL_SHOTS_TTL_SEC
    )
    if fresh:
        return _last_kill_shots_result
    if not _kill_shots_running:
        _kill_shots_running = True

        def _bg() -> None:
            global _kill_shots_running
            try:
                _compute_kill_shots_payload()
            except Exception as exc:
                logger.error("kill-shots background compute failed: %s", exc)
            finally:
                _kill_shots_running = False

        threading.Thread(target=_bg, name="kill-shots-live", daemon=True).start()
    if _last_kill_shots_result:
        return _last_kill_shots_result
    return {
        "warming": True,
        "verdict": None,
        "reconciled_verdict": None,
        "layers": {},
    }


def _compute_kill_shots_payload():
    """Heavy scorer fan-out. Never call this on the request thread."""
    import time as _time
    global _last_kill_shots_result, _last_kill_shots_at
    try:
        score = 0
        layers = {}
        reasons = []
        now_iso = datetime.now().isoformat()
        today_str = datetime.now().strftime("%Y-%m-%d")

        # Import scorers
        from backend.app.signals.brain_scorer import BrainScorer
        from backend.app.signals.cot_scorer import CotScorer
        from backend.app.signals.gex_scorer import GexScorer
        from backend.app.signals.fed_dp_scorer import FedDpScorer
        from backend.app.signals.combined_scorer import CombinedScorer
        from backend.app.signals.tech_scorer import TechScorer
        from backend.app.signals.geo_scorer import GeoScorer
        from backend.app.signals.dp_trend_scorer import DpTrendScorer
        from backend.app.signals.opex_scorer import OpexScorer
        from backend.app.signals.sentiment_scorer import SentimentScorer
        from backend.app.signals.signal_schema import SignalResult
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

        class _Pool(ThreadPoolExecutor):
            """Do not wait for timed-out scorer threads. shutdown(wait=True) was freezing the API."""

            def __exit__(self, exc_type, exc, tb):
                self.shutdown(wait=False, cancel_futures=True)
                return False

        SCORER_TIMEOUT = 8  # seconds — per scorer

        def _safe_eval(name, fn):
            """Run a scorer with timeout. Returns empty result if it hangs."""
            from concurrent.futures import ThreadPoolExecutor
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                future = executor.submit(fn)
                return future.result(timeout=SCORER_TIMEOUT)
            except FuturesTimeout:
                logger.warning(f"⏰ {name} timed out after {SCORER_TIMEOUT}s — returning empty")
                return SignalResult(
                    name=name, slug=f"{name.lower()}-timeout-{today_str}",
                    boost=0, active=False, timestamp=now_iso,
                    source_date=today_str, raw={"error": f"Timeout after {SCORER_TIMEOUT}s"}
                )
            except Exception as e:
                logger.warning(f"💥 {name} failed: {e}")
                return SignalResult(
                    name=name, slug=f"{name.lower()}-error-{today_str}",
                    boost=0, active=False, timestamp=now_iso,
                    source_date=today_str, raw={"error": str(e)}
                )
            finally:
                executor.shutdown(wait=False, cancel_futures=True)

        # Evaluate — all 5 scorers in parallel (max 8s each)
        # FED_DP and COMBINED have soft dependencies but can run with defaults
        # and be re-evaluated if needed — the data they need is in layers after aggregation
        with _Pool(max_workers=10) as _par_pool:
            _brain_fut    = _par_pool.submit(lambda: _safe_eval("BRAIN", lambda: BrainScorer().evaluate()))
            _cot_fut      = _par_pool.submit(lambda: _safe_eval("COT", lambda: CotScorer().evaluate(symbol="ES")))
            _gex_fut      = _par_pool.submit(lambda: _safe_eval("GEX", lambda: GexScorer().evaluate(cot_boost=0)))
            _fed_dp_fut   = _par_pool.submit(lambda: _safe_eval("FED_DP", lambda: FedDpScorer().evaluate(brain_reasons=[])))
            _tech_fut     = _par_pool.submit(lambda: _safe_eval("TECH", lambda: TechScorer().evaluate()))
            _geo_fut      = _par_pool.submit(lambda: _safe_eval("GEO", lambda: GeoScorer().evaluate()))
            _dp_trend_fut = _par_pool.submit(lambda: _safe_eval("DP_TREND", lambda: DpTrendScorer().evaluate()))
            _opex_fut      = _par_pool.submit(lambda: _safe_eval("OPEX", lambda: OpexScorer().evaluate()))
            _sentiment_fut = _par_pool.submit(lambda: _safe_eval("SENTIMENT", lambda: SentimentScorer().evaluate()))
            # COMBINED needs gex+cot — run with empty defaults, re-run after if needed
            _empty_sr = lambda name: SignalResult(name=name, slug=f"{name.lower()}-empty", boost=0, active=False, timestamp=now_iso, source_date=today_str, raw={})
            _combined_fut = _par_pool.submit(lambda: _safe_eval("COMBINED", lambda: CombinedScorer().evaluate(gex_result=_empty_sr("GEX"), cot_result=_empty_sr("COT"))))
            brain_res     = _brain_fut.result()
            cot_res       = _cot_fut.result()
            gex_res       = _gex_fut.result()
            fed_dp_res    = _fed_dp_fut.result()
            tech_res      = _tech_fut.result()
            geo_res       = _geo_fut.result()
            dp_trend_res  = _dp_trend_fut.result()
            opex_res      = _opex_fut.result()
            sentiment_res = _sentiment_fut.result()
            combined_res  = _combined_fut.result()

        # Re-run COMBINED with actual gex+cot results (pure Python, instant)
        try:
            combined_res = CombinedScorer().evaluate(gex_result=gex_res, cot_result=cot_res)
        except Exception:
            pass  # keep the parallel result if re-run fails

        # Aggregate Results
        for res in [brain_res, cot_res, gex_res, fed_dp_res, tech_res, geo_res, dp_trend_res, opex_res, sentiment_res, combined_res]:
            score += res.boost
            reasons.extend(res.reasons)
            
            # Map back to flat 'layers' dict for backward-compatibility
            # and to feed the existing SignalExplainer
            prefix = res.name.lower()
            layers[f"{prefix}_boost"] = res.boost
            layers[f"{prefix}_slug"] = res.slug
            layers[f"{prefix}_source_date"] = res.source_date
            layers[f"{prefix}_timestamp"] = res.timestamp
            
            # Merge raw data directly into layers
            for k, v in res.raw.items():
                layers[k] = v

        # ── VERDICT & ACTION PLAN ──────────────────────────────────────────
        from backend.app.signals.verdict_utils import compute_verdict
        verdict, action, action_plan = compute_verdict(score)

        # ── ENRICH LAYERS: all API calls in parallel (AXLFI + Fed + QQQ + spot) ──
        # Hard 7s timeout per call — never block the endpoint
        from concurrent.futures import ThreadPoolExecutor as _EnrichPool, TimeoutError as _EnrichTimeout

        def _fetch_axlfi_walls():
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient as _SG
            _sg = _SG(cache_ttl=300)
            return _sg.get_option_walls_today("SPY")

        def _fetch_fed_calendar():
            from live_monitoring.enrichment.apis.te_calendar_scraper import TECalendarScraper as _TEC
            _te = _TEC(cache_ttl=300)
            return _te.get_hours_until_next_critical()

        def _fetch_spy_spot():
            import yfinance as _yf
            info = _yf.Ticker("SPY").fast_info
            return round(float(info.get("lastPrice") or info.get("regularMarketPrice") or 0), 2)

        def _fetch_qqq_sv_raw():
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient as _SG
            _sg = _SG(cache_ttl=300)
            return _sg.get_ticker_detail_raw("QQQ")

        def _fetch_spy_walls_raw():
            from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient as _SG
            _sg = _SG(cache_ttl=300)
            return _sg.get_option_walls("SPY")

        with _Pool(max_workers=5) as _ep:
            _axlfi_f  = _ep.submit(_fetch_axlfi_walls)
            _fed_f    = _ep.submit(_fetch_fed_calendar)
            _spot_f   = _ep.submit(_fetch_spy_spot)
            _qqq_f    = _ep.submit(_fetch_qqq_sv_raw)
            _swalls_f = _ep.submit(_fetch_spy_walls_raw)

            # AXLFI walls
            try:
                _walls = _axlfi_f.result(timeout=7)
                if _walls:
                    layers["axlfi_call_wall"] = getattr(_walls, "call_wall", None)
                    layers["axlfi_put_wall"] = getattr(_walls, "put_wall", None)
            except (_EnrichTimeout, Exception) as _e:
                logger.warning(f"AXLFI walls fetch failed: {_e}")

            # Spot price — prefer GEX scorer, fall back to yfinance
            _spot = layers.get("gex_spot_price") or 0
            if not _spot or float(_spot) == 0.0:
                try:
                    _spot = _spot_f.result(timeout=7) or 0
                    if _spot:
                        layers["gex_spot_price"] = _spot
                except (_EnrichTimeout, Exception):
                    pass
            layers["axlfi_spot"] = _spot or None
            _call_wall = layers.get("axlfi_call_wall")
            if _spot and _call_wall:
                layers["axlfi_signal"] = "ABOVE_CALL_WALL" if float(_spot) > float(_call_wall) else "BETWEEN_WALLS"

            # Fed calendar
            try:
                _veto = _fed_f.result(timeout=7)
                if _veto:
                    _hours, _event = _veto
                    layers["fed_veto_hours"] = round(_hours, 1) if _hours else None
                    layers["fed_veto_next"] = _event
                    if _hours and _hours <= 4:
                        layers["fed_veto"] = f"CRITICAL EVENT IN {_hours:.1f}h: {_event}"
            except (_EnrichTimeout, Exception) as _e:
                logger.warning(f"Fed calendar fetch failed: {_e}")

            # QQQ short vol delta
            try:
                _qqq_raw = _qqq_f.result(timeout=7)
                if _qqq_raw:
                    _sv_table = _qqq_raw.get("individual_short_volume_table", {})
                    _sv_items = _sv_table.get("data", []) if isinstance(_sv_table, dict) else _sv_table
                    if _sv_items and len(_sv_items) >= 2:
                        _sv_sorted = sorted(_sv_items, key=lambda x: x.get("date", "") if isinstance(x, dict) else "")
                        _latest_sv = _sv_sorted[-1]
                        _prev_sv = _sv_sorted[-2]
                        def _sv_val(row):
                            v = float(row.get("short_volume_pct", row.get("short_volume%", row.get("short_volume_percent", 0))) or 0)
                            return v if v > 1.0 else v * 100.0
                        _qqq_latest_sv = round(_sv_val(_latest_sv), 1)
                        _qqq_prev_sv = round(_sv_val(_prev_sv), 1)
                        _qqq_delta = round(_qqq_latest_sv - _qqq_prev_sv, 1)
                        layers["qqq_sv_latest"] = _qqq_latest_sv
                        layers["qqq_sv_prev"] = _qqq_prev_sv
                        layers["qqq_sv_delta"] = _qqq_delta
                        if _qqq_delta > 10 and layers.get("axlfi_signal") == "ABOVE_CALL_WALL":
                            layers["qqq_reshort_spike"] = True
                            layers["qqq_reshort_note"] = (
                                f"QQQ short vol +{_qqq_delta}pp in 1 day while SPY above call wall "
                                f"= institutions re-shorting into strength = squeeze fuel"
                            )
            except (_EnrichTimeout, Exception) as _e:
                logger.warning(f"QQQ SV delta fetch failed: {_e}")
                layers["_debug_qqq_error"] = str(_e)

            # SPY session trend
            try:
                _walls_raw = _swalls_f.result(timeout=7)
                if _walls_raw:
                    _today_walls = list((_walls_raw.get("option_walls") or {}).values())
                    if _today_walls:
                        _tw = _today_walls[-1] if isinstance(_today_walls[-1], dict) else {}
                        layers["spy_session_trend"] = _tw.get("trend") or _tw.get("read")
            except (_EnrichTimeout, Exception) as _e:
                logger.warning(f"SPY session trend fetch failed: {_e}")

        # ── ENRICH LAYERS: politician_tickers (from brain_scorer raw data) ────
        try:
            _pol_details = layers.get("politician_details", []) or []
            _pol_tickers = [
                d.get("ticker") for d in _pol_details
                if d.get("type") == "buy" and not d.get("is_routine")
            ]
            layers["politician_tickers"] = [t for t in _pol_tickers if t]
            layers["politician_cluster"] = layers.get("politician_cluster", len(_pol_details))
            layers["politician_signal"] = (
                f"CLUSTER_BUY: {len(_pol_tickers)} non-routine buys"
                if _pol_tickers else "NONE"
            )
        except Exception as _pol_exc:
            logger.warning(f"Politician enrichment failed: {_pol_exc}")

        # ── ALPHA GRAPH (read from cache — graph runs async in background) ─────
        try:
            _cached = _alpha_graph_cache.get("SPY", {})
            layers["alpha_graph_verdict"] = _cached.get("verdict")
            layers["alpha_graph_confidence"] = _cached.get("confidence")
            layers["alpha_graph_thesis"] = _cached.get("thesis")
            layers["alpha_graph_direction"] = _cached.get("direction")
            layers["alpha_graph_primary_risk"] = _cached.get("primary_risk")
            layers["alpha_graph_gate"] = _cached.get("gate_result", {})
            layers["alpha_graph_last_run"] = _cached.get("timestamp")
        except Exception as _ag_exc:
            logger.warning(f"Alpha graph cache read failed: {_ag_exc}")
            layers["alpha_graph_verdict"] = None

        # ── ENRICH LAYERS: absorption (file read — fast, no API call) ───────────
        try:
            from live_monitoring.enrichment.apis.volume_spike_detector import VolumeSpikeDetector
            _vs_inst = _pipe_instances.get('volume_spikes')
            _vs_data = _vs_inst.get_latest() if _vs_inst else VolumeSpikeDetector().get_latest()
            if _vs_data:
                _spikes = _vs_data.get("spikes", [])
                _absorption = [
                    s for s in _spikes
                    if s.get("ratio", 0) > 2.5 and abs(s.get("move", 99)) < 0.15
                ]
                if _absorption:
                    _abs = _absorption[-1]
                    layers["absorption_detected"] = True
                    layers["absorption_price"] = _abs.get("close")
                    layers["absorption_vol_ratio"] = _abs.get("ratio")
                    layers["absorption_time"] = _abs.get("time")
                else:
                    layers["absorption_detected"] = False
                layers["volume_spikes_today"] = len(_spikes)
        except Exception as _vs_exc:
            logger.warning(f"Volume spike enrichment failed: {_vs_exc}")

        # ── COMBINED re-run with enrichment data (AXLFI, QQQ reshort, politician) ──
        # The first COMBINED run happened before enrichment — re-run now with full data
        try:
            # Inject enrichment data into gex_result.raw so CombinedScorer can read it
            gex_res.raw["axlfi_signal"] = layers.get("axlfi_signal")
            gex_res.raw["pts_above_call_wall"] = layers.get("pts_above_call_wall") or layers.get("axlfi_call_wall") and layers.get("axlfi_spot") and round(float(layers.get("axlfi_spot", 0)) - float(layers.get("axlfi_call_wall", 0)), 2)
            gex_res.raw["qqq_reshort_spike"] = layers.get("qqq_reshort_spike", False)
            gex_res.raw["politician_cluster"] = layers.get("politician_cluster", 0)
            gex_res.raw["politician_buys"] = len([t for t in layers.get("politician_tickers", []) if t])
            combined_enriched = CombinedScorer().evaluate(gex_result=gex_res, cot_result=cot_res)
            # Update score delta (remove old combined boost, add new)
            score = score - combined_res.boost + combined_enriched.boost
            combined_res = combined_enriched
            layers["combined_boost"] = combined_res.boost
            layers["combined_slug"] = combined_res.slug
        except Exception as _ce:
            logger.warning(f"Combined enriched re-run failed: {_ce}")

        # ── KILL CHAIN (uses enriched layers — pts_above_call_wall, qqq_reshort_spike) ──
        kill_chain_result = {}
        try:
            from backend.app.signals.kill_chain import compute_kill_chain
            kill_chain_result = compute_kill_chain()
            # Merge kill chain outputs back into layers for downstream use
            layers["kill_chain_confluence"] = kill_chain_result.get("confluence")
            layers["kill_chain_bullish_pts"] = kill_chain_result.get("bullish_pts")
            layers["kill_chain_bearish_pts"] = kill_chain_result.get("bearish_pts")
            layers["pts_above_call_wall"] = (
                kill_chain_result.get("layer_4", {}).get("pts_above_call_wall")
                or kill_chain_result.get("raw", {}).get("pts_above_call_wall")
                or layers.get("pts_above_call_wall")
            )
        except Exception as _kc_exc:
            logger.warning(f"Kill chain failed: {_kc_exc}")

        # ── LLM EXPLANATIONS (last — sees full enriched layers) ───────────────
        explanations = {}
        try:
            from backend.app.signals.signal_explainer import SignalExplainer
            explainer = SignalExplainer()
            explanations = explainer.explain_unified(layers)
        except Exception as e:
            logger.warning(f"LLM explanations skipped: {e}")

        # Map explanations directly into layers for Phase 3 Pillar UI mapping
        for key, text in explanations.items():
            layers[f"explanation_{key}"] = text

        # ── RECONCILED VERDICT (GAP 4) ─────────────────────────────────────────
        # Synthesizes divergence verdict vs kill chain verdict into a single
        # actionable output. Does NOT modify either source score.
        kc_verdict = kill_chain_result.get('verdict', 'NEUTRAL') if kill_chain_result else 'NEUTRAL'
        kc_confluence = kill_chain_result.get('confluence', 'WAITING') if kill_chain_result else 'WAITING'
        kc_war_veto = kc_verdict == 'WAR_VETO'
        kc_layer_macro = (kill_chain_result.get('layer_macro') or {}) if kill_chain_result else {}
        rsi_14 = layers.get('rsi_14') or layers.get('tech_rsi')

        reconciled = verdict  # start from divergence verdict
        reconciliation_reasons = []

        # Rule 1: WAR_VETO always wins — override any BOOST
        if kc_war_veto:
            oil_src = kc_layer_macro.get('oil_wti_source', 'unknown')
            oil_val = kc_layer_macro.get('oil_wti')
            war_val = kc_layer_macro.get('value', 0)
            reconciled = 'WATCH'
            reconciliation_reasons.append(
                f'WAR_VETO active (war_status={war_val}/10, oil=${oil_val} src={oil_src}) — '
                f'LONG suppressed regardless of divergence score'
            )
            if oil_src == 'manual':
                reconciliation_reasons.append(
                    'WARNING: oil_wti_source=manual — WAR_VETO driven by MANUAL_OIL_PRICE env var, '
                    'not live feed. Verify MANUAL_OIL_PRICE is intentional before trusting veto.'
                )

        # Rule 2: RSI overbought (>70) downgrades BOOST → HOLD
        elif rsi_14 and float(rsi_14) > 70 and reconciled == 'BOOST':
            reconciled = 'HOLD'
            reconciliation_reasons.append(
                f'RSI {float(rsi_14):.1f} overbought — BOOST downgraded to HOLD'
            )

        # Rule 3: Kill chain DOUBLE or VETO → downgrade BOOST to BUY (partial confluence)
        elif kc_confluence in ('DOUBLE', 'VETO') and reconciled == 'BOOST':
            reconciled = 'BUY'
            reconciliation_reasons.append(
                f'Kill chain {kc_confluence} (need TRIPLE for full BOOST) — downgraded to BUY'
            )

        # Rule 4: Kill chain WAITING/SINGLE + divergence BOOST = conflicting signals → HOLD
        elif kc_confluence in ('WAITING', 'SINGLE') and reconciled == 'BOOST':
            reconciled = 'HOLD'
            reconciliation_reasons.append(
                f'Kill chain {kc_confluence} contradicts divergence BOOST — HOLD until confluence aligns'
            )

        if not reconciliation_reasons:
            reconciliation_reasons.append(
                f'Divergence {verdict} and kill chain {kc_verdict} ({kc_confluence}) aligned — no override'
            )

        war_veto_transparency = None
        if kc_war_veto:
            oil_src = kc_layer_macro.get('oil_wti_source', 'unknown')
            war_veto_transparency = {
                'source': 'macro_overlay',
                'war_status': kc_layer_macro.get('value'),
                'oil_wti': kc_layer_macro.get('oil_wti'),
                'oil_wti_source': oil_src,
                'manual_oil_warning': oil_src == 'manual',
                'veto_reason': kc_layer_macro.get('veto_reason'),
            }

        # Compute authoritative regime and inject into response
        regime = _compute_regime(layers, kill_chain_result)
        layers['regime'] = regime  # also available in layers for downstream use

        result_payload = {
            'divergence_score': score,
            'verdict': verdict,
            'reconciled_verdict': reconciled,
            'reconciliation_reasons': reconciliation_reasons,
            'war_veto_transparency': war_veto_transparency,
            'action': action,
            'action_plan': action_plan,
            'layers': layers,
            'reasons': reasons,
            'explanations': explanations,
            'kill_chain': kill_chain_result,
            'regime': regime,
            'timestamp': now_iso,
        }
        # Cache for autonomous snapshot loop and the next pulse-bar poll
        _last_kill_shots_result = result_payload
        _last_kill_shots_at = _time.time()
        return result_payload
    except Exception as e:
        logger.error(f"Kill Shots Live Error: {e}")
        return {"error": str(e)}


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    """Global exception handler"""
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc)}
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)

