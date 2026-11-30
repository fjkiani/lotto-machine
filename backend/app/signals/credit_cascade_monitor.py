"""
Point-in-time HYG/IEF credit-cascade + inverse-VIX slot telemetry (diagnostic only).

Round-6 walk-forward must seal before this gates H1/H3. No forward-fill across future dates.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Union

import pandas as pd

from backend.app.signals.high_vix_regime_engine import (
    VIX_SYMBOL,
    _fetch_yfinance_history,
    _normalize_ohlcv,
    _series_lookup_on_or_before,
)

logger = logging.getLogger(__name__)

HYG_SYMBOL = "HYG"
IEF_SYMBOL = "IEF"

GATING_STATUS_ROUND6_SEALED = "ROUND6_SEALED_RISK_CONTROL_TELEMETRY_UNPROVEN_EDGE"
GATING_STATUS_ROUND6_PENDING = GATING_STATUS_ROUND6_SEALED  # legacy alias for tests importing old name

ROUND6_C059_CREDIT20_FLOOR = -0.02
ROUND6_C059_RATE20_FLOOR = -0.03

FLAT_SLOT_WEIGHT = 0.333333
INVERSE_VIX_NUMERATOR = 22.0

SeriesOrFrame = Union[pd.Series, pd.DataFrame, None]


def _day_key(ts: Any) -> str:
    if hasattr(ts, "strftime"):
        return ts.strftime("%Y-%m-%d")
    return str(ts)[:10]


def _close_series_from_input(data: SeriesOrFrame) -> Optional[pd.Series]:
    if data is None:
        return None
    if isinstance(data, pd.Series):
        ser = data.sort_index()
        ser.index = pd.Index([_day_key(i) for i in ser.index])
        return ser.astype(float)
    if isinstance(data, pd.DataFrame):
        df = data.copy()
        if "close" in df.columns:
            cols = df.columns
        else:
            df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
            cols = df.columns
        if "close" not in cols:
            return None
        if not isinstance(df.index, pd.DatetimeIndex):
            if "date" in df.columns:
                df["date"] = pd.to_datetime(df["date"])
                df = df.set_index("date")
            elif "datetime" in df.columns:
                df["datetime"] = pd.to_datetime(df["datetime"])
                df = df.set_index("datetime")
        ser = df["close"].sort_index()
        ser.index = pd.Index([_day_key(i) for i in ser.index])
        return ser.astype(float)
    return None


def _fetch_close_series(symbol: str) -> pd.Series:
    hist = _normalize_ohlcv(_fetch_yfinance_history(symbol, period="1y"))
    idx = hist.index
    days = [_day_key(i) for i in idx]
    return pd.Series(hist["close"].values, index=days, dtype=float)


def _align_point_in_time(
    hyg: pd.Series,
    ief: pd.Series,
    as_of_day: str,
) -> tuple[pd.Series, pd.Series, str]:
    """Keep only bars on or before as_of_day; drop future bars (no forward-fill)."""
    hyg = hyg.sort_index()
    ief = ief.sort_index()
    hyg = hyg[hyg.index <= as_of_day]
    ief = ief[ief.index <= as_of_day]
    common = hyg.index.intersection(ief.index)
    hyg = hyg.loc[common]
    ief = ief.loc[common]
    if len(common) == 0:
        raise ValueError("no overlapping HYG/IEF history on or before as_of_day")
    effective_as_of = str(common[-1])
    return hyg, ief, effective_as_of


def compute_credit_cascade_telemetry(
    as_of_day: Optional[str] = None,
    hyg_override: SeriesOrFrame = None,
    ief_override: SeriesOrFrame = None,
    vix_override: SeriesOrFrame = None,
    *,
    allow_network: bool = True,
) -> Dict[str, Any]:
    """
    Strictly point-in-time macro stress telemetry for Round-6 diagnostic overlay.
    """
    base: Dict[str, Any] = {
        "diagnostic_only": True,
        "gating_status": GATING_STATUS_ROUND6_SEALED,
        "flat_slot_weight": FLAT_SLOT_WEIGHT,
    }

    hyg_series = _close_series_from_input(hyg_override)
    ief_series = _close_series_from_input(ief_override)

    if hyg_series is None or ief_series is None:
        if not allow_network:
            return {
                **base,
                "status": "unavailable",
                "unavailable_reason": "HYG/IEF overrides missing and network fetch disabled",
                "as_of_day": as_of_day,
            }
        try:
            if hyg_series is None:
                hyg_series = _fetch_close_series(HYG_SYMBOL)
            if ief_series is None:
                ief_series = _fetch_close_series(IEF_SYMBOL)
        except Exception as exc:
            logger.warning("credit cascade fetch failed: %s", exc)
            return {
                **base,
                "status": "unavailable",
                "unavailable_reason": str(exc),
                "as_of_day": as_of_day,
            }

    if as_of_day is None:
        as_of_day = str(max(hyg_series.index.max(), ief_series.index.max()))

    try:
        hyg_aligned, ief_aligned, effective_as_of = _align_point_in_time(
            hyg_series, ief_series, as_of_day
        )
    except ValueError as exc:
        return {
            **base,
            "status": "unavailable",
            "unavailable_reason": str(exc),
            "as_of_day": as_of_day,
        }

    if len(hyg_aligned) < 21:
        return {
            **base,
            "status": "unavailable",
            "unavailable_reason": "insufficient aligned sessions (need >= 21)",
            "as_of_day": effective_as_of,
        }

    ratio = (hyg_aligned / ief_aligned).astype(float)
    hyg_ief_ratio = float(ratio.iloc[-1])
    hyg_ief_sma20 = float(ratio.rolling(20, min_periods=20).mean().iloc[-1])
    hyg_ief_below_sma20 = bool(hyg_ief_ratio < hyg_ief_sma20)

    hyg_ief_ret5 = float((ratio.iloc[-1] / ratio.iloc[-6]) - 1.0) if len(ratio) >= 6 else None
    ief_ret5 = (
        float((ief_aligned.iloc[-1] / ief_aligned.iloc[-6]) - 1.0)
        if len(ief_aligned) >= 6
        else None
    )
    hyg_ief_ret20 = float((ratio.iloc[-1] / ratio.iloc[-21]) - 1.0)
    hyg_ret20 = float((hyg_aligned.iloc[-1] / hyg_aligned.iloc[-21]) - 1.0)
    ief_ret20 = float((ief_aligned.iloc[-1] / ief_aligned.iloc[-21]) - 1.0)

    # HYG/IEF ratio can fall when IEF rallies (flight-to-quality) even if HYG is stable.
    c059_credit20_pass = bool(
        hyg_ief_ret20 >= ROUND6_C059_CREDIT20_FLOOR
        or (hyg_ret20 >= ROUND6_C059_CREDIT20_FLOOR and ief_ret20 >= 0.0)
    )
    c059_rate20_pass = bool(ief_ret20 >= ROUND6_C059_RATE20_FLOOR)
    c059_macro_gate_pass = bool(c059_credit20_pass and c059_rate20_pass)

    vix_series = _close_series_from_input(vix_override)
    vix_val: Optional[float] = None
    vix_asof: Optional[str] = None
    if vix_series is not None and len(vix_series):
        vix_val, vix_asof = _series_lookup_on_or_before(vix_series, effective_as_of)
    elif allow_network:
        try:
            fetched = _fetch_close_series(VIX_SYMBOL)
            vix_val, vix_asof = _series_lookup_on_or_before(fetched, effective_as_of)
        except Exception as exc:
            logger.warning("VIX fetch for credit telemetry failed: %s", exc)

    inverse_vix_scale: Optional[float] = None
    vol_scaled_slot_weight: Optional[float] = None
    if vix_val is not None and vix_val > 0:
        inverse_vix_scale = float(min(1.0, INVERSE_VIX_NUMERATOR / vix_val))
        vol_scaled_slot_weight = round(FLAT_SLOT_WEIGHT * inverse_vix_scale, 6)

    return {
        **base,
        "status": "ok",
        "as_of_day": effective_as_of,
        "hyg_ief_ratio": round(hyg_ief_ratio, 6),
        "hyg_ief_sma20": round(hyg_ief_sma20, 6),
        "hyg_ief_below_sma20": hyg_ief_below_sma20,
        "hyg_ief_ret5": hyg_ief_ret5,
        "ief_ret5": ief_ret5,
        "hyg_ief_ret20": hyg_ief_ret20,
        "hyg_ret20": hyg_ret20,
        "ief_ret20": ief_ret20,
        "c059_credit20_pass": c059_credit20_pass,
        "c059_rate20_pass": c059_rate20_pass,
        "c059_macro_gate_pass": c059_macro_gate_pass,
        "c059_credit20_floor": ROUND6_C059_CREDIT20_FLOOR,
        "c059_rate20_floor": ROUND6_C059_RATE20_FLOOR,
        "vix": vix_val,
        "vix_asof_day": vix_asof,
        "inverse_vix_scale": inverse_vix_scale,
        "vol_scaled_slot_weight": vol_scaled_slot_weight,
    }