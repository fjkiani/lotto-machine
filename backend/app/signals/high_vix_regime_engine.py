"""
High-VIX regime edge engine — deterministic, point-in-time evaluator.

Round 3 cards: artifacts/round3_summary.json (VALIDATED_LEAD_OOS_PENDING).
Round 4 frozen rules: artifacts/round4_summary.json — HISTORICAL_CONDITIONAL_UNPROVEN;
never labeled PROVEN until independent prospective OOS confirms.
Round 5 holdout: artifacts/round5_summary.json — 16-ETF crisis + unseen-asset strata (UNPROVEN).
Round 7 out-of-universe: artifacts/round7_summary.json — UNTOUCHED_12 (Holm UNPROVEN; H2 collateral kill).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROUND3_SUMMARY = _REPO_ROOT / "artifacts" / "round3_summary.json"
_ROUND4_SUMMARY = _REPO_ROOT / "artifacts" / "round4_summary.json"
_ROUND5_SUMMARY = _REPO_ROOT / "artifacts" / "round5_summary.json"
_ROUND6_SUMMARY = _REPO_ROOT / "artifacts" / "round6_summary.json"
_ROUND7_SUMMARY = _REPO_ROOT / "artifacts" / "round7_summary.json"
_GEMINI_OVERLAY_ROUND4 = _REPO_ROOT / "artifacts" / "gemini_clean_overlay_round4.json"

GEMINI_GATING_POLICY = "ADVISORY_ONLY_NEVER_VETO_MECHANICAL_H1_H3"

DEFAULT_SYMBOLS = ("SPY", "QQQ", "IWM", "DIA", "SMH", "XLF", "XLE", "TLT")
ROUND5_UNSEEN_SYMBOLS = ("XLK", "XLV", "XLI", "XLY", "XLP", "XLU", "EEM", "GLD")
ROUND5_ALL_16_SYMBOLS = DEFAULT_SYMBOLS + ROUND5_UNSEEN_SYMBOLS
ROUND7_UNTOUCHED_12_SYMBOLS = (
    "IGV",
    "XBI",
    "IBB",
    "KBE",
    "XHB",
    "XME",
    "VNQ",
    "GDX",
    "EFA",
    "EWJ",
    "EWZ",
    "SLV",
)
ROUND7_ALL_28_SYMBOLS = ROUND5_ALL_16_SYMBOLS + ROUND7_UNTOUCHED_12_SYMBOLS
ROUND7_SPY_HEDGE_SIZING_TELEMETRY = (
    "ROUND7_DIAGNOSTIC_SPY_BETA_HEDGE_SIZING_UNPROVEN"
)
ROUND7_OVERALL_VERDICT = "NO_PROVEN_EDGE"
ROUND7_H2_CASH_VERDICT = "KILLED_COLLATERAL_SHORTFALL"
ROUND7_H2_EXECUTION_MODE = "MARGIN_ACCOUNT_ONLY_NOT_UNLEVERED_CASH"
ROUND7_H2_CASH_WARNING = (
    "Round 7 killed unlevered 100%-cash SPY short hedging (2022-12-29 GDX $291.20 "
    "collateral shortfall across 3 slots); execute R7_H1 long-only C059 in cash books "
    "or require dedicated Reg-T/portfolio margin reserve."
)
C059_DEFENSIVE_DURATION_SYMBOLS = frozenset({"TLT", "IEF", "SHY", "BIL"})
C059_MACRO_CASCADE_VETO_TYPE = "C059_MACRO_CASCADE_VETO"
C059_MACRO_CASCADE_VETO_REASON = (
    "C059_MACRO_CASCADE_VETO: HYG/IEF 20d < -2.0% or IEF 20d < -3.0%"
)
VIX_SYMBOL = "^VIX"
VIX3M_SYMBOL = "^VIX3M"

ROUND4_H1_HYPOTHESIS = "H1_Capitulation_Long_1d"
ROUND4_H2_HYPOTHESIS = "H2_HighVIX_Fade_1d"
ROUND4_H3_HYPOTHESIS = "H3_HighVIX_MeanRev_1d"
ROUND4_EVIDENCE_TIER_H3 = "HISTORICAL_CONDITIONAL_UNPROVEN_HOLM_0071"
ROUND4_EVIDENCE_TIER_H1 = "HISTORICAL_CONDITIONAL_UNPROVEN_HOLM_0174"
H3_MEANREV_RET1_LONG_THRESHOLD = -0.015
H2_SHORT_RIP_RET1_THRESHOLD = 0.015
C059_SIGNAL_GAP_FLOOR = -0.010

_YFINANCE_TTL_SECONDS = 180.0
_yfinance_cache_lock = threading.Lock()
_yfinance_history_cache: Dict[Tuple[str, str], Tuple[float, pd.DataFrame]] = {}

CAPITULATION_CANDIDATE = "B_matched_long_control"
MEAN_REVERSION_CANDIDATE = "A_mean_reversion_proxy"
CRASH_FLIP_CANDIDATE = "B_crash_flip_proxy"

SIZE_FLOOR = 0.10
DEFAULT_BASE_SIZE = 0.5

_round3_cache: Optional[Dict[str, Any]] = None
_round4_cache: Optional[Dict[str, Any]] = None
_round5_cache: Optional[Dict[str, Any]] = None
_round6_cache: Optional[Dict[str, Any]] = None
_round7_cache: Optional[Dict[str, Any]] = None
_gemini_overlay_cache: Optional[Dict[str, Any]] = None

ROUND5_HOLDOUT_CONTEXTS = (
    "OLD_CRISIS",
    "NEW_CRISIS",
    "NEW_RECENT",
    "ALL_CRISIS",
    "ALL_FULL",
)
ROUND5_OVERALL_VERDICT = "UNPROVEN_ACROSS_ALL_6_STRATA"
ROUND6_OVERALL_VERDICT = "UNPROVEN_RISK_CONTROL_IMPROVEMENT"
ROUND6_PORTFOLIO_HYPOTHESES = (
    "R6_H1_CreditRateGated_VolScaled_24h",
    "R6_H2_PostPanic_Intraday_OpenToClose",
    "R6_H3_PostPanic",
    "R5_UNGUARDED",
    "SPY_buy_hold",
)


def coerce_round3_feature_returns(features: Dict[str, Any]) -> Dict[str, Any]:
    """Round-3 JSON stores ret1/ret5 as percent; engine thresholds use decimals."""
    out = dict(features)
    for key in ("ret1", "ret5"):
        val = out.get(key)
        if val is None:
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        if abs(fval) > 0.25:
            out[key] = fval / 100.0
    return out


def _load_round3_summary() -> Dict[str, Any]:
    global _round3_cache
    if _round3_cache is not None:
        return _round3_cache
    if not _ROUND3_SUMMARY.is_file():
        logger.warning("round3_summary.json missing at %s", _ROUND3_SUMMARY)
        _round3_cache = {"results": []}
        return _round3_cache
    with _ROUND3_SUMMARY.open(encoding="utf-8") as fh:
        _round3_cache = json.load(fh)
    return _round3_cache


def _load_round6_summary() -> Dict[str, Any]:
    global _round6_cache
    if _round6_cache is not None:
        return _round6_cache
    if not _ROUND6_SUMMARY.is_file():
        logger.warning("round6_summary.json missing at %s", _ROUND6_SUMMARY)
        _round6_cache = {}
        return _round6_cache
    with _ROUND6_SUMMARY.open(encoding="utf-8") as fh:
        _round6_cache = json.load(fh)
    return _round6_cache


def _load_round7_summary() -> Dict[str, Any]:
    global _round7_cache
    if _round7_cache is not None:
        return _round7_cache
    if not _ROUND7_SUMMARY.is_file():
        logger.warning("round7_summary.json missing at %s", _ROUND7_SUMMARY)
        _round7_cache = {}
        return _round7_cache
    with _ROUND7_SUMMARY.open(encoding="utf-8") as fh:
        _round7_cache = json.load(fh)
    return _round7_cache


def _round7_spy_hedge_financing_guard() -> Dict[str, str]:
    return {
        "execution_mode": ROUND7_H2_EXECUTION_MODE,
        "round7_h2_cash_verdict": ROUND7_H2_CASH_VERDICT,
        "round7_h2_warning": ROUND7_H2_CASH_WARNING,
    }


def _load_round5_summary() -> Dict[str, Any]:
    global _round5_cache
    if _round5_cache is not None:
        return _round5_cache
    if not _ROUND5_SUMMARY.is_file():
        logger.warning("round5_summary.json missing at %s", _ROUND5_SUMMARY)
        _round5_cache = {}
        return _round5_cache
    with _ROUND5_SUMMARY.open(encoding="utf-8") as fh:
        _round5_cache = json.load(fh)
    return _round5_cache


def _load_round4_summary() -> Dict[str, Any]:
    global _round4_cache
    if _round4_cache is not None:
        return _round4_cache
    if not _ROUND4_SUMMARY.is_file():
        logger.warning("round4_summary.json missing at %s", _ROUND4_SUMMARY)
        _round4_cache = {}
        return _round4_cache
    with _ROUND4_SUMMARY.open(encoding="utf-8") as fh:
        _round4_cache = json.load(fh)
    return _round4_cache


def round4_empirical_card(hypothesis: str) -> Optional[Dict[str, Any]]:
    """Pull one Round-4 primary_scores row with honest evidence tier (never PROVEN)."""
    data = _load_round4_summary()
    for row in data.get("primary_scores") or []:
        if row.get("hypothesis") == hypothesis:
            card = dict(row)
            card["stress_exp_pct"] = row.get("exp_pct")
            card["double_stress_exp_pct"] = row.get("double_stress_exp_pct")
            card["day_jackknife_min_exp_pct"] = row.get("stress_day_jk_min_pct")
            card["evidence_tier"] = (
                ROUND4_EVIDENCE_TIER_H3
                if hypothesis == ROUND4_H3_HYPOTHESIS
                else ROUND4_EVIDENCE_TIER_H1
                if hypothesis == ROUND4_H1_HYPOTHESIS
                else "HISTORICAL_CONDITIONAL_UNPROVEN"
            )
            card["round4_source"] = str(_ROUND4_SUMMARY.relative_to(_REPO_ROOT))
            card["verdict"] = row.get("verdict", "UNPROVEN")
            return card
    return None


def _load_gemini_overlay_round4() -> Dict[str, Any]:
    global _gemini_overlay_cache
    if _gemini_overlay_cache is not None:
        return _gemini_overlay_cache
    if not _GEMINI_OVERLAY_ROUND4.is_file():
        logger.warning("gemini_clean_overlay_round4.json missing at %s", _GEMINI_OVERLAY_ROUND4)
        _gemini_overlay_cache = {}
        return _gemini_overlay_cache
    with _GEMINI_OVERLAY_ROUND4.open(encoding="utf-8") as fh:
        _gemini_overlay_cache = json.load(fh)
    return _gemini_overlay_cache


def _tier_overlay_audit_row(tier_key: str, tier_block: Dict[str, Any]) -> Dict[str, Any]:
    oos = tier_block.get("oos") or {}
    passive = oos.get("passive_take_all_oos") or {}
    filtered = oos.get("gemini_filtered_oos") or {}
    latency = oos.get("latency_ms") or {}
    return {
        "tier": tier_key,
        "n_live_calls": tier_block.get("n_prompts"),
        "http_errors": tier_block.get("http_errors"),
        "oos_verdict": oos.get("verdict"),
        "passive_stress_exp_pct": passive.get("stress_exp_pct"),
        "gemini_filtered_stress_exp_pct": filtered.get("stress_exp_pct"),
        "passive_n_trades": passive.get("n_trades"),
        "gemini_filtered_n_trades": filtered.get("n_trades"),
        "p50_ms": latency.get("p50_ms"),
        "p95_ms": latency.get("p95_ms"),
    }


def build_gemini_overlay_audit() -> Dict[str, Any]:
    """Verified Round-4 Gemini overlay receipt — advisory only, never gates H1/H3 mechanical paths."""
    overlay = _load_gemini_overlay_round4()
    if not overlay:
        return {
            "error": "gemini_clean_overlay_round4.json unavailable",
            "gating_policy": GEMINI_GATING_POLICY,
        }

    tier_specs = (
        ("tier1_decision", overlay.get("tier1_decision") or {}),
        ("tier2_flash", overlay.get("tier2_flash") or {}),
        ("tier3_hydrogen_B_only", overlay.get("tier3_hydrogen_B_only") or {}),
    )
    tiers = [_tier_overlay_audit_row(name, block) for name, block in tier_specs if block]
    n_total = sum(int((block or {}).get("n_prompts") or 0) for _, block in tier_specs)
    http_errors = sum(int((block or {}).get("http_errors") or 0) for _, block in tier_specs)
    tier1_latency = ((overlay.get("tier1_decision") or {}).get("oos") or {}).get("latency_ms") or {}

    return {
        "overall_verdict": overlay.get("overall_verdict"),
        "leaked_prompts": overlay.get("leaked_prompts", 0),
        "n_total_live_calls": n_total,
        "http_errors": http_errors,
        "p50_ms": tier1_latency.get("p50_ms"),
        "gating_policy": GEMINI_GATING_POLICY,
        "tiers": tiers,
        "round4_source": str(_GEMINI_OVERLAY_ROUND4.relative_to(_REPO_ROOT)),
        "generated_at_utc": overlay.get("generated_at_utc"),
    }


def resolve_regime_edge_symbols(
    symbols: Optional[List[str]] = None,
    universe: Optional[str] = None,
) -> Tuple[List[str], str]:
    """Resolve symbol list for regime-edge; default is 8 core ETFs."""
    uni = (universe or "").strip().lower()
    if uni in ("all28", "all_28", "28"):
        return list(ROUND7_ALL_28_SYMBOLS), "all28"
    if uni in ("untouched12", "untouched_12", "r7_12", "r7"):
        return list(ROUND7_UNTOUCHED_12_SYMBOLS), "untouched12"
    if uni in ("all16", "all_16", "16"):
        return list(ROUND5_ALL_16_SYMBOLS), "all16"
    if uni in ("core8", "core", "8"):
        return list(DEFAULT_SYMBOLS), "core8"
    if symbols:
        return [s.strip().upper() for s in symbols if s.strip()], "custom"
    return list(DEFAULT_SYMBOLS), "core8"


def resolve_regime_universe(
    symbols: Optional[List[str]] = None,
    universe: Optional[str] = None,
) -> Tuple[List[str], str]:
    """Alias for API/tests — same semantics as resolve_regime_edge_symbols."""
    return resolve_regime_edge_symbols(symbols=symbols, universe=universe)


def _round5_portfolio_row(
    scores: List[Dict[str, Any]],
    context: str,
    mode: str,
    *,
    cash_mode: Optional[str] = None,
    cost_multiple: int = 1,
) -> Optional[Dict[str, Any]]:
    for row in scores:
        if row.get("context") != context or row.get("mode") != mode:
            continue
        if cost_multiple is not None and row.get("cost_multiple") != cost_multiple:
            continue
        if cash_mode is not None and row.get("cash_mode") != cash_mode:
            continue
        return row
    return None


def _round5_book_metrics(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {
        "cagr_pct": row.get("cagr_pct"),
        "sharpe": row.get("sharpe"),
        "sortino": row.get("sortino"),
        "max_dd_pct": row.get("max_dd_pct"),
        "worst_day_pct": row.get("worst_day_pct"),
        "worst_month_pct": row.get("worst_month_pct"),
        "worst_month": row.get("worst_month"),
        "year_2008_pct": (row.get("yearly_returns_pct") or {}).get("2008"),
        "year_2022_pct": (row.get("yearly_returns_pct") or {}).get("2022"),
    }


def _round5_primary_scores_slim(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    keys = (
        "context",
        "hypothesis",
        "n_trades",
        "n_distinct_days",
        "exp_pct",
        "double_stress_exp_pct",
        "stress_day_jk_min_pct",
        "p_hac",
        "p_wild",
        "p_holm",
        "verdict",
    )
    slim: List[Dict[str, Any]] = []
    for row in data.get("primary_scores") or []:
        slim.append({k: row.get(k) for k in keys})
    return slim


def _round5_crisis_tail_warning(data: Dict[str, Any], books: Dict[str, Any]) -> str:
    all_crisis = (books.get("ALL_CRISIS") or {}).get("unified_bil_1x") or {}
    all_full = (books.get("ALL_FULL") or {}).get("unified_bil_1x") or {}
    yr2008 = all_crisis.get("year_2008_pct")
    spy_full = _round5_portfolio_row(
        data.get("portfolio_scores") or [],
        "ALL_FULL",
        "SPY_buy_hold",
        cost_multiple=1,
    )
    spy2008 = (spy_full or {}).get("yearly_returns_pct", {}).get("2008")
    new_recent = (books.get("NEW_RECENT") or {}).get("unified_bil_1x") or {}
    primary = data.get("primary_scores") or []
    holm_vals = [float(p["p_holm"]) for p in primary if p.get("p_holm") is not None]
    holm_lo = min(holm_vals) if holm_vals else None
    holm_hi = max(holm_vals) if holm_vals else None

    parts = [
        "Round-5 frozen H1/H3 rules remain UNPROVEN across all six holdout strata "
        f"({ROUND5_OVERALL_VERDICT})."
    ]
    if yr2008 is not None and spy2008 is not None:
        parts.append(
            f"While ALL_CRISIS unified BIL 1× returned {yr2008:+.2f}% in 2008 calendar year "
            f"(vs SPY buy-hold {spy2008:+.2f}%),"
        )
    if new_recent.get("cagr_pct") is not None:
        parts.append(
            f"unseen-8 NEW_RECENT (2023–2026) unified BIL 1× shows "
            f"{new_recent['cagr_pct']:+.2f}% CAGR (Sharpe {new_recent.get('sharpe', 0):.3f}, "
            f"MaxDD {new_recent.get('max_dd_pct', 0):.2f}%) — descriptive only, not PROVEN edge."
        )
    if all_crisis.get("worst_month_pct") is not None:
        parts.append(
            f"Crisis tails remain severe: ALL_CRISIS unified BIL 1× worst month "
            f"{all_crisis.get('worst_month')} at {all_crisis['worst_month_pct']:.2f}%, "
            f"MaxDD {all_crisis.get('max_dd_pct', 0):.2f}%."
        )
    if all_full.get("year_2022_pct") is not None:
        parts.append(
            f"ALL_FULL unified BIL 1× lost {all_full['year_2022_pct']:.2f}% in 2022 "
            f"(worst month {all_full.get('worst_month')} "
            f"{all_full.get('worst_month_pct', 0):.2f}%), full-history MaxDD "
            f"{all_full.get('max_dd_pct', 0):.2f}%."
        )
    if holm_lo is not None and holm_hi is not None:
        parts.append(
            f"Per-stratum m=2 Holm p ranges {holm_lo:.4f}–{holm_hi:.4f} — all UNPROVEN."
        )
    return " ".join(parts)


def build_round5_holdout_audit() -> Dict[str, Any]:
    """Round-5 16-ETF crisis & unseen-asset holdout receipt for regime-portfolio."""
    data = _load_round5_summary()
    if not data:
        return {
            "error": "round5_summary.json unavailable",
            "round5_source": str(_ROUND5_SUMMARY.relative_to(_REPO_ROOT)),
        }

    artifacts = data.get("artifacts") or {}
    indep = artifacts.get("independent_audit.json") or {}
    lock_sha = indep.get("lock_sha256")
    git = data.get("git") or {}
    source_commit = git.get("commit") or data.get("source_base_commit")

    portfolio_scores = data.get("portfolio_scores") or []
    key_unified_books: Dict[str, Any] = {}
    for ctx in ROUND5_HOLDOUT_CONTEXTS:
        block: Dict[str, Any] = {
            "unified_bil_1x": _round5_book_metrics(
                _round5_portfolio_row(
                    portfolio_scores, ctx, "UNIFIED", cash_mode="BIL", cost_multiple=1
                )
            ),
            "unified_bil_2x": _round5_book_metrics(
                _round5_portfolio_row(
                    portfolio_scores, ctx, "UNIFIED", cash_mode="BIL", cost_multiple=2
                )
            ),
        }
        spy_bh = _round5_portfolio_row(portfolio_scores, ctx, "SPY_buy_hold", cost_multiple=1)
        spy_6040 = _round5_portfolio_row(
            portfolio_scores, ctx, "SPY_TLT_60_40", cost_multiple=1
        )
        if spy_bh:
            block["SPY_buy_hold"] = _round5_book_metrics(spy_bh)
        if spy_6040:
            block["SPY_TLT_60_40"] = _round5_book_metrics(spy_6040)
        key_unified_books[ctx] = block

    primary = data.get("primary_scores") or []
    overall = ROUND5_OVERALL_VERDICT
    if not (
        len(primary) == 6 and all(p.get("verdict") == "UNPROVEN" for p in primary)
    ):
        overall = data.get("headline") or ROUND5_OVERALL_VERDICT

    audit = {
        "schema": data.get("schema", "round5_complete/v1"),
        "lock_sha256": lock_sha,
        "source_commit": source_commit,
        "overall_verdict": overall,
        "primary_scores": _round5_primary_scores_slim(data),
        "key_unified_books": key_unified_books,
        "crisis_tail_warning": _round5_crisis_tail_warning(data, key_unified_books),
        "round5_source": str(_ROUND5_SUMMARY.relative_to(_REPO_ROOT)),
        "unseen_symbols": list(ROUND5_UNSEEN_SYMBOLS),
        "all_16_symbols": list(ROUND5_ALL_16_SYMBOLS),
        "evidence_tests": (artifacts.get("clean_replay.json") or {}).get("test_results"),
    }
    return audit


def _round6_portfolio_book_row(
    portfolio_scores: List[Dict[str, Any]],
    hypothesis: str,
) -> Optional[Dict[str, Any]]:
    for row in portfolio_scores:
        if (
            row.get("universe") == "ALL_16"
            and row.get("hypothesis") == hypothesis
            and row.get("cash_mode") == "BIL"
            and row.get("cost_multiple") == 1
        ):
            return row
    if hypothesis == "SPY_buy_hold":
        for row in portfolio_scores:
            if (
                row.get("hypothesis") == "SPY_buy_hold"
                and row.get("universe") == "BENCHMARK"
                and row.get("cost_multiple") == 1
            ):
                return row
    return None


def _round6_book_metrics_slim(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    episodes = row.get("episodes") or {}
    return {
        "cagr_pct": row.get("cagr_pct"),
        "sharpe": row.get("sharpe"),
        "sortino": row.get("sortino"),
        "max_dd_pct": row.get("max_dd_pct"),
        "COVID_2020_03": episodes.get("COVID_2020_03"),
        "YEAR_2022": episodes.get("YEAR_2022"),
    }


def build_round6_walkforward_audit() -> Dict[str, Any]:
    """Round-6 walk-forward risk-control receipt — major drawdown reduction, not PROVEN edge."""
    data = _load_round6_summary()
    if not data:
        return {
            "error": "round6_summary.json unavailable",
            "round6_source": str(_ROUND6_SUMMARY.relative_to(_REPO_ROOT)),
        }

    git = data.get("git") or {}
    git_commit = git.get("commit") or ""
    source_commit = data.get("source_base_commit") or git_commit

    portfolio_scores = data.get("portfolio_scores") or []
    key_portfolio_comparisons: Dict[str, Any] = {}
    for hyp in ROUND6_PORTFOLIO_HYPOTHESES:
        slim = _round6_book_metrics_slim(_round6_portfolio_book_row(portfolio_scores, hyp))
        if slim:
            key_portfolio_comparisons[hyp] = slim

    confirmatory_raw = data.get("confirmatory_scores") or []
    confirmatory_scores = [
        {
            "hypothesis": row.get("hypothesis"),
            "universe": row.get("universe"),
            "p_hac": row.get("p_hac"),
            "p_wild": row.get("p_wild"),
            "p_holm": row.get("p_holm"),
            "verdict": row.get("verdict", "UNPROVEN"),
        }
        for row in confirmatory_raw
    ]

    indep = data.get("independent_audit") or {}
    intraday_vs_overnight = data.get("intraday_vs_overnight_evaluation") or {}
    decomposition_evaluation = data.get("decomposition_evaluation") or []
    test_results = data.get("test_results")

    overall = data.get("overall_verdict") or ROUND6_OVERALL_VERDICT

    return {
        "schema": data.get("schema", "round6_complete/v1"),
        "freeze_sha256": data.get("freeze_sha256"),
        "source_base_commit": source_commit,
        "git_commit": git_commit[:7] if git_commit else None,
        "overall_verdict": overall,
        "headline": data.get("headline"),
        "confirmatory_scores": confirmatory_scores,
        "key_portfolio_comparisons": key_portfolio_comparisons,
        "decomposition_evaluation": decomposition_evaluation,
        "intraday_vs_overnight_evaluation": intraday_vs_overnight,
        "independent_audit": indep,
        "test_results": test_results,
        "evidence_disclaimer": (
            "Round-6 confirmatory hypotheses (m=3 Holm) remain UNPROVEN for statistical edge. "
            "Reported drawdown and crisis-window improvements are historical risk-control "
            "telemetry — not PROVEN live edge."
        ),
        "round6_source": str(_ROUND6_SUMMARY.relative_to(_REPO_ROOT)),
    }


def build_round7_out_of_universe_audit() -> Dict[str, Any]:
    """Round-7 UNTOUCHED_12 out-of-universe audit — honest Holm gate, H2 collateral kill."""
    data = _load_round7_summary()
    if not data:
        return {
            "error": "round7_summary.json unavailable",
            "overall_verdict": ROUND7_OVERALL_VERDICT,
            "round7_source": str(_ROUND7_SUMMARY.relative_to(_REPO_ROOT)),
        }

    h1 = data.get("primary_h1") or {}
    h2 = data.get("primary_h2") or {}
    books = data.get("books") or {}
    bil_x1 = (books.get("UNTOUCHED_RECENT_C059") or {}).get("BIL_X1") or {}

    return {
        "schema": data.get("schema", "round7_summary/v1"),
        "biomni_session_id": data.get("biomni_session_id"),
        "freeze_sha256": data.get("freeze_sha256"),
        "original_book_sha256": data.get("original_book_sha256"),
        "feature_rows": data.get("feature_rows"),
        "spy_sessions": data.get("spy_sessions"),
        "confirmatory_universe": list(data.get("confirmatory_universe") or ROUND7_UNTOUCHED_12_SYMBOLS),
        "long_only_books_completed": data.get("long_only_books_completed"),
        "hedged_books_collateral_stopped": data.get("hedged_books_collateral_stopped"),
        "overall_verdict": ROUND7_OVERALL_VERDICT,
        "unified_verdict": ROUND7_OVERALL_VERDICT,
        "out_of_universe_verdict": h1.get("out_of_universe_verdict", "UNPROVEN"),
        "r7_h1_long_only_c059": {
            "hypothesis": h1.get("hypothesis"),
            "n_trades": h1.get("n_trades"),
            "n_entry_days": h1.get("n_entry_days"),
            "capital_mean_pct": h1.get("capital_mean_pct"),
            "capital_jk_min_pct": h1.get("capital_jk_min_pct"),
            "double_stress_capital_mean_pct": h1.get("double_stress_capital_mean_pct"),
            "p_primary": h1.get("p_primary"),
            "p_wild": h1.get("p_wild"),
            "p_holm_m2_conservative": h1.get("p_holm_m2_conservative"),
            "passes_unadjusted_005": h1.get("passes_unadjusted_005"),
            "out_of_universe_verdict": h1.get("out_of_universe_verdict"),
            "bil_x1": {
                "ending_equity": bil_x1.get("ending_equity"),
                "total_return_pct": bil_x1.get("total_return_pct"),
                "sharpe": bil_x1.get("sharpe"),
                "max_dd_pct": bil_x1.get("max_dd_pct"),
                "return_2022_pct": bil_x1.get("return_2022_pct"),
                "episodes": bil_x1.get("episodes"),
            },
        },
        "r7_h2_beta_hedged_cash_book": {
            "hypothesis": h2.get("hypothesis"),
            "status": h2.get("status"),
            "stop_day": h2.get("stop_day"),
            "stop_symbol": h2.get("stop_symbol"),
            "shortfall_usd": h2.get("shortfall_usd"),
            "free_cash_usd": h2.get("free_cash_usd"),
            "required_topup_usd": h2.get("required_topup_usd"),
            "out_of_universe_verdict": h2.get("out_of_universe_verdict"),
            "blocker_receipt": h2.get("blocker_receipt"),
        },
        "evidence_disclaimer": (
            "R7_H1 UNTOUCHED_12 long-only C059: unadjusted p_primary < 0.05 but m=2 Holm "
            "p_holm_m2_conservative >= 0.05 — out_of_universe_verdict UNPROVEN (never PROVEN). "
            "R7_H2 unlevered cash SPY beta hedge KILLED_COLLATERAL_SHORTFALL on 2022-12-29 GDX."
        ),
        "round7_source": str(_ROUND7_SUMMARY.relative_to(_REPO_ROOT)),
    }


def load_regime_portfolio_payload() -> Dict[str, Any]:
    """Structured Round-4 portfolio benchmark payload for GET /oracle/regime-portfolio."""
    data = _load_round4_summary()
    gemini_overlay_audit = build_gemini_overlay_audit()
    round5_holdout_audit = build_round5_holdout_audit()
    round6_walkforward_audit = build_round6_walkforward_audit()
    round7_out_of_universe_audit = build_round7_out_of_universe_audit()
    if not data:
        return {
            "error": "round4_summary.json unavailable",
            "primary_scores": [],
            "portfolio_scores": [],
            "unified_verdict": round7_out_of_universe_audit.get(
                "unified_verdict", ROUND7_OVERALL_VERDICT
            ),
            "gemini_overlay_audit": gemini_overlay_audit,
            "round5_holdout_audit": round5_holdout_audit,
            "round6_walkforward_audit": round6_walkforward_audit,
            "round7_out_of_universe_audit": round7_out_of_universe_audit,
        }

    attestation = (data.get("artifacts") or {}).get("freeze_attestation.json") or {}
    audit = (data.get("artifacts") or {}).get("independent_audit.json") or {}
    freeze_sha = attestation.get("freeze_sha256") or audit.get("freeze_sha256")

    return {
        "schema": data.get("schema", "round4_complete/v1"),
        "headline": data.get("headline"),
        "freeze_sha256": freeze_sha,
        "primary_scores": data.get("primary_scores") or [],
        "portfolio_scores": data.get("portfolio_scores") or [],
        "honesty_caveats": {
            "headline": data.get("headline"),
            "holdout_reason": audit.get("holdout_reason"),
            "scope_note": audit.get("scope_note"),
            "genuinely_untouched_2023_2026_holdout": audit.get(
                "genuinely_untouched_2023_2026_holdout", False
            ),
            "book_conventions": audit.get("book_conventions") or [],
            "vendor_archive_caveat": (data.get("discovery") or {}).get("vendor_archive_caveat"),
        },
        "round4_source": str(_ROUND4_SUMMARY.relative_to(_REPO_ROOT)),
        "evidence_disclaimer": (
            "Round-4 hypotheses are UNPROVEN at m=3 Holm; portfolio metrics are "
            "historical conditional replay — not live P&L or PROVEN edge."
        ),
        "unified_verdict": round7_out_of_universe_audit.get(
            "unified_verdict", ROUND7_OVERALL_VERDICT
        ),
        "gemini_overlay_audit": gemini_overlay_audit,
        "round5_holdout_audit": round5_holdout_audit,
        "round6_walkforward_audit": round6_walkforward_audit,
        "round7_out_of_universe_audit": round7_out_of_universe_audit,
    }


def round3_empirical_card(
    candidate: str,
    regime: str,
    horizon: str,
) -> Optional[Dict[str, Any]]:
    """Pull one Round-3 result row; attach evidence tier for API consumers."""
    data = _load_round3_summary()
    for row in data.get("results") or []:
        if (
            row.get("candidate") == candidate
            and row.get("regime") == regime
            and row.get("horizon") == horizon
            and (row.get("n_trades") or 0) > 0
        ):
            card = dict(row)
            card["evidence_tier"] = "VALIDATED_LEAD_OOS_PENDING"
            card["round3_source"] = str(_ROUND3_SUMMARY.relative_to(_REPO_ROOT))
            return card
    return None


def classify_regime(vix: Optional[float]) -> str:
    if vix is None or (isinstance(vix, float) and np.isnan(vix)):
        return "MISSING"
    if vix < 16:
        return "LOW"
    if vix <= 22:
        return "MID"
    return "HIGH"


def apply_triple_kill_sizing(kill_count: int, base_size: float = DEFAULT_BASE_SIZE) -> Dict[str, Any]:
    """
    Position sizing with explicit triple-kill halt (W5 fix).

    Three simultaneous risk kills MUST force flat — no SIZE_FLOOR override.
    """
    kill_count = max(0, int(kill_count))
    if kill_count >= 3:
        return {
            "kill_count": kill_count,
            "triple_kill": True,
            "no_trade": True,
            "recommended_size": 0.0,
            "reason": "triple_kill: >=3 risk vetoes — hard flat (overrides 0.10 size floor)",
        }
    scale = {0: 1.0, 1: 0.5, 2: 1.0 / 3.0}.get(kill_count, 0.0)
    raw = base_size * scale
    size = max(SIZE_FLOOR, raw) if kill_count < 3 else 0.0
    return {
        "kill_count": kill_count,
        "triple_kill": False,
        "no_trade": False,
        "recommended_size": round(size, 6),
        "reason": f"kill_count={kill_count}; base={base_size}; scaled={raw:.4f}; floor={SIZE_FLOOR}",
    }


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(c).strip().lower().replace(" ", "_") for c in out.columns]
    required = {"close", "high", "low", "open", "volume"}
    missing = required - set(out.columns)
    if missing:
        raise ValueError(f"OHLCV missing columns: {sorted(missing)}")
    if not isinstance(out.index, pd.DatetimeIndex):
        if "date" in out.columns:
            out["date"] = pd.to_datetime(out["date"])
            out = out.set_index("date")
        elif "datetime" in out.columns:
            out["datetime"] = pd.to_datetime(out["datetime"])
            out = out.set_index("datetime")
        else:
            raise ValueError("dataframe needs DatetimeIndex or date/datetime column")
    return out.sort_index()


def _closes_by_trading_day(ohlcv: pd.DataFrame) -> pd.Series:
    """Daily close indexed by YYYY-MM-DD (no forward-fill)."""
    bars = _normalize_ohlcv(ohlcv)
    day_keys = pd.DatetimeIndex(bars.index).strftime("%Y-%m-%d")
    return pd.Series(bars["close"].astype(float).values, index=day_keys)


def compute_point_in_time_spy_beta60(
    asset_closes: pd.Series,
    spy_closes: pd.Series,
    as_of_day: Optional[str] = None,
) -> Optional[float]:
    """
    Trailing 60-session OLS beta vs SPY (point-in-time, no future leakage).
    beta = Cov_60(r_asset, r_spy) / Var_60(r_spy), clipped to [0.50, 1.50].
    """
    asset = asset_closes.sort_index()
    spy = spy_closes.sort_index()
    if as_of_day:
        asset = asset[asset.index <= as_of_day]
        spy = spy[spy.index <= as_of_day]
    aligned = pd.concat([asset, spy], axis=1, join="inner")
    aligned.columns = ["asset", "spy"]
    if len(aligned) < 61:
        return None
    returns = aligned.pct_change().dropna()
    if len(returns) < 60:
        return None
    tail = returns.tail(60)
    r_a = tail["asset"].astype(float)
    r_s = tail["spy"].astype(float)
    var_s = float(np.var(r_s.values, ddof=1))
    if var_s <= 1e-12:
        return None
    cov = float(np.cov(r_a.values, r_s.values, ddof=1)[0, 1])
    raw_beta = cov / var_s
    # Identical histories → unit beta (e.g. SPY vs SPY).
    if np.allclose(r_a.values, r_s.values, rtol=0, atol=1e-12):
        return 1.0
    return float(np.clip(raw_beta, 0.50, 1.50))


def _series_lookup_on_or_before(
    series: Optional[pd.Series], day_key: str
) -> Tuple[Optional[float], Optional[str]]:
    if series is None or len(series) == 0:
        return None, None
    series = series.sort_index()
    if day_key in series.index:
        return float(series.loc[day_key]), day_key
    idx = series.index.astype(str)
    past = series[idx <= day_key]
    if len(past):
        vix_day = str(past.index[-1])[:10]
        return float(past.iloc[-1]), vix_day
    return None, None


def compute_point_in_time_features(
    ohlcv: pd.DataFrame,
    vix_close_by_day: Optional[pd.Series] = None,
    vix3m_close_by_day: Optional[pd.Series] = None,
) -> Dict[str, Any]:
    """Last complete bar only — no lookahead."""
    bars = _normalize_ohlcv(ohlcv)
    if len(bars) < 51:
        raise ValueError("need >= 51 daily bars for sma50 point-in-time features")

    close = bars["close"]
    open_series = bars["open"]
    high = bars["high"]
    volume = bars["volume"]

    open_px = float(open_series.iloc[-1])
    prev_close = float(close.iloc[-2]) if len(close) >= 2 else float("nan")
    gap_signal = (
        float((open_px / prev_close) - 1.0)
        if prev_close and not np.isnan(prev_close) and prev_close > 0
        else float("nan")
    )
    c059_gap_pass = (
        bool(gap_signal >= C059_SIGNAL_GAP_FLOOR)
        if not np.isnan(gap_signal)
        else None
    )

    ret1 = float(close.pct_change().iloc[-1])
    ret5 = float((close.iloc[-1] / close.iloc[-6]) - 1.0) if len(close) >= 6 else float("nan")
    sma20 = float(close.rolling(20, min_periods=20).mean().iloc[-1])
    sma50 = float(close.rolling(50, min_periods=50).mean().iloc[-1])
    prior20high = float(high.shift(1).rolling(20, min_periods=20).max().iloc[-1])
    vol_ma = volume.shift(1).rolling(20, min_periods=20).mean().iloc[-1]
    volume_ratio = float(volume.iloc[-1] / vol_ma) if vol_ma and vol_ma > 0 else float("nan")

    as_of = bars.index[-1]
    day_key = as_of.strftime("%Y-%m-%d") if hasattr(as_of, "strftime") else str(as_of)[:10]

    vix, vix_day = _series_lookup_on_or_before(vix_close_by_day, day_key)
    vix3m, vix3m_day = _series_lookup_on_or_before(vix3m_close_by_day, day_key)
    vix_term_ratio: Optional[float] = None
    vix_backwardation: Optional[bool] = None
    if vix is not None and vix3m is not None and vix3m > 0:
        vix_term_ratio = float(vix) / float(vix3m)
        vix_backwardation = vix_term_ratio > 1.0

    regime = classify_regime(vix)
    downtrend = bool(sma20 < sma50 and ret5 < 0)

    return {
        "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of),
        "day": day_key,
        "open": open_px,
        "close": float(close.iloc[-1]),
        "gap_signal": gap_signal if not np.isnan(gap_signal) else None,
        "c059_gap_pass": c059_gap_pass,
        "ret1": ret1,
        "ret5": ret5,
        "sma20": sma20,
        "sma50": sma50,
        "prior20high": prior20high,
        "volume_ratio": volume_ratio,
        "vix": vix,
        "vix_asof_day": vix_day,
        "vix3m": vix3m,
        "vix3m_asof_day": vix3m_day,
        "vix_term_ratio": vix_term_ratio,
        "vix_backwardation": vix_backwardation,
        "regime": regime,
        "downtrend": downtrend,
    }


def _fetch_yfinance_history(symbol: str, period: str = "6mo") -> pd.DataFrame:
    cache_key = (str(symbol).upper(), str(period))
    now = time.monotonic()
    with _yfinance_cache_lock:
        cached = _yfinance_history_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _YFINANCE_TTL_SECONDS:
            return cached[1].copy()
    try:
        import yfinance as yf

        t = yf.Ticker(symbol)
        hist = t.history(period=period, interval="1d", auto_adjust=True)
        if hist is None or hist.empty:
            raise RuntimeError(f"empty history for {symbol}")
        with _yfinance_cache_lock:
            if len(_yfinance_history_cache) >= 160:
                expired = [
                    k for k, (ts, _) in _yfinance_history_cache.items()
                    if (now - ts) >= _YFINANCE_TTL_SECONDS
                ]
                for k in expired:
                    _yfinance_history_cache.pop(k, None)
                if len(_yfinance_history_cache) >= 160:
                    _yfinance_history_cache.clear()
            _yfinance_history_cache[cache_key] = (now, hist)
        return hist.copy()
    except Exception as exc:
        logger.warning("yfinance fetch failed for %s: %s", symbol, exc)
        raise


_ORIG_FETCH_YFINANCE_HISTORY = _fetch_yfinance_history


def _prefetch_live_universe_batch(symbols: List[str]) -> None:
    """Single-request yf.download prefetch for Render 0.1-vCPU (replaces 32 TLS calls with 1).

    Automatically bypassed whenever `_fetch_yfinance_history` is monkeypatched in unit tests.
    """
    if _fetch_yfinance_history is not _ORIG_FETCH_YFINANCE_HISTORY:
        return
    if len(symbols) < 2:
        return
    now = time.monotonic()
    needed: List[str] = []
    with _yfinance_cache_lock:
        for sym in symbols:
            su = str(sym).upper()
            p_req = "1y" if su in (VIX_SYMBOL, VIX3M_SYMBOL, "HYG", "IEF") else "6mo"
            cached = _yfinance_history_cache.get((su, p_req))
            if cached is None or (now - cached[0]) >= _YFINANCE_TTL_SECONDS:
                if su not in needed:
                    needed.append(su)
    if len(needed) < 2:
        return
    try:
        import yfinance as yf

        raw = yf.download(
            needed,
            period="1y",
            interval="1d",
            auto_adjust=True,
            group_by="ticker",
            progress=False,
            threads=False,
        )
        if raw is None or raw.empty:
            return
        store_ts = time.monotonic()
        with _yfinance_cache_lock:
            for su in needed:
                try:
                    sub = raw[su] if isinstance(raw.columns, pd.MultiIndex) else raw
                    sub = sub.dropna(how="all")
                    if "Close" in sub.columns:
                        sub = sub.dropna(subset=["Close"])
                    if sub.empty:
                        continue
                    _yfinance_history_cache[(su, "1y")] = (store_ts, sub.copy())
                    _yfinance_history_cache[(su, "6mo")] = (store_ts, sub.tail(135).copy())
                except Exception:
                    continue
    except Exception as exc:
        logger.debug("batch yfinance prefetch fallback to per-symbol: %s", exc)


def _vix_series_from_fetch() -> pd.Series:
    vix_df = _fetch_yfinance_history(VIX_SYMBOL, period="1y")
    vix_df = _normalize_ohlcv(vix_df)
    idx = vix_df.index
    days = pd.Series(idx).dt.strftime("%Y-%m-%d").values
    return pd.Series(vix_df["close"].values, index=days)


def _vix3m_series_from_fetch() -> Optional[pd.Series]:
    try:
        vix3m_df = _fetch_yfinance_history(VIX3M_SYMBOL, period="1y")
        vix3m_df = _normalize_ohlcv(vix3m_df)
        days = pd.Series(vix3m_df.index).dt.strftime("%Y-%m-%d").values
        return pd.Series(vix3m_df["close"].values, index=days)
    except Exception as exc:
        logger.warning("^VIX3M unavailable: %s", exc)
        return None


def _signals_and_vetoes(
    symbol: str,
    features: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Mechanical high-VIX signals + symbol-level veto registry (fail-closed on ^VIX3M)."""
    regime = features.get("regime")
    vix = features.get("vix")
    ret1 = features.get("ret1")
    ret5 = features.get("ret5")
    sma20 = features.get("sma20")
    sma50 = features.get("sma50")

    signals: List[Dict[str, Any]] = []
    vetoes: List[Dict[str, Any]] = []

    vix_backwardation = features.get("vix_backwardation")
    vix3m = features.get("vix3m")

    if regime == "HIGH" and vix is not None and vix > 22:
        capitulation_core = (
            sma20 < sma50 and ret5 is not None and ret5 < 0 and ret1 is not None and ret1 < 0
        )
        backwardation_ok = vix_backwardation is True
        backwardation_unverified = vix3m is None and vix_backwardation is None

        if capitulation_core and backwardation_ok:
            card_r4 = round4_empirical_card(ROUND4_H1_HYPOTHESIS)
            card_1d = card_r4 or round3_empirical_card(CAPITULATION_CANDIDATE, "HIGH", "1d")
            card_5d = round3_empirical_card(CAPITULATION_CANDIDATE, "HIGH", "5d")
            signals.append(
                {
                    "signal_type": "H1_CAPITULATION_LONG_1D",
                    "legacy_signal_type": "CAPITULATION_SNAPBACK_LONG",
                    "symbol": symbol,
                    "action": "LONG",
                    "hold_horizons_days": [1],
                    "entry_style": "next_open",
                    "conditions": {
                        "vix_gt": 22,
                        "vix_backwardation": True,
                        "sma20_lt_sma50": True,
                        "ret5_lt": 0,
                        "ret1_lt": 0,
                    },
                    "empirical_card_1d": card_1d,
                    "empirical_card_5d": card_5d,
                }
            )
        elif capitulation_core and backwardation_unverified:
            card_1d = round3_empirical_card(CAPITULATION_CANDIDATE, "HIGH", "1d")
            card_5d = round3_empirical_card(CAPITULATION_CANDIDATE, "HIGH", "5d")
            signals.append(
                {
                    "signal_type": "CAPITULATION_SNAPBACK_LONG",
                    "symbol": symbol,
                    "action": "LONG",
                    "hold_horizons_days": [1, 5],
                    "entry_style": "next_open",
                    "backwardation_unverified": True,
                    "notes": ["^VIX3M unavailable — Round-4 H1 withheld; Round-3 legacy card only"],
                    "conditions": {
                        "vix_gt": 22,
                        "sma20_lt_sma50": True,
                        "ret5_lt": 0,
                        "ret1_lt": 0,
                    },
                    "empirical_card_1d": card_1d,
                    "empirical_card_5d": card_5d,
                }
            )

        if ret1 is not None and ret1 <= H3_MEANREV_RET1_LONG_THRESHOLD:
            card = round4_empirical_card(ROUND4_H3_HYPOTHESIS) or round3_empirical_card(
                MEAN_REVERSION_CANDIDATE, "HIGH", "1d"
            )
            signals.append(
                {
                    "signal_type": "H3_HighVIX_MeanRev_1d",
                    "legacy_signal_type": "HIGH_VIX_MEAN_REVERSION_1D",
                    "symbol": symbol,
                    "action": "LONG",
                    "hold_horizons_days": [1],
                    "entry_style": "next_open",
                    "frozen_rule": True,
                    "conditions": {
                        "vix_gt": 22,
                        "ret1_lte": H3_MEANREV_RET1_LONG_THRESHOLD,
                    },
                    "empirical_card_1d": card,
                }
            )
            if features.get("c059_gap_pass") is True:
                signals.append(
                    {
                        "signal_type": "C059_POST_PANIC_FIRST_UP_MOO",
                        "symbol": symbol,
                        "action": "LONG",
                        "hold_horizons_days": [1, 2, 3],
                        "entry_style": "next_open",
                        "exit_style": "first_up_close_or_3d_max_moo",
                        "frozen_rule": True,
                        "conditions": {
                            "vix_gt": 22,
                            "ret1_lte": H3_MEANREV_RET1_LONG_THRESHOLD,
                            "gap_signal_gte": C059_SIGNAL_GAP_FLOOR,
                            "requires_c059_macro_gate": True,
                        },
                        "empirical_card_1d": card,
                    }
                )

        if ret1 is not None and ret1 >= H2_SHORT_RIP_RET1_THRESHOLD:
            h2_card = round4_empirical_card(ROUND4_H2_HYPOTHESIS)
            vetoes.append(
                {
                    "veto": True,
                    "veto_type": "H2_SHORT_RIP_KILLED_ROUND4",
                    "blocked_action": "SHORT",
                    "reason": (
                        "Shorting High-VIX +1.5% 1d rips lost -0.2586% @ 1xSTRESS (PF 0.87) "
                        "in Round-4 OOS — killed hypothesis H2_HighVIX_Fade_1d."
                    ),
                    "empirical_card_1d": h2_card,
                }
            )

    return signals, vetoes


