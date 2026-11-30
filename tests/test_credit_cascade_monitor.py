"""Credit-cascade / inverse-VIX diagnostic telemetry (Wave 9)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.signals import high_vix_regime_engine as hve
from backend.app.signals.credit_cascade_monitor import (
    GATING_STATUS_ROUND6_SEALED,
    ROUND6_C059_CREDIT20_FLOOR,
    ROUND6_C059_RATE20_FLOOR,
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
    assert tel["gating_status"] == GATING_STATUS_ROUND6_SEALED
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
    assert tel["gating_status"] == GATING_STATUS_ROUND6_SEALED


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


def test_vet_c059_enforced_blocks_long_under_credit_stress():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 28.0)
    data = {"SPY": bars}
    credit_fail = {
        "c059_credit20_pass": False,
        "c059_rate20_pass": False,
        "c059_macro_gate_pass": False,
        "gating_status": GATING_STATUS_ROUND6_SEALED,
    }

    relaxed = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
        credit_telemetry=credit_fail,
        enforce_c059_gate=False,
    )
    blocked = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
        credit_telemetry=credit_fail,
        enforce_c059_gate=True,
    )

    assert relaxed.get("c059_macro_gate", {}).get("enforced") is False
    assert blocked.get("c059_macro_gate", {}).get("enforced") is True
    assert blocked["approved"] is False
    assert blocked["sizing"]["recommended_size"] == 0.0
    assert blocked.get("veto_reason") == hve.C059_MACRO_CASCADE_VETO_TYPE


def test_vet_c059_enforced_allows_tlt_defensive_long():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 28.0)
    data = {"TLT": bars, "SPY": bars}
    credit_fail = {
        "c059_credit20_pass": False,
        "c059_rate20_pass": False,
        "c059_macro_gate_pass": False,
    }

    result = hve.vet_proposed_trade(
        "TLT",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
        credit_telemetry=credit_fail,
        enforce_c059_gate=True,
    )
    assert result.get("veto_reason") != hve.C059_MACRO_CASCADE_VETO_TYPE


def test_c059_twenty_session_returns_and_boundary_pass():
    n = 25
    hyg = _credit_price_series("2022-01-03", n, 80.0, 0.0)
    hyg.iloc[-21:] = hyg.iloc[-22] * np.cumprod(1.0 + np.r_[0.0, np.full(20, -0.0005)])
    ief_rets = np.zeros(n)
    ief_rets[-20:] = -0.0015
    ief = _credit_price_series("2022-01-03", n, 105.0, ief_rets)

    tel = compute_credit_cascade_telemetry(
        as_of_day=hyg.index[-1],
        hyg_override=hyg,
        ief_override=ief,
        allow_network=False,
    )

    assert tel["status"] == "ok"
    assert tel["hyg_ief_ret20"] is not None
    assert tel["ief_ret20"] is not None
    assert tel["hyg_ief_ret20"] == pytest.approx(
        (hyg.iloc[-1] / ief.iloc[-1]) / (hyg.iloc[-21] / ief.iloc[-21]) - 1.0,
        rel=1e-9,
    )
    assert tel["c059_credit20_pass"] == (
        tel["hyg_ief_ret20"] >= ROUND6_C059_CREDIT20_FLOOR
        or (
            tel["hyg_ret20"] >= ROUND6_C059_CREDIT20_FLOOR
            and tel["ief_ret20"] >= 0.0
        )
    )
    assert tel["c059_rate20_pass"] == (tel["ief_ret20"] >= ROUND6_C059_RATE20_FLOOR)
    assert tel["c059_macro_gate_pass"] == (
        tel["c059_credit20_pass"] and tel["c059_rate20_pass"]
    )


def test_c059_credit20_floor_boundary_exact():
    n = 22
    ief = _credit_price_series("2024-01-02", n, 100.0, 0.0)
    hyg = _credit_price_series("2024-01-02", n, 98.0, 0.0)
    hyg.iloc[-1] = 96.04  # HYG/IEF 20d return exactly -2.0% at flat IEF=100

    tel = compute_credit_cascade_telemetry(
        as_of_day=hyg.index[-1],
        hyg_override=hyg,
        ief_override=ief,
        allow_network=False,
    )
    assert tel["hyg_ief_ret20"] == pytest.approx(ROUND6_C059_CREDIT20_FLOOR, abs=1e-6)
    assert tel["c059_credit20_pass"] is True


def test_c059_rate20_floor_veto_below_boundary():
    n = 22
    ief = _credit_price_series("2024-01-02", n, 100.0, 0.0)
    ief.iloc[-1] = ief.iloc[-21] * (1.0 + ROUND6_C059_RATE20_FLOOR - 0.001)
    hyg = _credit_price_series("2024-01-02", n, 100.0, 0.0)

    tel = compute_credit_cascade_telemetry(
        as_of_day=hyg.index[-1],
        hyg_override=hyg,
        ief_override=ief,
        allow_network=False,
    )
    assert tel["ief_ret20"] < ROUND6_C059_RATE20_FLOOR
    assert tel["c059_rate20_pass"] is False
    assert tel["c059_macro_gate_pass"] is False


def test_twenty_session_point_in_time_excludes_future_bars():
    n = 30
    hyg = _credit_price_series("2008-09-01", n, 100.0, 0.0)
    ief = _credit_price_series("2008-09-01", n, 90.0, 0.0)
    as_of = hyg.index[24]
    future_hyg = hyg.copy()
    future_hyg.iloc[-3:] = 10.0

    tel = compute_credit_cascade_telemetry(
        as_of_day=as_of,
        hyg_override=future_hyg,
        ief_override=ief,
        allow_network=False,
    )
    assert tel["status"] == "ok"
    assert tel["as_of_day"] == as_of
    ratio_asof = (hyg.loc[as_of] / ief.loc[as_of]) / (
        hyg.loc[hyg.index[hyg.index.get_loc(as_of) - 20]]
        / ief.loc[ief.index[ief.index.get_loc(as_of) - 20]]
    ) - 1.0
    assert tel["hyg_ief_ret20"] == pytest.approx(ratio_asof, rel=1e-9)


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
    assert tel.get("gating_status") == GATING_STATUS_ROUND6_SEALED
    assert isinstance(tel.get("hyg_ief_ratio"), (int, float))
    assert "hyg_ief_ret20" in tel
    assert "c059_macro_gate_pass" in tel
    assert isinstance(tel.get("hyg_ief_below_sma20"), bool)
    assert tel.get("hyg_ief_ret5") is not None
    assert tel.get("ief_ret5") is not None
    assert tel.get("vol_scaled_slot_weight") is not None
    assert tel["vol_scaled_slot_weight"] == pytest.approx(0.333333 * (22.0 / 70.0), rel=1e-5)


def _high_vix_capitulation_bars():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    vix = _vix_series_for_dates(bars, 28.0)
    vix3m = pd.Series({d: 24.0 for d in vix.index})
    return bars, vix, vix3m


def test_regime_check_http_enforce_c059_blocks_xbi_buy(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod
    from backend.app.signals import credit_cascade_monitor as ccm

    bars, vix, vix3m = _high_vix_capitulation_bars()
    credit_fail = {
        "status": "ok",
        "c059_credit20_pass": False,
        "c059_rate20_pass": False,
        "c059_macro_gate_pass": False,
        "gating_status": GATING_STATUS_ROUND6_SEALED,
    }

    monkeypatch.setattr(hve, "_fetch_yfinance_history", lambda _s, period="6mo": bars)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: vix3m)
    monkeypatch.setattr(ccm, "compute_credit_cascade_telemetry", lambda **_k: credit_fail)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)

    blocked = client.post(
        "/api/v1/oracle/regime-check",
        json={
            "symbol": "XBI",
            "proposed_action": "BUY",
            "kill_count": 0,
            "enforce_c059_gate": True,
        },
    )
    assert blocked.status_code == 200
    body = blocked.json()
    assert body["approved"] is False
    assert body["veto_reason"] == hve.C059_MACRO_CASCADE_VETO_TYPE
    assert body["sizing"]["recommended_size"] == 0.0
    assert body["c059_macro_gate"]["status"] == "C059_MACRO_CASCADE_VETO"
    assert body["c059_macro_gate"]["enforced"] is True

    relaxed = client.post(
        "/api/v1/oracle/regime-check",
        json={
            "symbol": "XBI",
            "proposed_action": "BUY",
            "kill_count": 0,
            "enforce_c059_gate": False,
        },
    )
    assert relaxed.status_code == 200
    relaxed_body = relaxed.json()
    assert relaxed_body["approved"] is True
    assert relaxed_body.get("veto") is None
    assert relaxed_body["c059_macro_gate"]["c059_macro_gate_pass"] is False
    assert relaxed_body["c059_macro_gate"]["enforced"] is False
    assert "credit_rate_telemetry" in relaxed_body


def _high_vix_capitulation_bars():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    vix = _vix_series_for_dates(bars, 28.0)
    vix3m = pd.Series({d: 24.0 for d in vix.index})
    return bars, vix, vix3m


def test_regime_check_http_enforce_c059_blocks_xbi_buy(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod
    from backend.app.signals import credit_cascade_monitor as ccm

    bars, vix, vix3m = _high_vix_capitulation_bars()
    credit_fail = {
        "status": "ok",
        "c059_credit20_pass": False,
        "c059_rate20_pass": False,
        "c059_macro_gate_pass": False,
        "gating_status": GATING_STATUS_ROUND6_SEALED,
    }

    monkeypatch.setattr(hve, "_fetch_yfinance_history", lambda _s, period="6mo": bars)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: vix3m)
    monkeypatch.setattr(ccm, "compute_credit_cascade_telemetry", lambda **_k: credit_fail)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)

    blocked = client.post(
        "/api/v1/oracle/regime-check",
        json={
            "symbol": "XBI",
            "proposed_action": "BUY",
            "kill_count": 0,
            "enforce_c059_gate": True,
        },
    )
    assert blocked.status_code == 200
    body = blocked.json()
    assert body["approved"] is False
    assert body["veto_reason"] == hve.C059_MACRO_CASCADE_VETO_TYPE
    assert body["sizing"]["recommended_size"] == 0.0
    assert body["c059_macro_gate"]["status"] == "C059_MACRO_CASCADE_VETO"
    assert body["c059_macro_gate"]["enforced"] is True

    relaxed = client.post(
        "/api/v1/oracle/regime-check",
        json={
            "symbol": "XBI",
            "proposed_action": "BUY",
            "kill_count": 0,
            "enforce_c059_gate": False,
        },
    )
    assert relaxed.status_code == 200
    relaxed_body = relaxed.json()
    assert relaxed_body["approved"] is True
    assert relaxed_body.get("veto") is None
    assert relaxed_body["c059_macro_gate"]["c059_macro_gate_pass"] is False
    assert relaxed_body["c059_macro_gate"]["enforced"] is False
    assert "credit_rate_telemetry" in relaxed_body