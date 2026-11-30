"""High-VIX regime engine + oracle route tests (no skipped cases)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.signals import high_vix_regime_engine as hve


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


def test_classify_regime_buckets():
    assert hve.classify_regime(12) == "LOW"
    assert hve.classify_regime(18) == "MID"
    assert hve.classify_regime(25) == "HIGH"


def test_triple_kill_forces_no_trade_and_zero_size():
    sizing = hve.apply_triple_kill_sizing(3, base_size=0.5)
    assert sizing["triple_kill"] is True
    assert sizing["no_trade"] is True
    assert sizing["recommended_size"] == 0.0


def test_two_kills_still_allows_floor_not_triple_kill():
    sizing = hve.apply_triple_kill_sizing(2, base_size=0.5)
    assert sizing["triple_kill"] is False
    assert sizing["no_trade"] is False
    assert sizing["recommended_size"] == pytest.approx(0.5 / 3.0, rel=1e-4)


def test_default_symbols_round4_universe():
    assert len(hve.DEFAULT_SYMBOLS) == 8
    assert hve.DEFAULT_SYMBOLS == (
        "SPY", "QQQ", "IWM", "DIA", "SMH", "XLF", "XLE", "TLT",
    )


def test_round5_all16_symbols_and_resolve():
    syms, label = hve.resolve_regime_edge_symbols(universe="all16")
    assert label == "all16"
    assert syms == list(hve.ROUND5_ALL_16_SYMBOLS)
    core, core_label = hve.resolve_regime_edge_symbols()
    assert core_label == "core8"
    assert core == list(hve.DEFAULT_SYMBOLS)


def test_resolve_regime_universe_round7_counts_and_no_dupes():
    cases = (
        ("core8", 8, hve.DEFAULT_SYMBOLS),
        ("all16", 16, hve.ROUND5_ALL_16_SYMBOLS),
        ("untouched12", 12, hve.ROUND7_UNTOUCHED_12_SYMBOLS),
        ("all28", 28, hve.ROUND7_ALL_28_SYMBOLS),
    )
    for uni, n, expected in cases:
        syms, label = hve.resolve_regime_universe(universe=uni)
        assert label == uni
        assert len(syms) == n
        assert syms == list(expected)
        assert len(syms) == len(set(syms))


def _synthetic_close_series(
    n: int, scale: float = 1.0, shock_idx: Optional[int] = None
) -> pd.Series:
    dates = pd.date_range("2024-01-02", periods=n, freq="B")
    closes = np.linspace(100.0, 120.0, n) * scale
    if shock_idx is not None:
        closes[shock_idx] = closes[shock_idx] * 1.25
    keys = [d.strftime("%Y-%m-%d") for d in dates]
    return pd.Series(closes, index=keys)


def test_compute_point_in_time_spy_beta60_ols_clip_and_spy_unit():
    spy = _synthetic_close_series(80)
    spy_rets = spy.pct_change().fillna(0.0)
    # Asset returns scaled 1.5× vs SPY (price level alone does not change beta).
    asset = (1.0 + 1.5 * spy_rets).cumprod() * spy.iloc[0]
    asset.index = spy.index
    beta = hve.compute_point_in_time_spy_beta60(asset, spy)
    assert beta == pytest.approx(1.5, rel=1e-3)
    assert beta is not None
    assert 0.50 <= beta <= 1.50
    assert hve.compute_point_in_time_spy_beta60(spy, spy) == pytest.approx(1.0, rel=1e-6)


def test_compute_point_in_time_spy_beta60_insufficient_returns():
    spy = _synthetic_close_series(40)
    asset = _synthetic_close_series(40)
    assert hve.compute_point_in_time_spy_beta60(asset, spy) is None


def test_compute_point_in_time_spy_beta60_as_of_day_no_future_leakage():
    n = 100
    spy = _synthetic_close_series(n)
    asset = _synthetic_close_series(n)
    cut = spy.index[70]  # 71 sessions ≤ cut → enough for 60 return obs
    future_idx = 85
    spy_leaky = spy.copy()
    asset_leaky = asset.copy()
    # Future-only SPY shock: excluded by as_of_day, but affects full-window beta.
    spy_leaky.iloc[future_idx] = spy_leaky.iloc[future_idx] * 0.40
    beta_cut = hve.compute_point_in_time_spy_beta60(asset_leaky, spy_leaky, as_of_day=cut)
    beta_full = hve.compute_point_in_time_spy_beta60(asset_leaky, spy_leaky, as_of_day=None)
    assert beta_cut == pytest.approx(1.0, rel=1e-4)
    assert beta_full is not None
    assert beta_full != pytest.approx(beta_cut, rel=1e-4)


def test_untouched12_data_override_without_spy_never_calls_network(monkeypatch):
    from backend.app.signals import credit_cascade_monitor as ccm

    bars = _synthetic_bars(n=80)
    vix = _vix_series_for_dates(bars, 25.0)
    syms = list(hve.ROUND7_UNTOUCHED_12_SYMBOLS)
    data = {sym: bars.copy() for sym in syms}

    def _forbidden(sym, period="6mo"):
        raise AssertionError("network forbidden")

    monkeypatch.setattr(hve, "_fetch_yfinance_history", _forbidden)
    monkeypatch.setattr(
        ccm,
        "compute_credit_cascade_telemetry",
        lambda **kwargs: {"gating_status": "TEST_STUB"},
    )

    out = hve.compute_live_regime_edge(
        symbols=syms,
        data_override=data,
        vix_override=vix,
    )
    assert len(out["per_symbol"]) == 12
    assert all(r.get("spy_beta_60d") is None for r in out["per_symbol"])


def test_core8_live_fetches_spy_only_once(monkeypatch):
    from backend.app.signals import credit_cascade_monitor as ccm

    bars = _synthetic_bars(n=80)
    vix = _vix_series_for_dates(bars, 25.0)
    spy_fetch_calls: list[str] = []

    def _fake_fetch(sym, period="6mo"):
        if sym == "SPY":
            spy_fetch_calls.append(sym)
        return bars.copy()

    monkeypatch.setattr(hve, "_fetch_yfinance_history", _fake_fetch)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: None)
    monkeypatch.setattr(
        ccm,
        "compute_credit_cascade_telemetry",
        lambda **kwargs: {"gating_status": "TEST_STUB"},
    )

    hve.compute_live_regime_edge(symbols=list(hve.DEFAULT_SYMBOLS))
    assert spy_fetch_calls.count("SPY") == 1


def test_evaluate_regime_edge_attaches_beta_with_data_override(monkeypatch):
    from backend.app.signals import credit_cascade_monitor as ccm

    bars = _synthetic_bars(n=80)
    spy_bars = bars.copy()
    spy_bars["close"] = spy_bars["close"] * 0.98
    vix = _vix_series_for_dates(bars, 25.0)
    data = {"SPY": spy_bars, "IGV": bars}

    monkeypatch.setattr(
        ccm,
        "compute_credit_cascade_telemetry",
        lambda **kwargs: {"gating_status": "TEST_STUB"},
    )

    out = hve.compute_live_regime_edge(
        symbols=["IGV"],
        data_override=data,
        vix_override=vix,
    )
    row = out["per_symbol"][0]
    assert row.get("spy_beta_60d") == pytest.approx(1.0, rel=1e-3)
    assert row.get("spy_hedge_notional_per_1k") == pytest.approx(1000.0, rel=1e-3)
    assert out["spy_hedge_sizing_telemetry"] == hve.ROUND7_SPY_HEDGE_SIZING_TELEMETRY


def test_regime_edge_universe_round7_http_with_data_override(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod
    from backend.app.signals import credit_cascade_monitor as ccm

    bars = _synthetic_bars(n=80)
    spy_bars = bars.copy()
    vix = _vix_series_for_dates(bars, 25.0)

    def _fake_fetch(sym, period="6mo"):
        return spy_bars if sym == "SPY" else bars

    monkeypatch.setattr(hve, "_fetch_yfinance_history", _fake_fetch)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: None)
    monkeypatch.setattr(
        ccm,
        "compute_credit_cascade_telemetry",
        lambda **kwargs: {"gating_status": "TEST_STUB"},
    )

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)

    resp12 = client.get("/api/v1/oracle/regime-edge?universe=untouched12")
    assert resp12.status_code == 200
    body12 = resp12.json()
    assert body12.get("universe") == "untouched12"
    assert len(body12.get("symbols") or []) == 12
    assert body12.get("spy_hedge_sizing_telemetry") == hve.ROUND7_SPY_HEDGE_SIZING_TELEMETRY
    assert any(
        isinstance(r.get("spy_beta_60d"), (int, float))
        for r in (body12.get("per_symbol") or [])
    )

    resp28 = client.get("/api/v1/oracle/regime-edge?universe=all28")
    assert resp28.status_code == 200
    body28 = resp28.json()
    assert body28.get("universe") == "all28"
    assert len(body28.get("symbols") or []) == 28


def test_load_regime_portfolio_includes_round5_holdout_audit():
    payload = hve.load_regime_portfolio_payload()
    audit = payload.get("round5_holdout_audit") or {}
    assert audit.get("overall_verdict") == hve.ROUND5_OVERALL_VERDICT
    assert len(audit.get("primary_scores") or []) == 6
    new_recent = audit["key_unified_books"]["NEW_RECENT"]["unified_bil_1x"]
    assert new_recent["cagr_pct"] == pytest.approx(11.204671934545729, rel=1e-4)


def test_regime_edge_universe_all16_http(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod

    captured: dict = {}

    def _fake_edge(symbols=None, **kwargs):
        captured["symbols"] = symbols
        return {"symbols": symbols, "universe": "all16", "per_symbol": []}

    monkeypatch.setattr(hve, "evaluate_regime_edge", _fake_edge)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-edge?universe=all16")
    assert resp.status_code == 200
    assert captured["symbols"] == list(hve.ROUND5_ALL_16_SYMBOLS)


def test_regime_portfolio_http_round5_holdout():
    from backend.app.api.v1 import oracle as oracle_mod

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-portfolio")
    assert resp.status_code == 200
    audit = resp.json().get("round5_holdout_audit") or {}
    assert audit.get("lock_sha256", "").startswith("a0e2d5fa")
    all_crisis = audit["key_unified_books"]["ALL_CRISIS"]["unified_bil_1x"]
    assert all_crisis["max_dd_pct"] == pytest.approx(-27.954225849790248, rel=1e-4)


def test_vix_term_ratio_and_backwardation():
    bars = _synthetic_bars()
    days = [d.strftime("%Y-%m-%d") for d in bars.index]
    vix = pd.Series({d: 25.0 for d in days})
    vix3m = pd.Series({d: 22.0 for d in days})
    feats = hve.compute_point_in_time_features(bars, vix, vix3m)
    assert feats["vix_term_ratio"] == pytest.approx(25.0 / 22.0, rel=1e-6)
    assert feats["vix_backwardation"] is True


def test_capitulation_requires_backwardation_when_vix3m_present():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    days = [d.strftime("%Y-%m-%d") for d in bars.index]
    vix = pd.Series({d: 25.0 for d in days})
    vix3m_contango = pd.Series({d: 26.0 for d in days})
    feats = hve.compute_point_in_time_features(bars, vix, vix3m_contango)
    out = hve.evaluate_symbol_signals("SPY", feats)
    assert not any(s["signal_type"] == "H1_CAPITULATION_LONG_1D" for s in out["signals"])

    vix3m_back = pd.Series({d: 22.0 for d in days})
    feats2 = hve.compute_point_in_time_features(bars, vix, vix3m_back)
    out2 = hve.evaluate_symbol_signals("SPY", feats2)
    cap = next(s for s in out2["signals"] if s["signal_type"] == "H1_CAPITULATION_LONG_1D")
    assert cap["action"] == "LONG"
    assert cap["empirical_card_1d"]["hypothesis"] == hve.ROUND4_H1_HYPOTHESIS


def test_capitulation_snapback_long_fail_closed_without_vix3m():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    vix = _vix_series_for_dates(bars, 25.0)
    feats = hve.compute_point_in_time_features(bars, vix)
    assert feats["vix3m"] is None

    out = hve.evaluate_symbol_signals("SPY", feats)
    assert not any(s["signal_type"] == "H1_CAPITULATION_LONG_1D" for s in out["signals"])
    cap = next(s for s in out["signals"] if s["signal_type"] == "CAPITULATION_SNAPBACK_LONG")
    assert cap["empirical_card_1d"]["candidate"] == hve.CAPITULATION_CANDIDATE
    assert cap.get("backwardation_unverified") is True


def test_contango_suppresses_capitulation_long():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    days = [d.strftime("%Y-%m-%d") for d in bars.index]
    vix = pd.Series({d: 28.0 for d in days})
    vix3m = pd.Series({d: 32.0 for d in days})
    feats = hve.compute_point_in_time_features(bars, vix, vix3m)
    assert feats["vix_backwardation"] is False

    out = hve.evaluate_symbol_signals("SPY", feats)
    assert not any(
        s["signal_type"] in ("H1_CAPITULATION_LONG_1D", "CAPITULATION_SNAPBACK_LONG")
        for s in out["signals"]
    )


def test_h3_frozen_mean_reversion_long_on_large_down_move():
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.001)
    vix = _vix_series_for_dates(bars, 24.0)
    feats = hve.compute_point_in_time_features(bars, vix)
    assert feats["ret1"] <= hve.H3_MEANREV_RET1_LONG_THRESHOLD

    out = hve.evaluate_symbol_signals("QQQ", feats)
    mr = next(s for s in out["signals"] if s["signal_type"] == "H3_HighVIX_MeanRev_1d")
    assert mr["action"] == "LONG"
    assert mr["empirical_card_1d"]["p_holm"] == pytest.approx(0.07134832524984348, rel=1e-4)
    assert mr["empirical_card_1d"]["evidence_tier"] == hve.ROUND4_EVIDENCE_TIER_H3


def test_h2_short_rip_veto_registered_on_high_vix_up_rip():
    bars = _synthetic_bars(last_ret=0.02, penult_ret=0.005)
    vix = _vix_series_for_dates(bars, 24.0)
    feats = hve.compute_point_in_time_features(bars, vix)

    out = hve.evaluate_symbol_signals("QQQ", feats)
    assert not any(s.get("action") == "SHORT" for s in out["signals"])
    veto = next(v for v in out["vetoes"] if v["veto_type"] == "H2_SHORT_RIP_KILLED_ROUND4")
    assert veto["blocked_action"] == "SHORT"


def test_vet_proposed_short_blocked_on_h2_rip():
    bars = _synthetic_bars(last_ret=0.02, penult_ret=0.005)
    vix = _vix_series_for_dates(bars, 25.0)
    result = hve.vet_proposed_trade(
        "SPY",
        "SHORT",
        kill_count=0,
        data_override={"SPY": bars},
        vix_override=vix,
    )
    assert result["approved"] is False
    assert result["veto"]["veto_type"] == "H2_SHORT_RIP_KILLED_ROUND4"


def test_mid_vix_abstains_from_high_vix_signals():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 18.0)
    feats = hve.compute_point_in_time_features(bars, vix)
    assert feats["regime"] == "MID"
    out = hve.evaluate_symbol_signals("SPY", feats)
    assert out["signals"] == []
    assert "HIGH" in (out["abstain_reason"] or "")


def test_low_vix_abstains():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 12.0)
    feats = hve.compute_point_in_time_features(bars, vix)
    assert feats["regime"] == "LOW"
    out = hve.evaluate_symbol_signals("IWM", feats)
    assert out["signals"] == []


def test_crash_short_veto_blocks_short_in_downtrend_panic():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 20.0)
    feats = hve.compute_point_in_time_features(bars, vix)
    veto = hve.crash_short_veto(feats, "SHORT")
    assert veto is not None
    assert veto["veto_type"] == "CRASH_SHORT_VETO"
    assert veto["veto"] is True
    assert veto["round3_high_1d_stress_exp_pct"] == pytest.approx(-1.170133537935279, rel=1e-4)


def test_round3_card_has_validated_lead_tier():
    card = hve.round3_empirical_card(hve.CAPITULATION_CANDIDATE, "HIGH", "1d")
    assert card is not None
    assert card["evidence_tier"] == "VALIDATED_LEAD_OOS_PENDING"
    assert card["stress_exp_pct"] == pytest.approx(1.006133537935279, rel=1e-6)


def test_vet_proposed_trade_triple_kill_overrides_short_veto_path():
    bars = _synthetic_bars()
    vix = _vix_series_for_dates(bars, 20.0)
    data = {"SPY": bars}
    result = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=3,
        data_override=data,
        vix_override=vix,
    )
    assert result["approved"] is False
    assert result["sizing"]["recommended_size"] == 0.0
    assert result["sizing"]["no_trade"] is True


def test_regime_edge_http_200(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod

    def _fake_edge(**_kwargs):
        return {"evaluated_at_utc": "2025-01-01T00:00:00+00:00", "per_symbol": []}

    monkeypatch.setattr(hve, "evaluate_regime_edge", _fake_edge)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-edge?symbols=SPY")
    assert resp.status_code == 200
    assert "per_symbol" in resp.json()


def test_coerce_round3_feature_returns_percent_to_decimal():
    raw = {"ret1": -2.66, "ret5": -3.97}
    out = hve.coerce_round3_feature_returns(raw)
    assert out["ret1"] == pytest.approx(-0.0266, rel=1e-4)
    assert out["ret5"] == pytest.approx(-0.0397, rel=1e-4)


def test_regime_portfolio_http_200_round4_h3_metrics():
    from backend.app.api.v1 import oracle as oracle_mod

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-portfolio")
    assert resp.status_code == 200
    body = resp.json()
    h3_primary = next(
        p for p in body["primary_scores"] if p["hypothesis"] == "H3_HighVIX_MeanRev_1d"
    )
    assert h3_primary["p_holm"] == pytest.approx(0.07134832524984348, rel=1e-4)
    h3_bil = next(
        p
        for p in body["portfolio_scores"]
        if p["hypothesis"] == "H3_HighVIX_MeanRev_1d"
        and p["cash_mode"] == "BIL"
        and p["cost_multiple"] == 1
    )
    assert h3_bil["sharpe"] == pytest.approx(1.2810882963792543, rel=1e-4)
    assert h3_bil["max_dd_pct"] == pytest.approx(-6.778625968782192, rel=1e-3)
    assert body.get("freeze_sha256", "").startswith("6f1bfaf")


def test_round3_clean_setups_replay_capitulation_and_mean_reversion():
    path = Path(__file__).resolve().parents[1] / "artifacts" / "round3_high_vix_clean_setups.json"
    assert path.is_file(), "round3_high_vix_clean_setups.json missing"
    data = json.loads(path.read_text())
    setups = data.get("setups") or []

    cap_rows = [
        s
        for s in setups
        if s.get("candidate") == "B_matched_long_control" and s.get("horizon") == "1d"
    ]
    mr_rows = [
        s
        for s in setups
        if s.get("candidate") == "A_mean_reversion_proxy" and s.get("horizon") == "1d"
    ]
    assert len(cap_rows) >= 25
    assert len(mr_rows) >= 25

    cap_hits = 0
    for row in cap_rows:
        feats = hve.coerce_round3_feature_returns(row["point_in_time_features"])
        out = hve.evaluate_symbol_signals(row.get("symbol", "SPY"), feats)
        sig = next(
            (
                s
                for s in out["signals"]
                if s["signal_type"]
                in ("H1_CAPITULATION_LONG_1D", "CAPITULATION_SNAPBACK_LONG")
            ),
            None,
        )
        if sig and sig["action"] == "LONG":
            cap_hits += 1
    assert cap_hits >= 25

    mr_hits = 0
    for row in mr_rows:
        feats = hve.coerce_round3_feature_returns(row["point_in_time_features"])
        out = hve.evaluate_symbol_signals(row.get("symbol", "SPY"), feats)
        proposed = (row.get("proposed_direction") or "").upper()
        sig = next(
            (
                s
                for s in out["signals"]
                if s["signal_type"] == "H3_HighVIX_MeanRev_1d" and s["action"] == proposed
            ),
            None,
        )
        if sig:
            mr_hits += 1
    assert mr_hits >= 25


def test_oracle_analyze_h2_veto_downgrades_short(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod

    bars = _synthetic_bars(last_ret=0.02, penult_ret=0.005)
    vix = _vix_series_for_dates(bars, 25.0)

    monkeypatch.setattr(hve, "_fetch_yfinance_history", lambda _sym, period="6mo": bars)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: None)

    def _fake_decide(*_a, **_k):
        return {
            "action": "SHORT",
            "sentence": "test short rip",
            "confidence": 0.7,
            "model": "test",
            "tier": "decision",
        }

    monkeypatch.setattr(oracle_mod, "decide_buy_sell", _fake_decide)
    monkeypatch.setattr(oracle_mod, "provider_configured", lambda _p: True)
    monkeypatch.setattr(oracle_mod, "active_provider", lambda _p=None: "gemini")

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.post(
        "/api/v1/oracle/analyze",
        json={"symbol": "SPY", "kill_chain_snapshot": None, "provider": "gemini"},
        params={"provider": "gemini"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["action"] == "WATCH"
    assert body["vetoed_original_action"] == "SHORT"
    assert body["regime_gate"]["veto"]["veto_type"] == "H2_SHORT_RIP_KILLED_ROUND4"


def test_oracle_analyze_attaches_regime_gate(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod

    def _fake_decide(*_a, **_k):
        return {
            "action": "SHORT",
            "sentence": "test short",
            "confidence": 0.7,
            "model": "test",
            "tier": "decision",
        }

    def _fake_vet(**_kwargs):
        return {
            "approved": False,
            "veto": {"veto_type": "CRASH_SHORT_VETO", "veto": True},
            "sizing": {"triple_kill": False, "no_trade": False, "recommended_size": 0.25},
            "active_signals": [],
            "evidence_tier": "VALIDATED_LEAD_OOS_PENDING",
        }

    monkeypatch.setattr(oracle_mod, "decide_buy_sell", _fake_decide)
    monkeypatch.setattr(hve, "vet_proposed_trade", _fake_vet)
    monkeypatch.setattr(oracle_mod, "provider_configured", lambda _p: True)
    monkeypatch.setattr(oracle_mod, "active_provider", lambda _p=None: "gemini")

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.post(
        "/api/v1/oracle/analyze",
        json={"symbol": "SPY", "kill_chain_snapshot": None, "provider": "gemini"},
        params={"provider": "gemini"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["action"] == "WATCH"
    assert body["vetoed_original_action"] == "SHORT"
    assert "regime_gate" in body
    assert body["regime_gate"]["veto"]["veto_type"] == "CRASH_SHORT_VETO"


def test_regime_check_http_200(monkeypatch):
    from backend.app.api.v1 import oracle as oracle_mod

    def _fake_vet(**_kwargs):
        return {
            "symbol": "SPY",
            "approved": True,
            "sizing": {"no_trade": False, "recommended_size": 0.5},
        }

    monkeypatch.setattr(hve, "vet_proposed_trade", _fake_vet)

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.post(
        "/api/v1/oracle/regime-check",
        json={"symbol": "SPY", "proposed_action": "LONG", "kill_count": 0},
    )
    assert resp.status_code == 200
    assert resp.json()["approved"] is True


def test_regime_portfolio_gemini_overlay_audit_receipt():
    payload = hve.load_regime_portfolio_payload()
    audit = payload.get("gemini_overlay_audit") or {}
    assert audit.get("overall_verdict") == "OVERLAY_NO_INCREMENTAL_EDGE"
    assert audit.get("n_total_live_calls") == 536
    assert audit.get("leaked_prompts") == 0
    assert audit.get("gating_policy") == hve.GEMINI_GATING_POLICY
    tier1 = next((t for t in audit.get("tiers") or [] if t.get("tier") == "tier1_decision"), None)
    assert tier1 is not None
    assert tier1.get("passive_stress_exp_pct") == pytest.approx(0.7603354991697111, rel=1e-4)
    assert tier1.get("gemini_filtered_stress_exp_pct") == pytest.approx(-0.126827508396625, rel=1e-4)


def test_regime_portfolio_http_gemini_overlay_audit():
    from backend.app.api.v1 import oracle as oracle_mod

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-portfolio")
    assert resp.status_code == 200
    audit = resp.json().get("gemini_overlay_audit") or {}
    assert audit.get("overall_verdict") == "OVERLAY_NO_INCREMENTAL_EDGE"
    assert audit.get("n_total_live_calls") == 536


def _high_vix_capitulation_bars() -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    bars = _synthetic_bars(last_ret=-0.02, penult_ret=-0.01)
    vix = _vix_series_for_dates(bars, 28.0)
    vix3m = pd.Series({d: 24.0 for d in vix.index})
    return bars, vix, vix3m


def test_vet_spy_hedge_ticket_offline_data_override_no_network(monkeypatch):
    from backend.app.signals import credit_cascade_monitor as ccm

    bars, vix, vix3m = _high_vix_capitulation_bars()
    asset_bars = bars.copy()
    asset_closes = asset_bars["close"].astype(float)
    spy_rets = bars["close"].astype(float).pct_change().fillna(0.0)
    asset_bars["close"] = (1.0 + 1.25 * spy_rets).cumprod() * float(asset_closes.iloc[0])
    data = {"SPY": bars, "XBI": asset_bars}
    credit_ok = {
        "c059_credit20_pass": True,
        "c059_rate20_pass": True,
        "c059_macro_gate_pass": True,
        "gating_status": "TEST_STUB",
    }

    def _forbidden(*_a, **_k):
        raise AssertionError("network forbidden in offline vet")

    monkeypatch.setattr(hve, "_fetch_yfinance_history", _forbidden)
    monkeypatch.setattr(
        ccm,
        "compute_credit_cascade_telemetry",
        lambda **_k: (_ for _ in ()).throw(AssertionError("credit network forbidden")),
    )

    result = hve.vet_proposed_trade(
        "XBI",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
        vix3m_override=vix3m,
        credit_telemetry=credit_ok,
        enforce_c059_gate=False,
    )
    ticket = result["spy_hedge_ticket"]
    assert ticket["eligible"] is True
    beta = ticket["spy_beta_60d"]
    assert beta == pytest.approx(1.25, rel=0.02)
    assert ticket["hedge_notional_per_1k_long"] == pytest.approx(1000.0 * beta, rel=1e-3)
    assert ticket["recommended_spy_short_size"] == pytest.approx(
        result["sizing"]["recommended_size"] * beta,
        rel=1e-4,
    )
    assert ticket["telemetry_status"] == hve.ROUND7_SPY_HEDGE_SIZING_TELEMETRY


def test_vet_auto_credit_telemetry_when_enforce_and_no_override(monkeypatch):
    from backend.app.signals import credit_cascade_monitor as ccm

    bars, vix, vix3m = _high_vix_capitulation_bars()
    captured: dict = {}

    def _fake_credit(**kwargs):
        captured.update(kwargs)
        return {
            "c059_macro_gate_pass": True,
            "c059_credit20_pass": True,
            "c059_rate20_pass": True,
        }

    monkeypatch.setattr(hve, "_fetch_yfinance_history", lambda _s, period="6mo": bars)
    monkeypatch.setattr(hve, "_vix_series_from_fetch", lambda: vix)
    monkeypatch.setattr(hve, "_vix3m_series_from_fetch", lambda: vix3m)
    monkeypatch.setattr(ccm, "compute_credit_cascade_telemetry", _fake_credit)

    hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        enforce_c059_gate=True,
    )
    assert captured.get("allow_network") is True


def test_vet_gemini_sell_does_not_veto_approved_long(monkeypatch):
    bars, vix, vix3m = _high_vix_capitulation_bars()

    def _fake_gemini(_ctx, include):
        if not include:
            return None
        return {
            "configured": True,
            "advisory_only": True,
            "llm_action": "SELL",
            "model": "models/gemini-decision-1",
        }

    monkeypatch.setattr(hve, "optional_gemini_conviction", _fake_gemini)
    result = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override={"SPY": bars},
        vix_override=vix,
        vix3m_override=vix3m,
        include_gemini_decision=True,
    )
    assert result["approved"] is True
    assert result["veto"] is None
    assert result["gemini_conviction"]["advisory_only"] is True
    assert result["gemini_conviction"]["llm_action"] == "SELL"
    assert result["gemini_conviction"]["gating_policy"] == hve.GEMINI_GATING_POLICY
    assert result["gemini_conviction"]["may_alter_mechanical_gates"] is False


def test_vet_gemini_no_trade_does_not_veto_approved_long(monkeypatch):
    bars, vix, vix3m = _high_vix_capitulation_bars()

    def _fake_gemini(_ctx, include):
        if not include:
            return None
        return {"configured": True, "advisory_only": True, "llm_action": "NO_TRADE"}

    monkeypatch.setattr(hve, "optional_gemini_conviction", _fake_gemini)
    result = hve.vet_proposed_trade(
        "SPY",
        "LONG",
        kill_count=0,
        data_override={"SPY": bars},
        vix_override=vix,
        vix3m_override=vix3m,
        include_gemini_decision=True,
    )
    assert result["approved"] is True
    assert result["sizing"]["no_trade"] is False