def evaluate_symbol_signals(
    symbol: str,
    features: Dict[str, Any],
) -> Dict[str, Any]:
    """Evaluate regime signals and vetoes for one symbol."""
    features = coerce_round3_feature_returns(features)
    regime = features.get("regime")
    signals, vetoes = _signals_and_vetoes(symbol, features)

    out = {
        "symbol": symbol,
        "features": features,
        "signals": signals,
        "vetoes": vetoes,
        "abstain_reason": None,
    }

    if regime in ("LOW", "MID"):
        out["abstain_reason"] = f"regime={regime}; high-VIX edges require VIX>22 (HIGH)"

    return out


def h2_short_rip_veto(
    features: Dict[str, Any],
    proposed_action: str,
) -> Optional[Dict[str, Any]]:
    """Veto shorting +1.5% 1d rips in High VIX (Round-4 killed H2)."""
    features = coerce_round3_feature_returns(features)
    action = (proposed_action or "").strip().upper()
    if action != "SHORT":
        return None
    vix = features.get("vix")
    ret1 = features.get("ret1")
    if vix is None or vix <= 22 or ret1 is None or ret1 < H2_SHORT_RIP_RET1_THRESHOLD:
        return None
    h2_card = round4_empirical_card(ROUND4_H2_HYPOTHESIS)
    return {
        "veto": True,
        "veto_type": "H2_SHORT_RIP_KILLED_ROUND4",
        "blocked_action": "SHORT",
        "reason": (
            "Shorting High-VIX +1.5% 1d rips lost -0.2586% @ 1xSTRESS (PF 0.87) in Round-4 OOS — "
            "killed hypothesis H2_HighVIX_Fade_1d."
        ),
        "regime": features.get("regime"),
        "empirical_card_1d": h2_card,
        "overridable": False,
    }


