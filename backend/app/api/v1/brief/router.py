"""
brief/router.py — OOM-SAFE endpoint for GET /brief/master.

MEMORY BUDGET: Render 512MB total, ~127MB baseline (Python + FastAPI + all imports).
Available: ~385MB for runtime data.

KEY INSIGHT: The old version ran GEX, COT, and FedWatch 2-3x each because
fetch_derivatives(), fetch_kill_chain(), and the old KillChainEngine all
created independent client instances. This alone consumed ~320MB runtime.

FIX: 3-wave architecture where Wave 1 fetches shared primitives (GEX, COT,
FedWatch), then Wave 2 builds derived layers (derivatives, kill_chain) from
that shared data with ZERO additional API calls.

Wave 1 (PRIMITIVES, 2 workers):  GEX + COT + FedWatch + Veto
Wave 2 (DERIVED, sync):          build_derivatives() + build_kill_chain()
                                 from shared Wave 1 data — no threads needed
Wave 3 (PARALLEL, 2 workers):    hidden_hands + macro + thresholds + nowcast
                                 + adp + gdp + jobless + pivots + squeeze

Expected peak: ~127MB + ~80MB (GEX) + ~50MB (brain) = ~257MB
"""
import asyncio
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter

_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from .cache import get_cache, merge_with_last_good, set_cache, _brief_lock
from .alert_engine import PreSignalAlertEngine
from .fetchers.core import (
    fetch_macro_regime, fetch_fedwatch, fetch_veto,
    fetch_nowcast, fetch_thresholds, fetch_hidden_hands,
    fetch_economic_calendar,
    fetch_gex_shared, fetch_cot_shared,
    build_derivatives, build_kill_chain,
)
from .fetchers.signals import (
    fetch_adp_prediction, fetch_gdp_nowcast, fetch_jobless_claims,
    fetch_pivots, fetch_squeeze_context,
    fetch_darkpool_context, fetch_vol_regime, fetch_axlfi_walls, fetch_ta_consensus
)

logger        = logging.getLogger(__name__)
router        = APIRouter()
_alert_engine = PreSignalAlertEngine()

def _attach_regime_trajectory(results: dict) -> None:
    """Analog scorer regime framing — same MinMax math; trajectory is declarative only."""
    try:
        from analog.analog_scorer import score_analogs

        ar = score_analogs()
        results["regime_trajectory"] = ar.regime_trajectory
    except Exception as e:
        logger.warning("regime_trajectory attach failed: %s", e)
        results["regime_trajectory"] = {
            "error": str(e),
            "current_analog": "1990",
            "trajectory_analog": "1973",
            "model_note": "",
            "actual_trigger_conditions": [],
            "2022_note": "",
            "next_data_gates": []
        }


def _build_data_quality_flags(results: dict) -> dict:
    """Summarize degraded layers so consumers can separate signal vs data-quality risk."""
    degraded_layers = {}
    for key, value in results.items():
        if isinstance(value, dict) and value.get("error"):
            degraded_layers[key] = value.get("error")

    env_warnings = {}
    adp = results.get("adp_prediction", {})
    if isinstance(adp, dict):
        if adp.get("consensus_source") == "ner_pulse_baseline":
            env_warnings["adp_consensus_fallback"] = (
                "ADP consensus from 40K baseline — calendar/FF/TE page all failed"
            )
        elif adp.get("consensus") == 150000:
            env_warnings["adp_consensus_fallback"] = "legacy 150K consensus — investigate stale path"
    jobless = results.get("jobless_claims", {})
    if isinstance(jobless, dict) and jobless.get("error"):
        env_warnings["jobless_claims"] = jobless.get("error")
    hidden = results.get("hidden_hands", {})
    if isinstance(hidden, dict) and hidden.get("finnhub_signals") == []:
        env_warnings["finnhub_signals"] = "No Finnhub signals in payload"

    return {
        "integrity_status": "DEGRADED" if degraded_layers or env_warnings else "OK",
        "degraded_layers": degraded_layers,
        "warnings": env_warnings,
    }


async def _run_wave(
    wave: dict,
    loop,
    max_workers: int = 2,
    wave_budget_s: float = 18.0,
) -> dict:
    """Run a wave of fetchers in a bounded ThreadPoolExecutor.

    CRITICAL RENDER FIX: Acquire `sem` BEFORE starting `asyncio.wait_for` so
    queued tasks never burn their timeout while waiting for a worker slot, and
    cap concurrency at 2 workers so Render's shared vCPU/GIL is not starved.
    """
    sem = asyncio.Semaphore(max_workers)
    wave_deadline = time.monotonic() + wave_budget_s

    async def _run_one(key: str, fn, timeout_s: int):
        async with sem:
            remaining_wave = wave_deadline - time.monotonic()
            if remaining_wave <= 0.25:
                logger.warning(f"Layer {key} skipped: wave budget {wave_budget_s}s exhausted")
                return key, {'error': f'wave budget {wave_budget_s}s exhausted'}
            eff_timeout = min(float(timeout_s), remaining_wave)
            try:
                value = await asyncio.wait_for(
                    loop.run_in_executor(executor, fn),
                    timeout=eff_timeout,
                )
                return key, value
            except asyncio.TimeoutError:
                logger.warning(f"Layer {key} timed out after {eff_timeout:.1f}s")
                return key, {'error': f'timeout after {eff_timeout:.1f}s'}
            except Exception as e:
                logger.error(f"Layer {key} failed: {e}")
                return key, {'error': str(e)}

    executor = ThreadPoolExecutor(max_workers=max_workers)
    try:
        tasks = [_run_one(key, fn, timeout) for key, (fn, timeout) in wave.items()]
        pairs = await asyncio.gather(*tasks)
        return {k: v for k, v in pairs}
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


