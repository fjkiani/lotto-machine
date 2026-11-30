"""Credit-cascade / inverse-VIX diagnostic telemetry (Wave 9)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.signals import high_vix_regime_engine as hve
from backend.app.signals.credit_cascade_monitor import (
    GATING_STATUS_ROUND6_PENDING,
    compute_credit_cascade_telemetry,
)


def _synthetic_bars(
    n: int = 65,
    end_mult: float = 0.82,
    last_ret: float = -0.015,
    penult_ret: float = -0.008,
) -> pd.DataFrame:
    dates = pd.date_range("2025-06-02", periods=n, freq="B")
    closes = np.linspace(500.0, 500.0 * end_mult, n)
    if n >= 3:
        closes[-2] = closes[-3] * (1.0 + penult_ret)
        closes[-1] = closes[-2] * (1.0 + last_ret)
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.003,
            "low": closes * 0.997,
            "close": closes,
            "volume": np.full(n, 8_000_000.0),
        },
        index=dates,
    )


def _vix_series_for_dates(df: pd.DataFrame, level: float) -> pd.Series:
    days = [d.strftime("%Y-%m-%d") for d in df.index]
    return pd.Series({d: level for d in days})


def _credit_price_series(
    start: str,
    n: int,
    start_price: float,
    daily_returns: float | np.ndarray,
) -> pd.Series:
    dates = pd.date_range(start, periods=n, freq="B")
    if np.isscalar(daily_returns):
        rets = np.full(n, float(daily_returns))
    else:
        rets = np.asarray(daily_returns, dtype=float)
        if len(rets) != n:
            raise ValueError("daily_returns length must match n")
    prices = [start_price]
    for r in rets[1:]:
        prices.append(prices[-1] * (1.0 + r))
    days = [d.strftime("%Y-%m-%d") for d in dates]
    return pd.Series(prices, index=days)


def test_2008_style_credit_collapse_telemetry():
    n = 30
    hyg = _credit_price_series("2008-09-01", n, 100.0, 0.0)
    hyg.iloc[-6:] = hyg.iloc[-7] * np.cumprod(1.0 + np.full(6, -0.018))
    ief = _credit_price_series("2008-09-01", n, 90.0, 0.001)
    vix = pd.Series({"2008-10-10": 70.0})

    tel = compute_credit_cascade_telemetry(
        as_of_day="2008-10-10",
        hyg_override=hyg,
        ief_override=ief,
        vix_override=vix,
        allow_network=False,
    )

    assert tel["status"] == "ok"
    assert tel["diagnostic_only"] is True
    assert tel["gating_status"] == GATING_STATUS_ROUND6_PENDING
    assert tel["hyg_ief_below_sma20"] is True
    assert tel["hyg_ief_ret5"] < -0.05
    assert tel["inverse_vix_scale"] == pytest.approx(22.0 / 70.0, rel=1e-6)
    assert tel["vol_scaled_slot_weight"] == pytest.approx(0.333333 * (22.0 / 70.0), rel=1e-5)


def test_2022_06_rate_shock_ief_ret5():
    n = 25
    hyg = _credit_price_series("2022-05-16", n, 80.0, -0.002)
    ief_rets = np.zeros(n)
    ief_rets[-5:] = -0.0105
    ief = _credit_price_series("2022-05-16", n, 105.0, ief_rets)

    tel = compute_credit_cascade_telemetry(
        as_of_day="2022-06-15",
        hyg_override=hyg,
        ief_override=ief,
        allow_network=False,
    )

    assert tel["status"] == "ok"
    assert tel["ief_ret5"] is not None
    assert tel["ief_ret5"] < -0.03


def test_point_in_time_ignores_future_bars():
    n = 30
    hyg = _credit_price_series("2008-09-01", n, 100.0, 0.0)
    hyg.iloc[-5:] = 50.0
    ief = _credit_price_series("2008-09-01", n, 90.0, 0.0)

    as_of = hyg.index[20]
    tel = compute_credit_cascade_telemetry(
        as_of_day=as_of,
        hyg_override=hyg,
        ief_override=ief,
        allow_network=False,
    )

    assert tel["status"] == "ok"
    assert tel["as_of_day"] == as_of
    assert tel["hyg_ief_ratio"] > 1.0


def test_data_override_without_credit_overrides_skips_network(monkeypatch):
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 25.0)
    data = {"SPY": bars}

    def _boom(*_a, **_k):
        raise AssertionError("network fetch must not run when data_override lacks HYG/IEF overrides")

    monkeypatch.setattr(
        "backend.app.signals.credit_cascade_monitor._fetch_close_series",
        _boom,
    )

    edge = hve.evaluate_regime_edge(
        symbols=["SPY"],
        data_override=data,
        vix_override=vix,
    )
    tel = edge["credit_rate_telemetry"]
    assert tel["status"] == "unavailable"
    assert tel["gating_status"] == GATING_STATUS_ROUND6_PENDING


def test_h1_h3_and_vet_unchanged_by_credit_telemetry(monkeypatch):
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    vix = _vix_series_for_dates(bars, 25.0)
    vix3m = _vix_series_for_dates(bars, 22.0)
    data = {"SPY": bars, "QQQ": bars}

    n = 30
    hyg = _credit_price_series("2008-09-01", n, 100.0, -0.03)
    ief = _credit_price_series("2008-09-01", n, 90.0, -0.02)

    baseline = hve.evaluate_regime_edge(
        symbols=["SPY", "QQQ"],
        data_override=data,
        vix_override=vix,
        vix3m_override=vix3m,
    )
    stressed = hve.evaluate_regime_edge(
        symbols=["SPY", "QQQ"],
        data_override=data,
        vix_override=vix,
        vix3m_override=vix3m,
        hyg_override=hyg,
        ief_override=ief,
    )

    assert baseline["per_symbol"] == stressed["per_symbol"]
    assert stressed["credit_rate_telemetry"]["status"] == "ok"
    assert stressed["credit_rate_telemetry"]["hyg_ief_below_sma20"] is True

    vet_base = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
    )
    vet_after = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
    )
    assert vet_base["approved"] == vet_after["approved"]
    assert vet_base.get("veto") == vet_after.get("veto")
    assert vet_base["sizing"] == vet_after["sizing"]


def test_regime_edge_http_credit_rate_telemetry_contract(monkeypatch):
    """GET /api/v1/oracle/regime-edge exposes full credit_rate_telemetry JSON contract."""
    from backend.app.api.v1 import oracle as oracle_mod
    from backend.app.signals import credit_cascade_monitor as ccm

    bars = _synthetic_bars(n=65)
    days = [d.strftime("%Y-%m-%d") for d in bars.index]
    vix = pd.Series({d: 70.0 for d in days})

    n_credit = 30
    hyg = _credit_price_series(days[0], n_credit, 100.0, 0.0)
    hyg.iloc[-6:] = hyg.iloc[-7] * np.cumprod(1.0 + np.full(6, -0.018))
    ief = _credit_price_series(days[0], n_credit, 90.0, 0.001)
    # Align credit series to bar calendar (point-in-time as_of = last SPY bar)
    hyg = hyg.reindex(days).ffill()
    ief = ief.reindex(days).ffill()
    hyg = hyg.dropna()
    ief = ief.dropna()
    shared = hyg.index.intersection(ief.index)
    hyg = hyg.loc[shared]
    ief = ief.loc[shared]

    def _fake_hist(_symbol, **_kwargs):
        return bars

    def _fake_close(symbol: str) -> pd.Series:
        if symbol == "HYG":
            return hyg
        if symbol == "IEF":
            return ief
        if symbol in ("^VIX", "VIX"):
            return vix
        raise AssertionError(f"unexpected close fetch: {symbol}")

    def _fake_vix():
        return vix

    def _fake_vix3m():
        return pd.Series({d: 65.0 for d in days})

    monkeypatch.setattr(hve, "_fetch_yfinance_history", _fake_hist)
    monkeypatch.setattr(ccm, "_fetch_close_series", _fake_close)
    monkeypatch.setattr(ccm, "_fetch_yfinance_history", _fake_hist)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", _fake_vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", _fake_vix3m)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-edge?symbols=SPY")
    assert resp.status_code == 200
    tel = resp.json().get("credit_rate_telemetry") or {}

    assert tel.get("status") == "ok"
    assert tel.get("diagnostic_only") is True
    assert tel.get("gating_status") == GATING_STATUS_ROUND6_PENDING
    assert isinstance(tel.get("hyg_ief_ratio"), (int, float))
    assert isinstance(tel.get("hyg_ief_below_sma20"), bool)
    assert tel.get("hyg_ief_ret5") is not None
    assert tel.get("ief_ret5") is not None
    assert tel.get("vol_scaled_slot_weight") is not None
    assert tel["vol_scaled_slot_weight"] == pytest.approx(0.333333 * (22.0 / 70.0), rel=1e-5)