def build_c059_macro_gate_summary(
    credit_telemetry: Optional[Dict[str, Any]],
    enforce_c059_gate: bool,
) -> Dict[str, Any]:
    """Round-6 C059 telemetry overlay — historical risk control, UNPROVEN statistical edge."""
    tel = credit_telemetry or {}
    macro_pass = tel.get("c059_macro_gate_pass")
    if enforce_c059_gate and macro_pass is False:
        display_status = "C059_MACRO_CASCADE_VETO"
    elif macro_pass is True:
        display_status = "PASS"
    elif macro_pass is False:
        display_status = "FAIL"
    else:
        display_status = "UNKNOWN"
    return {
        "c059_credit20_pass": tel.get("c059_credit20_pass"),
        "c059_rate20_pass": tel.get("c059_rate20_pass"),
        "c059_macro_gate_pass": macro_pass,
        "status": display_status,
        "enforced": bool(enforce_c059_gate),
        "gating_status": tel.get(
            "gating_status",
            "ROUND6_SEALED_RISK_CONTROL_TELEMETRY_UNPROVEN_EDGE",
        ),
    }


def build_c059_strict_eligibility(
    symbol: str,
    features: Dict[str, Any],
    credit_telemetry: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Full 5-gate sealed C059 rule check (round6_book.py SHA a48cae15...)."""
    feats = coerce_round3_feature_returns(features or {})
    tel = credit_telemetry or {}
    vix = feats.get("vix")
    ret1 = feats.get("ret1")
    gap = feats.get("gap_signal")
    vix_ok = bool(vix is not None and float(vix) > 22.0)
    ret1_ok = bool(ret1 is not None and float(ret1) <= H3_MEANREV_RET1_LONG_THRESHOLD)
    gap_ok: Optional[bool] = (
        bool(float(gap) >= C059_SIGNAL_GAP_FLOOR)
        if gap is not None and not (isinstance(gap, float) and np.isnan(gap))
        else None
    )
    defensive = (symbol or "").upper() in C059_DEFENSIVE_DURATION_SYMBOLS
    credit_ok = True if defensive else tel.get("c059_credit20_pass")
    rate_ok = True if defensive else tel.get("c059_rate20_pass")
    macro_ok = True if defensive else tel.get("c059_macro_gate_pass")
    strict_ok = bool(
        vix_ok
        and ret1_ok
        and gap_ok is True
        and credit_ok is True
        and rate_ok is True
        and macro_ok is True
    )
    disqualifiers: List[str] = []
    if not vix_ok:
        disqualifiers.append("VIX_LE_22")
    if not ret1_ok:
        disqualifiers.append("RET1_GT_NEG_1_5PCT")
    if gap_ok is False:
        disqualifiers.append("C059_SIGNAL_GAP_LT_NEG_1_0PCT")
    elif gap_ok is None:
        disqualifiers.append("C059_SIGNAL_GAP_UNAVAILABLE")
    if credit_ok is False:
        disqualifiers.append("C059_CREDIT20_LT_NEG_2_0PCT")
    if rate_ok is False:
        disqualifiers.append("C059_RATE20_LT_NEG_3_0PCT")
    if macro_ok is None and not defensive:
        disqualifiers.append("C059_MACRO_TELEMETRY_UNAVAILABLE")
    return {
        "candidate_id": "C059",
        "vix_gt_22": vix_ok,
        "ret1_lte_neg_1_5pct": ret1_ok,
        "gap_signal_pct": round(float(gap) * 100.0, 4) if gap_ok is not None else None,
        "gap_gte_neg_1_0pct": gap_ok,
        "credit20_gte_neg_2_0pct": credit_ok,
        "rate20_gte_neg_3_0pct": rate_ok,
        "strict_c059_eligible": strict_ok,
        "disqualifiers": disqualifiers,
        "entry_style": "next_open_moo",
        "exit_style": "first_up_close_or_3d_max_moo",
        "evidence_verdict": "UNPROVEN",
    }


def c059_macro_gate_blocks_long(
    symbol: str,
    proposed_action: str,
    credit_telemetry: Optional[Dict[str, Any]],
    *,
    enforce_c059_gate: bool,
) -> bool:
    if not enforce_c059_gate or not credit_telemetry:
        return False
    action = (proposed_action or "").strip().upper()
    if action not in ("BUY", "LONG"):
        return False
    sym = (symbol or "").upper()
    if sym in C059_DEFENSIVE_DURATION_SYMBOLS:
        return False
    if credit_telemetry.get("c059_macro_gate_pass") is False:
        return True
    if credit_telemetry.get("c059_credit20_pass") is False:
        return True
    if credit_telemetry.get("c059_rate20_pass") is False:
        return True
    return False


def resolve_proposed_trade_veto(
    features: Dict[str, Any],
    proposed_action: str,
) -> Optional[Dict[str, Any]]:
    """Single veto for vet_proposed_trade — H2 rip block before crash-short panic block."""
    rip = h2_short_rip_veto(features, proposed_action)
    if rip is not None:
        return rip
    return crash_short_veto(features, proposed_action)


def crash_short_veto(
    features: Dict[str, Any],
    proposed_action: str,
) -> Optional[Dict[str, Any]]:
    """Veto shorting oversold panic states (Round-3 crash flip killed)."""
    features = coerce_round3_feature_returns(features)
    action = (proposed_action or "").strip().upper()
    if action != "SHORT":
        return None
    vix = features.get("vix")
    if vix is None or vix < 16:
        return None
    if not (features.get("sma20", 0) < features.get("sma50", 0) and features.get("ret5", 0) < 0):
        return None

    regime = features.get("regime")
    high_card = round3_empirical_card(CRASH_FLIP_CANDIDATE, "HIGH", "1d")
    midhigh_card = round3_empirical_card(CRASH_FLIP_CANDIDATE, "MID+HIGH", "1d")

    stress_high = (high_card or {}).get("stress_exp_pct", -1.170133537935279)
    stress_midhigh = (midhigh_card or {}).get("stress_exp_pct", -0.7847699863440846)

    return {
        "veto": True,
        "veto_type": "CRASH_SHORT_VETO",
        "reason": (
            f"SHORT vetoed in downtrend panic: Round-3 B_crash_flip_proxy "
            f"HIGH 1d STRESS {stress_high:.4f}% | MID+HIGH 1d STRESS {stress_midhigh:.4f}%"
        ),
        "regime": regime,
        "round3_high_1d_stress_exp_pct": stress_high,
        "round3_midhigh_1d_stress_exp_pct": stress_midhigh,
        "overridable": False,
    }


def _anonymize_for_gemini(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Strip calendar dates before LLM — keep structure only."""
    clean = json.loads(json.dumps(payload, default=str))

    def _scrub(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _scrub(v) for k, v in obj.items() if k not in ("as_of", "day", "vix_asof_day")}
        if isinstance(obj, list):
            return [_scrub(x) for x in obj]
        return obj

    return _scrub(clean)


def _llm_action_from_gemini_answers(answers: Dict[str, Any]) -> Optional[str]:
    """Normalize Gemini decision API action for overlay audit (SELL / NO_TRADE semantics)."""
    action_block = answers.get("action")
    if not isinstance(action_block, dict):
        return None
    raw = str(action_block.get("choice") or "").strip().upper()
    if raw == "SHORT":
        return "SELL"
    if raw == "WATCH":
        return "NO_TRADE"
    if raw in ("LONG", "SELL", "NO_TRADE"):
        return raw
    return raw or None


def _attach_gemini_advisory_only(
    gemini: Optional[Dict[str, Any]],
    mechanical: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    if gemini is None:
        return None
    out = dict(gemini)
    out["advisory_only"] = True
    out["gating_policy"] = GEMINI_GATING_POLICY
    out["may_alter_mechanical_gates"] = False
    if mechanical is not None:
        out["mechanical_snapshot"] = mechanical
    return out


def optional_gemini_conviction(
    context: Dict[str, Any],
    include: bool,
) -> Optional[Dict[str, Any]]:
    if not include:
        return None
    try:
        from backend.app.graph.llm_client import gemini_decide, provider_configured
    except ImportError:
        return _attach_gemini_advisory_only(
            {"error": "llm_client unavailable", "configured": False, "advisory_only": True}
        )

    if not provider_configured("gemini"):
        return _attach_gemini_advisory_only({"configured": False, "advisory_only": True})

    anon = _anonymize_for_gemini(context)
    result = gemini_decide(anon)
    answers = result.get("answers") or {}
    conviction = answers.get("conviction") or {}
    base = {
        "configured": True,
        "advisory_only": True,
        "model": result.get("model"),
        "llm_action": _llm_action_from_gemini_answers(answers),
        "conviction_score": conviction.get("score"),
        "conviction_confidence": conviction.get("confidence"),
        "latency_ms": result.get("latency_ms"),
        "error": result.get("error"),
    }
    return _attach_gemini_advisory_only(base)


def _universe_label_for_symbols(syms: List[str]) -> str:
    t = tuple(syms)
    if t == DEFAULT_SYMBOLS:
        return "core8"
    if t == ROUND5_ALL_16_SYMBOLS:
        return "all16"
    if t == tuple(ROUND7_UNTOUCHED_12_SYMBOLS):
        return "untouched12"
    if t == tuple(ROUND7_ALL_28_SYMBOLS):
        return "all28"
    return "custom"


def _spy_closes_for_beta60(
    ohlcv_by_sym: Dict[str, pd.DataFrame],
    data_override: Optional[Dict[str, pd.DataFrame]],
) -> Optional[pd.Series]:
    if "SPY" in ohlcv_by_sym:
        return _closes_by_trading_day(ohlcv_by_sym["SPY"])
    if data_override is not None:
        if "SPY" in data_override:
            return _closes_by_trading_day(data_override["SPY"])
        return None
    try:
        return _closes_by_trading_day(_fetch_yfinance_history("SPY"))
    except Exception:
        logger.warning("SPY history unavailable for beta60 hedge sizing telemetry")
        return None


def _attach_spy_beta_hedge_fields(
    per_symbol: List[Dict[str, Any]],
    ohlcv_by_sym: Dict[str, pd.DataFrame],
    spy_closes: Optional[pd.Series],
) -> None:
    for row in per_symbol:
        row["spy_beta_60d"] = None
        row["spy_hedge_notional_per_1k"] = None
        sym = row.get("symbol")
        if not sym or row.get("error") or spy_closes is None:
            continue
        ohlcv = ohlcv_by_sym.get(str(sym))
        if ohlcv is None:
            continue
        as_of = (row.get("features") or {}).get("day")
        try:
            asset_closes = _closes_by_trading_day(ohlcv)
            beta = compute_point_in_time_spy_beta60(
                asset_closes,
                spy_closes,
                as_of_day=as_of,
            )
        except Exception:
            beta = None
        if beta is None:
            continue
        row["spy_beta_60d"] = round(float(beta), 4)
        row["spy_hedge_notional_per_1k"] = round(1000.0 * float(beta), 2)


def _build_spy_hedge_ticket(
    sym: str,
    proposed_action: str,
    approved: bool,
    sizing: Dict[str, Any],
    ohlcv: pd.DataFrame,
    data_override: Optional[Dict[str, pd.DataFrame]],
    as_of_day: Optional[str],
) -> Dict[str, Any]:
    """Round-7 diagnostic pair-hedge sizing ticket (UNPROVEN statistical edge)."""
    action = (proposed_action or "").strip().upper()
    ohlcv_by_sym: Dict[str, pd.DataFrame] = {sym: ohlcv}
    spy_closes = _spy_closes_for_beta60(ohlcv_by_sym, data_override)
    spy_beta_60d: Optional[float] = None
    if spy_closes is not None:
        try:
            asset_closes = _closes_by_trading_day(ohlcv)
            if sym == "SPY" and len(asset_closes) >= 61:
                spy_beta_60d = 1.0
            else:
                spy_beta_60d = compute_point_in_time_spy_beta60(
                    asset_closes,
                    spy_closes,
                    as_of_day=as_of_day,
                )
        except Exception:
            spy_beta_60d = None

    ineligible: Dict[str, Any] = {
        "eligible": False,
        "spy_beta_60d": round(spy_beta_60d, 4) if spy_beta_60d is not None else None,
        "telemetry_status": ROUND7_SPY_HEDGE_SIZING_TELEMETRY,
        **_round7_spy_hedge_financing_guard(),
    }
    if (
        action in ("BUY", "LONG")
        and sym not in C059_DEFENSIVE_DURATION_SYMBOLS
        and approved
        and spy_beta_60d is not None
        and np.isfinite(spy_beta_60d)
    ):
        return {
            "eligible": True,
            "hedge_symbol": "SPY",
            "hedge_action": "SHORT_MOO",
            "spy_beta_60d": round(float(spy_beta_60d), 4),
            "hedge_notional_per_1k_long": round(1000.0 * float(spy_beta_60d), 2),
            "recommended_long_size": sizing["recommended_size"],
            "recommended_spy_short_size": round(
                float(sizing["recommended_size"]) * float(spy_beta_60d), 4
            ),
            "telemetry_status": ROUND7_SPY_HEDGE_SIZING_TELEMETRY,
            **_round7_spy_hedge_financing_guard(),
        }
    return ineligible


def evaluate_regime_edge(
    symbols: Optional[List[str]] = None,
    data_override: Optional[Dict[str, pd.DataFrame]] = None,
    vix_override: Optional[pd.Series] = None,
    vix3m_override: Optional[pd.Series] = None,
    hyg_override: Optional[Union[pd.Series, pd.DataFrame]] = None,
    ief_override: Optional[Union[pd.Series, pd.DataFrame]] = None,
    include_gemini_decision: bool = False,
) -> Dict[str, Any]:
    syms = list(symbols or DEFAULT_SYMBOLS)
    per_symbol: List[Dict[str, Any]] = []
    ohlcv_by_sym: Dict[str, pd.DataFrame] = {}

    vix_series = vix_override
    vix3m_series = vix3m_override
    if data_override is None and len(syms) >= 2:
        batch_targets = list(dict.fromkeys(list(syms) + ["SPY", VIX_SYMBOL, VIX3M_SYMBOL, "HYG", "IEF"]))
        _prefetch_live_universe_batch(batch_targets)
    if vix_series is None and not data_override:
        try:
            vix_series = _vix_series_from_fetch()
        except Exception:
            vix_series = None
    if vix3m_series is None and not data_override:
        vix3m_series = _vix3m_series_from_fetch()

    fetched_live: Dict[str, Any] = {}
    missing_live_syms: List[str] = []
    for sym in syms:
        if not (data_override and sym in data_override) and sym not in missing_live_syms:
            missing_live_syms.append(sym)
    if data_override is None and "SPY" not in missing_live_syms and syms:
        # Prefetch SPY concurrently with basket so _spy_closes_for_beta60 has zero sequential wait
        missing_live_syms.append("SPY")

    if missing_live_syms:
        if len(missing_live_syms) == 1:
            s0 = missing_live_syms[0]
            try:
                fetched_live[s0] = _fetch_yfinance_history(s0)
            except Exception as exc:
                fetched_live[s0] = exc
        else:
            max_w = min(8, len(missing_live_syms))
            with ThreadPoolExecutor(max_workers=max_w) as pool:
                fut_map = {
                    s: pool.submit(_fetch_yfinance_history, s)
                    for s in missing_live_syms
                }
                for s, fut in fut_map.items():
                    try:
                        fetched_live[s] = fut.result()
                    except Exception as exc:
                        fetched_live[s] = exc

    if data_override is None and "SPY" in fetched_live and not isinstance(fetched_live["SPY"], Exception):
        ohlcv_by_sym["SPY"] = fetched_live["SPY"]

    for sym in syms:
        try:
            if data_override and sym in data_override:
                ohlcv = data_override[sym]
            else:
                res = fetched_live.get(sym)
                if isinstance(res, Exception):
                    raise res
                ohlcv = res if res is not None else _fetch_yfinance_history(sym)
            feats = compute_point_in_time_features(
                ohlcv,
                vix_close_by_day=vix_series,
                vix3m_close_by_day=vix3m_series,
            )
            ohlcv_by_sym[sym] = ohlcv
            per_symbol.append(evaluate_symbol_signals(sym, feats))
        except Exception as exc:
            per_symbol.append(
                {
                    "symbol": sym,
                    "error": str(exc),
                    "signals": [],
                    "vetoes": [],
                }
            )

    r4 = _load_round4_summary()
    universe_label = _universe_label_for_symbols(syms)
    spy_closes = _spy_closes_for_beta60(ohlcv_by_sym, data_override)
    _attach_spy_beta_hedge_fields(per_symbol, ohlcv_by_sym, spy_closes)
    payload = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbols": syms,
        "default_universe": list(DEFAULT_SYMBOLS),
        "round5_all_16_symbols": list(ROUND5_ALL_16_SYMBOLS),
        "round5_unseen_symbols": list(ROUND5_UNSEEN_SYMBOLS),
        "round7_untouched_12_symbols": list(ROUND7_UNTOUCHED_12_SYMBOLS),
        "round7_all_28_symbols": list(ROUND7_ALL_28_SYMBOLS),
        "spy_hedge_sizing_telemetry": ROUND7_SPY_HEDGE_SIZING_TELEMETRY,
        "universe": universe_label,
        "per_symbol": per_symbol,
        "round3_verdict": (_load_round3_summary().get("verdict") or "NO_PROVEN_EDGE"),
        "round4_headline": r4.get("headline"),
        "round4_primary_scores": r4.get("primary_scores") or [],
        "prior_claim_correction": (
            "Legacy DP bounce win-rate labels are UNPROVEN_BOUNCE_ARTIFACT; "
            "Round-4 frozen H1/H3 rules are HISTORICAL_CONDITIONAL_UNPROVEN — not PROVEN edge."
        ),
    }
    mechanical = {
        "per_symbol_signals": [
            {"symbol": row.get("symbol"), "signals": list(row.get("signals") or [])}
            for row in per_symbol
        ],
    }
    gemini = optional_gemini_conviction(payload, include_gemini_decision)
    payload["gemini_conviction"] = _attach_gemini_advisory_only(gemini, mechanical)

    as_of_day: Optional[str] = None
    for row in per_symbol:
        feats = row.get("features") or {}
        if feats.get("day"):
            as_of_day = feats["day"]
            break

    from backend.app.signals.credit_cascade_monitor import compute_credit_cascade_telemetry

    credit_allow_network = not (
        data_override is not None and hyg_override is None and ief_override is None
    )
    payload["credit_rate_telemetry"] = compute_credit_cascade_telemetry(
        as_of_day=as_of_day,
        hyg_override=hyg_override,
        ief_override=ief_override,
        vix_override=vix_override if vix_override is not None else vix_series,
        allow_network=credit_allow_network,
    )
    credit_tel = payload["credit_rate_telemetry"]
    payload["c059_strict_eligibility_by_symbol"] = {
        str(row.get("symbol") or ""): build_c059_strict_eligibility(
            str(row.get("symbol") or ""),
            row["features"],
            credit_tel if isinstance(credit_tel, dict) else None,
        )
        for row in per_symbol
        if "features" in row and isinstance(row["features"], dict)
    }
    if data_override is None and vix_override is None and vix3m_override is None:
        try:
            from core.utils.unified_ledger import persist_regime_evaluation

            persist_regime_evaluation(payload, sync=False)
        except Exception:
            pass
    return payload


def vet_proposed_trade(
    symbol: str,
    proposed_action: str,
    kill_count: int = 0,
    data_override: Optional[Dict[str, pd.DataFrame]] = None,
    vix_override: Optional[pd.Series] = None,
    vix3m_override: Optional[pd.Series] = None,
    include_gemini_decision: bool = False,
    credit_telemetry: Optional[Dict[str, Any]] = None,
    enforce_c059_gate: bool = False,
) -> Dict[str, Any]:
    sym = (symbol or "SPY").upper()
    ohlcv = None
    if data_override and sym in data_override:
        ohlcv = data_override[sym]
    elif data_override and "SPY" in data_override:
        ohlcv = data_override["SPY"]
    else:
        try:
            ohlcv = _fetch_yfinance_history(sym)
        except Exception as exc:
            sizing = apply_triple_kill_sizing(kill_count)
            return {
                "symbol": sym,
                "proposed_action": proposed_action,
                "approved": False,
                "error": str(exc),
                "sizing": sizing,
            }

    vix_series = vix_override
    if vix_series is None and not data_override:
        try:
            vix_series = _vix_series_from_fetch()
        except Exception:
            vix_series = None

    vix3m_series = vix3m_override
    if vix3m_series is None and not data_override:
        vix3m_series = _vix3m_series_from_fetch()

    features = compute_point_in_time_features(
        ohlcv,
        vix_close_by_day=vix_series,
        vix3m_close_by_day=vix3m_series,
    )
    day_key = features.get("day")

    if credit_telemetry is None:
        from backend.app.signals.credit_cascade_monitor import compute_credit_cascade_telemetry

        if data_override is not None:
            credit_telemetry = compute_credit_cascade_telemetry(
                as_of_day=day_key,
                hyg_override=data_override.get("HYG"),
                ief_override=data_override.get("IEF"),
                vix_override=vix_series,
                allow_network=False,
            )
        elif enforce_c059_gate:
            credit_telemetry = compute_credit_cascade_telemetry(
                as_of_day=day_key,
                vix_override=vix_series,
                allow_network=True,
            )

    veto = resolve_proposed_trade_veto(features, proposed_action)
    sizing = apply_triple_kill_sizing(kill_count)

    c059_macro_gate = build_c059_macro_gate_summary(credit_telemetry, enforce_c059_gate)
    if c059_macro_gate_blocks_long(
        sym,
        proposed_action,
        credit_telemetry,
        enforce_c059_gate=enforce_c059_gate,
    ):
        veto = {
            "veto": True,
            "veto_type": C059_MACRO_CASCADE_VETO_TYPE,
            "veto_reason": C059_MACRO_CASCADE_VETO_TYPE,
            "reason": C059_MACRO_CASCADE_VETO_REASON,
            "overridable": False,
        }
        sizing = {**sizing, "no_trade": True, "recommended_size": 0.0, "reason": C059_MACRO_CASCADE_VETO_REASON}

    approved = sizing["no_trade"] is False and veto is None
    evidence_tier = "VALIDATED_LEAD_OOS_PENDING"
    reasons: List[str] = []
    if sizing["no_trade"]:
        reasons.append(sizing["reason"])
    if veto:
        reasons.append(veto.get("reason") or veto.get("veto_reason", ""))

    sym_eval = evaluate_symbol_signals(sym, features)
    for sig in sym_eval.get("signals") or []:
        card = sig.get("empirical_card_1d") or sig.get("empirical_card_5d")
        if isinstance(card, dict) and card.get("evidence_tier"):
            evidence_tier = card["evidence_tier"]
            break
    context = {
        "symbol": sym,
        "proposed_action": proposed_action,
        "features": features,
        "signals": sym_eval.get("signals"),
        "approved": approved,
    }
    mechanical = {
        "approved": approved,
        "veto": veto,
        "sizing": dict(sizing),
        "active_signals": list(sym_eval.get("signals") or []),
    }
    gemini = optional_gemini_conviction(context, include_gemini_decision)
    gemini = _attach_gemini_advisory_only(gemini, mechanical)

    spy_hedge_ticket = _build_spy_hedge_ticket(
        sym,
        proposed_action,
        approved,
        sizing,
        ohlcv,
        data_override,
        day_key,
    )

    # Hard lock: LLM overlay is advisory — never mutates mechanical approve/veto/sizing/signals.
    return {
        "symbol": sym,
        "proposed_action": (proposed_action or "").upper(),
        "approved": approved,
        "reasons": reasons,
        "features": features,
        "active_signals": sym_eval.get("signals"),
        "veto": veto,
        "veto_reason": veto.get("veto_reason") if isinstance(veto, dict) else None,
        "sizing": sizing,
        "evidence_tier": evidence_tier,
        "gemini_conviction": gemini,
        "c059_macro_gate": c059_macro_gate,
        "c059_strict_eligibility": build_c059_strict_eligibility(
            sym, features, credit_telemetry
        ),
        "credit_rate_telemetry": credit_telemetry,
        "spy_hedge_ticket": spy_hedge_ticket,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


# Public alias (Wave 14): live regime evaluation including β60 hedge telemetry.
compute_live_regime_edge = evaluate_regime_edge