@router.get("/brief/master")
async def master_brief():
    """
    Unified intelligence brief — deduped 3-wave, 3-min TTL cache.

    Wave 1: GEX + COT + FedWatch + Veto (shared primitives)
    Wave 2: build_derivatives + build_kill_chain (from shared data, sync)
    Wave 3: hidden_hands + macro + thresholds + nowcast + ADP + GDP + jobless + pivots + squeeze
    """
    # ── Fast path: cache hit (trajectory already attached before set_cache) ──
    cached = get_cache()
    if cached is not None:
        return cached

    # ── Slow path: compute under mutex ───────────────────────────────────────
    async with _brief_lock:
        cached = get_cache()
        if cached is not None:
            return cached

        t0   = time.time()
        loop = asyncio.get_running_loop()
        results = {}

        # ── Wave 1: SHARED PRIMITIVES (2 workers avoids 0.1-vCPU GIL thrash) ─
        wave1 = {
            '_gex':             (fetch_gex_shared,   10),
            '_cot':             (fetch_cot_shared,   8),
            'fed_intelligence': (fetch_fedwatch,     8),
            'economic_veto':    (fetch_veto,         8),
        }
        w1 = await _run_wave(wave1, loop, max_workers=3, wave_budget_s=11.0)
        results['fed_intelligence'] = w1.get('fed_intelligence', {'error': 'timeout'})
        results['economic_veto']    = w1.get('economic_veto', {'error': 'timeout'})

        gex_shared = w1.get('_gex', {'error': 'timeout'})
        cot_shared = w1.get('_cot', {'error': 'timeout'})

        # ── Wave 2: DERIVED LAYERS (sync — zero API calls, just dict transforms) ─
        results['derivatives']      = build_derivatives(gex_shared, cot_shared)
        results['kill_chain_state'] = build_kill_chain(
            gex_shared, cot_shared,
            results['fed_intelligence'],
        )

        # ── Wave 3: REMAINING LAYERS (fast API/singleton layers first, 2 workers) ─
        wave3 = {
            'macro_regime':       (fetch_macro_regime,      8),
            'vol_regime':         (fetch_vol_regime,        8),
            'axlfi_walls':        (fetch_axlfi_walls,       8),
            'dark_pool':          (fetch_darkpool_context,  8),
            'pivots':             (fetch_pivots,            7),
            'nowcast':            (fetch_nowcast,           7),
            'dynamic_thresholds': (fetch_thresholds,        7),
            'adp_prediction':     (fetch_adp_prediction,    6),
            'gdp_nowcast':        (fetch_gdp_nowcast,       6),
            'jobless_claims':     (fetch_jobless_claims,    6),
            'hidden_hands':       (fetch_hidden_hands,      8),
            'economic_calendar':  (fetch_economic_calendar, 10),
            'squeeze_context':    (fetch_squeeze_context,   6),
            'ta_consensus':       (fetch_ta_consensus,      6),
        }
        results.update(await _run_wave(wave3, loop, max_workers=4, wave_budget_s=15.0))

        # ── Post-processing ──────────────────────────────────────────────────
        results = merge_with_last_good(results)
        regime_mod = results.get('macro_regime', {}).get('modifier', {}).get('long_penalty', 0)
        veto_cap   = results.get('economic_veto', {}).get('confidence_cap', 65)
        kc         = results.get('kill_chain_state', {})
        kc['regime_modifier'] = regime_mod
        kc['confidence_cap']  = veto_cap
        kc['cap_reason'] = (
            f"{results.get('economic_veto', {}).get('next_event', '')} "
            f"{results.get('economic_veto', {}).get('hours_away', '')}h"
        )
        # Always ensure signals key is present (guards against fallback path)
        kc.setdefault('signals', [])
        results['kill_chain_state'] = kc

        try:
            results['alerts'] = _alert_engine.get_alerts(results)
        except Exception as e:
            logger.warning(f"Alert engine failed: {e}")
            results['alerts'] = []

        results['scan_time'] = round(time.time() - t0, 2)
        results['as_of']     = datetime.utcnow().isoformat()
        results['data_quality_flags'] = _build_data_quality_flags(results)
        await loop.run_in_executor(None, _attach_regime_trajectory, results)

        set_cache(results)
        return results
