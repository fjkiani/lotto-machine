#!/usr/bin/env python3
"""Zero-leakage High-VIX 1d Gemini overlay benchmark (Round 4).

Loads artifacts/round3_high_vix_clean_setups.json (235 High-VIX 1d setups:
169 A_mean_reversion_proxy + 66 B_matched_long_control), builds date/ticker
anonymized prompts, calls Gemini tiers concurrently (16 workers, 15s timeout),
calibrates a single confidence threshold on pre-2025 data, and compares
Gemini-filtered vs passive take-all on untouched OOS (2025+).

Never logs or writes API keys. Output: artifacts/gemini_clean_overlay_round4.json
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import logging
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.graph.llm_client import (  # noqa: E402
    GEMINI_API_ROOT,
    GEMINI_DECISION_MODEL,
    GEMINI_DECISIONS_URL,
    GEMINI_MID_MODEL,
    GEMINI_TOP_MODEL,
    _DEFAULT_TRADE_QUESTIONS,
    _gemini_api_key,
    gemini_decide,
    redact,
)
from backend.app.signals.high_vix_regime_engine import coerce_round3_feature_returns  # noqa: E402
from scripts.round3_inference import metrics as trade_metrics  # noqa: E402

logger = logging.getLogger(__name__)

SETUPS_PATH = REPO_ROOT / "artifacts" / "round3_high_vix_clean_setups.json"
OUT_PATH = REPO_ROOT / "artifacts" / "gemini_clean_overlay_round4.json"
CALIBRATION_CUTOFF = "2025-01-01"

DATE_LEAK_RE = re.compile(r"\b202[0-6]-\d{2}-\d{2}\b")
TICKER_LEAK_RE = re.compile(r"\b(SPY|QQQ|IWM)\b", re.IGNORECASE)
FORWARD_LEAK_KEYS = re.compile(
    r"(holdout_outcome|gross_ret|stress_\d|forward_return|entry_day|signal_ts|cluster_day|trade_id)",
    re.IGNORECASE,
)

THRESHOLD_GRID: Tuple[float, ...] = (0.0, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80)

TIER2_SYSTEM = (
    "You are a zero-leakage high-VIX regime trade gate. "
    "You receive only anonymized point-in-time features and a proposed mechanical direction. "
    "Return STRICT JSON only, no markdown: "
    '{"take_trade": true|false, "confidence": 0.0}. '
    "confidence is 0.0-1.0 for take_trade=true; use low confidence when uncertain. "
    "Never invent features not present in the input."
)


def _load_high_vix_1d_setups() -> List[Dict[str, Any]]:
    data = json.loads(SETUPS_PATH.read_text(encoding="utf-8"))
    setups = data.get("setups") or []
    pool = [
        s
        for s in setups
        if s.get("horizon") == "1d"
        and s.get("candidate") in ("A_mean_reversion_proxy", "B_matched_long_control")
        and s.get("regime") == "HIGH"
    ]
    if len(pool) != 235:
        raise RuntimeError(f"expected 235 High-VIX 1d setups, got {len(pool)}")
    return pool


def _pit_features_only(raw: Dict[str, Any]) -> Dict[str, Any]:
    feats = coerce_round3_feature_returns(dict(raw))
    close = float(feats.get("close") or 0.0)
    high = float(feats.get("high") or close)
    low = float(feats.get("low") or close)
    sma20 = float(feats.get("sma20") or 0.0)
    sma50 = float(feats.get("sma50") or 0.0)
    prior20high = float(feats.get("prior20high") or 0.0)
    atr_pct = ((high - low) / close * 100.0) if close > 0 else 0.0
    return {
        "vix": round(float(feats.get("vix") or 0.0), 6),
        "ret1": round(float(feats.get("ret1") or 0.0), 6),
        "ret5": round(float(feats.get("ret5") or 0.0), 6),
        "sma20_lt_sma50": bool(sma20 < sma50),
        "close_gt_prev_high20": bool(close > prior20high),
        "atr_pct": round(atr_pct, 6),
    }


def build_anonymized_fixture(setup: Dict[str, Any]) -> Dict[str, Any]:
    pit = _pit_features_only(setup.get("point_in_time_features") or {})
    direction = (setup.get("proposed_direction") or "LONG").strip().upper()
    return {
        "suite": "high_vix_clean_overlay_round4",
        "asset": "ASSET_INDEX_ETF",
        "regime_bucket": "HIGH_VIX",
        "horizon_sessions": 1,
        "proposed_direction": direction,
        "point_in_time_features": pit,
    }


def build_tier2_prompt(fixture: Dict[str, Any]) -> str:
    return json.dumps(fixture, separators=(",", ":"), sort_keys=True)


def prompt_leaks(prompt: str, holdout: Optional[Dict[str, Any]] = None) -> List[str]:
    reasons: List[str] = []
    if DATE_LEAK_RE.search(prompt):
        reasons.append("calendar_date")
    if TICKER_LEAK_RE.search(prompt):
        reasons.append("ticker_symbol")
    if FORWARD_LEAK_KEYS.search(prompt):
        reasons.append("forward_label_key")
    if holdout:
        for key in ("gross_ret_pct", "stress_1x_ret_pct", "stress_2x_ret_pct", "base_net_ret_pct"):
            val = holdout.get(key)
            if val is None:
                continue
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            for fmt in (f"{fval:.6f}", f"{fval:.4f}", f"{fval:.3f}"):
                if fmt in prompt:
                    reasons.append(f"holdout_value:{key}")
                    break
    return reasons


def assert_zero_leakage(setups: Sequence[Dict[str, Any]]) -> int:
    leaked = 0
    for s in setups:
        fx = build_anonymized_fixture(s)
        prompt = build_tier2_prompt(fx)
        tier1_input = json.dumps(fx, sort_keys=True)
        holdout = s.get("holdout_outcome_DO_NOT_PASS_TO_LLM") or {}
        for text in (prompt, tier1_input):
            if prompt_leaks(text, holdout):
                leaked += 1
    return leaked


def _entry_day(setup: Dict[str, Any]) -> str:
    holdout = setup.get("holdout_outcome_DO_NOT_PASS_TO_LLM") or {}
    return str(holdout.get("entry_day") or "")[:10]


def _gross_pct(setup: Dict[str, Any]) -> float:
    holdout = setup.get("holdout_outcome_DO_NOT_PASS_TO_LLM") or {}
    return float(holdout.get("gross_ret_pct") or 0.0)


def _trades_frame(
    setups: Sequence[Dict[str, Any]],
    mask: Sequence[bool],
) -> pd.DataFrame:
    rows = []
    for take, s in zip(mask, setups):
        if not take:
            continue
        rows.append({"entry_day": _entry_day(s), "gross": _gross_pct(s)})
    if not rows:
        return pd.DataFrame(columns=["entry_day", "gross"])
    return pd.DataFrame(rows)


def _latency_percentiles(latencies: Sequence[int]) -> Dict[str, Optional[int]]:
    vals = sorted(x for x in latencies if isinstance(x, (int, float)) and x > 0)
    if not vals:
        return {"p50_ms": None, "p95_ms": None}
    p50 = int(statistics.median(vals))
    idx = max(0, min(len(vals) - 1, int(math.ceil(0.95 * len(vals))) - 1))
    return {"p50_ms": p50, "p95_ms": int(vals[idx])}


def _pick_threshold_simple(
    setups: Sequence[Dict[str, Any]],
    confidences: Sequence[Optional[float]],
    eligible: Sequence[bool],
) -> Tuple[float, Dict[str, Any]]:
    cal_setups = [s for s in setups if _entry_day(s) < CALIBRATION_CUTOFF]
    cal_conf = [c for s, c in zip(setups, confidences) if _entry_day(s) < CALIBRATION_CUTOFF]
    cal_elig = [e for s, e in zip(setups, eligible) if _entry_day(s) < CALIBRATION_CUTOFF]
    best_t = 0.0
    best_m = trade_metrics(_trades_frame(cal_setups, [True] * len(cal_setups)))
    for t in THRESHOLD_GRID:
        mask = [bool(e and (c is not None) and c >= t) for e, c in zip(cal_elig, cal_conf)]
        m = trade_metrics(_trades_frame(cal_setups, mask))
        stress = m.get("stress_exp_pct")
        if stress is None:
            continue
        cur = best_m.get("stress_exp_pct")
        if cur is None or (stress is not None and stress > float(cur)):
            best_t = t
            best_m = m
    return best_t, best_m


def _oos_compare(
    setups: Sequence[Dict[str, Any]],
    passive_mask: Sequence[bool],
    filtered_mask: Sequence[bool],
    latencies: Sequence[int],
) -> Dict[str, Any]:
    oos_setups = [s for s in setups if _entry_day(s) >= CALIBRATION_CUTOFF]
    oos_passive = [s for s in setups if _entry_day(s) >= CALIBRATION_CUTOFF]
    oos_filtered = oos_setups
    pm = [True] * len(oos_passive)
    fm = [m for s, m in zip(setups, filtered_mask) if _entry_day(s) >= CALIBRATION_CUTOFF]
    passive = trade_metrics(_trades_frame(oos_passive, pm))
    gemini = trade_metrics(_trades_frame(oos_filtered, fm))
    passive_stress = passive.get("stress_exp_pct")
    gemini_stress = gemini.get("stress_exp_pct")
    incremental = (
        passive_stress is not None
        and gemini_stress is not None
        and float(gemini_stress) > float(passive_stress)
    )
    verdict = "OVERLAY_INCREMENTAL_EDGE" if incremental else "OVERLAY_NO_INCREMENTAL_EDGE"
    return {
        "passive_take_all_oos": passive,
        "gemini_filtered_oos": gemini,
        "latency_ms": _latency_percentiles(latencies),
        "incremental_edge_oos": incremental,
        "verdict": verdict,
        "stress_2x_note": "double_stress_exp_pct uses gross-0.164% in trade_metrics",
    }


def _http_post_json(url: str, body: Dict[str, Any], timeout: float = 15.0) -> Tuple[int, Dict[str, Any], int, Optional[str]]:
    key = _gemini_api_key()
    if not key:
        return 0, {}, 0, "GOOGLE_API_KEY is not configured"
    t0 = time.time()
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode())
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")[:800]
        return exc.code, {}, int((time.time() - t0) * 1000), redact(raw)
    except Exception as exc:
        return 0, {}, int((time.time() - t0) * 1000), redact(str(exc))
    return status, payload, int((time.time() - t0) * 1000), None


def _retry_once(fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    out = fn()
    if out.get("error"):
        time.sleep(0.35)
        out2 = fn()
        return out2 if not out2.get("error") else out2
    return out


def _call_tier1(fixture: Dict[str, Any]) -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        return gemini_decide(fixture, questions=_DEFAULT_TRADE_QUESTIONS, timeout=15.0, model=GEMINI_DECISION_MODEL)

    res = _retry_once(_go)
    answers = res.get("answers") or {}
    action_a = answers.get("action") or {}
    choice = str(action_a.get("choice") or "").upper()
    conf = action_a.get("confidence")
    try:
        confidence = float(conf) if conf is not None else None
    except (TypeError, ValueError):
        confidence = None
    return {
        "tier": "tier1_decision",
        "status": res.get("status"),
        "error": res.get("error"),
        "latency_ms": res.get("latency_ms") or 0,
        "action": choice if choice in ("LONG", "SHORT", "WATCH") else "WATCH",
        "confidence": confidence,
    }


def _parse_tier2_content(content: str) -> Tuple[Optional[bool], Optional[float]]:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE).strip()
    if text.endswith("```"):
        text = text[: text.rfind("```")].strip()
    data: Dict[str, Any] = {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group())
            except json.JSONDecodeError:
                data = {}
    take = data.get("take_trade")
    if isinstance(take, str):
        take = take.strip().lower() in ("true", "1", "yes")
    elif take is not None:
        take = bool(take)
    conf_raw = data.get("confidence")
    confidence: Optional[float] = None
    if conf_raw is not None:
        try:
            c = float(conf_raw)
            if c > 1.0:
                c /= 100.0
            confidence = max(0.0, min(1.0, c))
        except (TypeError, ValueError):
            confidence = None
    return take, confidence


def _call_tier2_flash(fixture: Dict[str, Any]) -> Dict[str, Any]:
    short = GEMINI_MID_MODEL.split("/")[-1]
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": build_tier2_prompt(fixture)}],
            }
        ],
        "systemInstruction": {"parts": [{"text": TIER2_SYSTEM}]},
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 256,
            "responseMimeType": "application/json",
        },
    }
    url = f"{GEMINI_API_ROOT}/models/{short}:generateContent"

    def _go() -> Dict[str, Any]:
        status, payload, lat_ms, err = _http_post_json(url, body, timeout=15.0)
        if err:
            return {"status": status, "error": err, "latency_ms": lat_ms}
        texts = []
        for cand in payload.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                if part.get("thought"):
                    continue
                if part.get("text"):
                    texts.append(part["text"])
        content = "\n".join(texts)
        take, confidence = _parse_tier2_content(content)
        return {
            "status": status,
            "error": None,
            "latency_ms": lat_ms,
            "take_trade": take,
            "confidence": confidence,
            "raw_excerpt": content[:200],
        }

    return _retry_once(_go)


def _call_tier3_hydrogen(fixture: Dict[str, Any]) -> Dict[str, Any]:
    short = GEMINI_TOP_MODEL.split("/")[-1]
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": build_tier2_prompt(fixture)}],
            }
        ],
        "systemInstruction": {"parts": [{"text": TIER2_SYSTEM}]},
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 512,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 128},
        },
    }
    url = f"{GEMINI_API_ROOT}/models/{short}:generateContent"

    def _go() -> Dict[str, Any]:
        status, payload, lat_ms, err = _http_post_json(url, body, timeout=15.0)
        if err:
            return {"status": status, "error": err, "latency_ms": lat_ms}
        texts = []
        for cand in payload.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                if part.get("thought"):
                    continue
                if part.get("text"):
                    texts.append(part["text"])
        content = "\n".join(texts)
        take, confidence = _parse_tier2_content(content)
        return {
            "status": status,
            "error": None,
            "latency_ms": lat_ms,
            "take_trade": take,
            "confidence": confidence,
            "raw_excerpt": content[:200],
        }

    return _retry_once(_go)


def _dry_mock_tier1(fixture: Dict[str, Any], idx: int) -> Dict[str, Any]:
    direction = fixture.get("proposed_direction", "LONG")
    action = "WATCH" if idx % 3 == 0 else direction
    return {
        "tier": "tier1_decision",
        "status": 200,
        "error": None,
        "latency_ms": 120 + (idx % 50),
        "action": action,
        "confidence": 0.55 + (idx % 5) * 0.05,
        "dry_run": True,
    }


def _dry_mock_tier2(fixture: Dict[str, Any], idx: int) -> Dict[str, Any]:
    return {
        "status": 200,
        "error": None,
        "latency_ms": 400 + (idx % 80),
        "take_trade": idx % 4 != 0,
        "confidence": 0.5 + (idx % 6) * 0.08,
        "dry_run": True,
    }


def _run_pool(
    items: Sequence[Tuple[int, Dict[str, Any]]],
    worker: Callable[[Dict[str, Any], int], Dict[str, Any]],
    max_workers: int = 16,
) -> List[Dict[str, Any]]:
    results: List[Optional[Dict[str, Any]]] = [None] * len(items)

    def _task(pos: int, setup: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        fx = build_anonymized_fixture(setup)
        return pos, worker(fx, pos)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_task, pos, setup) for pos, (_gidx, setup) in enumerate(items)]
        for fut in concurrent.futures.as_completed(futs):
            pos, res = fut.result(timeout=20)
            results[pos] = res
    return [r for r in results if r is not None]


def run_benchmark(dry_run: bool = False, max_workers: int = 16) -> Dict[str, Any]:
    setups = _load_high_vix_1d_setups()
    leaked = assert_zero_leakage(setups)
    if leaked != 0:
        raise RuntimeError(f"leaked_prompts={leaked} (must be 0)")

    indexed = list(enumerate(setups))
    if dry_run:
        tier1 = _run_pool(indexed, _dry_mock_tier1, max_workers=max_workers)
        tier2 = _run_pool(indexed, _dry_mock_tier2, max_workers=max_workers)
        b_indexed = [(i, s) for i, s in enumerate(setups) if s.get("candidate") == "B_matched_long_control"]
        tier3 = _run_pool(b_indexed, _dry_mock_tier2, max_workers=max_workers)
    else:
        tier1 = _run_pool(indexed, lambda fx, _i: _call_tier1(fx), max_workers=max_workers)
        tier2 = _run_pool(indexed, lambda fx, _i: _call_tier2_flash(fx), max_workers=max_workers)
        b_indexed = [(i, s) for i, s in enumerate(setups) if s.get("candidate") == "B_matched_long_control"]
        tier3 = _run_pool(b_indexed, lambda fx, _i: _call_tier3_hydrogen(fx), max_workers=max_workers)

    # Tier 1 masks: agree with proposed direction
    t1_eligible = []
    t1_conf = []
    for s, r in zip(setups, tier1):
        prop = (s.get("proposed_direction") or "").upper()
        act = (r.get("action") or "WATCH").upper()
        t1_eligible.append(act == prop)
        t1_conf.append(r.get("confidence"))
    t1_thresh, t1_cal = _pick_threshold_simple(setups, t1_conf, t1_eligible)
    t1_mask = [bool(e and (c is not None) and c >= t1_thresh) for e, c in zip(t1_eligible, t1_conf)]
    t1_oos = _oos_compare(setups, [True] * len(setups), t1_mask, [int(r.get("latency_ms") or 0) for r in tier1])

    # Tier 2 masks
    t2_eligible = []
    t2_conf = []
    for r in tier2:
        t2_eligible.append(bool(r.get("take_trade")))
        t2_conf.append(r.get("confidence"))
    t2_thresh, t2_cal = _pick_threshold_simple(setups, t2_conf, t2_eligible)
    t2_mask = [bool(e and (c is not None) and c >= t2_thresh) for e, c in zip(t2_eligible, t2_conf)]
    t2_oos = _oos_compare(setups, [True] * len(setups), t2_mask, [int(r.get("latency_ms") or 0) for r in tier2])

    # Tier 3 on B subset only
    b_setups = [s for s in setups if s.get("candidate") == "B_matched_long_control"]
    b_t3_eligible = []
    b_t3_conf = []
    for r in tier3:
        b_t3_eligible.append(bool(r.get("take_trade")))
        b_t3_conf.append(r.get("confidence"))
    t3_thresh, t3_cal = _pick_threshold_simple(b_setups, b_t3_conf, b_t3_eligible)
    b_mask = [bool(e and (c is not None) and c >= t3_thresh) for e, c in zip(b_t3_eligible, b_t3_conf)]
    t3_oos = _oos_compare(b_setups, [True] * len(b_setups), b_mask, [int(r.get("latency_ms") or 0) for r in tier3])

    overall_verdict = "OVERLAY_NO_INCREMENTAL_EDGE"
    if any(
        t.get("verdict") == "OVERLAY_INCREMENTAL_EDGE"
        for t in (t1_oos, t2_oos, t3_oos)
    ):
        overall_verdict = "OVERLAY_INCREMENTAL_EDGE"

    receipt = {
        "schema": "gemini_clean_overlay_round4_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "source_setups": str(SETUPS_PATH.relative_to(REPO_ROOT)),
        "leaked_prompts": 0,
        "calibration_split": f"entry_day < {CALIBRATION_CUTOFF}",
        "oos_split": f"entry_day >= {CALIBRATION_CUTOFF}",
        "counts": {
            "high_vix_1d_total": len(setups),
            "A_mean_reversion_proxy_1d": sum(1 for s in setups if s.get("candidate") == "A_mean_reversion_proxy"),
            "B_matched_long_control_1d": sum(1 for s in setups if s.get("candidate") == "B_matched_long_control"),
        },
        "models": {
            "tier1": GEMINI_DECISION_MODEL,
            "tier2": GEMINI_MID_MODEL,
            "tier3": GEMINI_TOP_MODEL,
        },
        "http": {
            "max_workers": max_workers,
            "timeout_sec": 15,
            "max_retries": 1,
            "decisions_endpoint": "generativelanguage.googleapis.com/v1beta/decisions",
        },
        "tier1_decision": {
            "n_prompts": len(setups),
            "calibration_threshold_confidence": t1_thresh,
            "calibration_metrics": t1_cal,
            "oos": t1_oos,
            "http_errors": sum(1 for r in tier1 if r.get("error")),
        },
        "tier2_flash": {
            "n_prompts": len(setups),
            "calibration_threshold_confidence": t2_thresh,
            "calibration_metrics": t2_cal,
            "oos": t2_oos,
            "http_errors": sum(1 for r in tier2 if r.get("error")),
        },
        "tier3_hydrogen_B_only": {
            "n_prompts": len(b_setups),
            "calibration_threshold_confidence": t3_thresh,
            "calibration_metrics": t3_cal,
            "oos": t3_oos,
            "http_errors": sum(1 for r in tier3 if r.get("error")),
        },
        "overall_verdict": overall_verdict,
    }
  # strip any accidental secrets from serialized tier responses in receipt? We don't embed full API payloads
    return receipt


def _redact_receipt(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _redact_receipt(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_receipt(x) for x in obj]
    if isinstance(obj, str):
        return redact(obj)
    return obj


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Gemini clean overlay benchmark (Round 4)")
    ap.add_argument("--dry-run", action="store_true", help="Deterministic mock API (no network)")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--out", default=str(OUT_PATH))
    args = ap.parse_args()

    t0 = time.time()
    receipt = run_benchmark(dry_run=args.dry_run, max_workers=args.workers)
    receipt = _redact_receipt(receipt)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    logger.info("Wrote %s (%.1fs) verdict=%s", out, time.time() - t0, receipt.get("overall_verdict"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())