"""
Wave 16 — end-to-end production replay on real historical crisis OHLCV (zero synthetic).

Fixture: tests/fixtures/real_historical_crisis_ohlcv.json
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd
import pytest

from backend.app.signals import high_vix_regime_engine as hve
from backend.app.signals.credit_cascade_monitor import (
    ROUND6_C059_RATE20_FLOOR,
    compute_credit_cascade_telemetry,
)
from live_monitoring.core.risk_manager import RiskLimits, RiskManager

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "real_historical_crisis_ohlcv.json"


def _load_fixture() -> dict:
    with FIXTURE_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def _crisis_data(
    window_id: str,
    as_of_day: str,
) -> Tuple[Dict[str, pd.DataFrame], pd.Series, pd.Series]:
    """Point-in-time OHLCV + VIX/VIX3M series from committed real bars (no synthetic)."""
    root = _load_fixture()
    series = root["windows"][window_id]["series"]
    data: Dict[str, pd.DataFrame] = {}
    for sym, bars in series.items():
        rows = [b for b in bars if b["day"] <= as_of_day]
        if not rows:
            raise ValueError(f"{window_id}/{sym}: no rows on or before {as_of_day}")
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["day"])
        df = df.set_index("date")[["open", "high", "low", "close", "volume"]]
        data[sym] = df

    def _close_series(sym: str) -> pd.Series:
        idx = [i.strftime("%Y-%m-%d") for i in data[sym].index]
        return pd.Series(data[sym]["close"].astype(float).values, index=idx)

    return data, _close_series("VIX"), _close_series("VIX3M")


def _regime_context(tel: dict) -> dict:
    return {"credit_rate_telemetry": tel}


class TestCOVID2020RealCreditCascade:
    """COVID crash — C059 blocks equity dip-buys; CRASH_SHORT_VETO on panic shorts."""

    @pytest.mark.parametrize("as_of_day", ["2020-03-16", "2020-03-20"])
    def test_credit_telemetry_march_2020(self, as_of_day: str) -> None:
        data, vix, _vix3m = _crisis_data("COVID_2020", as_of_day)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of_day,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )

        assert tel["status"] == "ok"
        assert tel["hyg_ief_ret20"] < -0.02
        assert tel["c059_credit20_pass"] is False
        assert tel["c059_macro_gate_pass"] is False

        if as_of_day == "2020-03-16":
            assert tel["vix"] == pytest.approx(82.69, rel=1e-4)
            assert tel["inverse_vix_scale"] == pytest.approx(22.0 / 82.69, rel=1e-3)

    def test_blocks_spy_long_and_allows_tlt_defensive_on_2020_03_16(self) -> None:
        as_of = "2020-03-16"
        data, vix, vix3m = _crisis_data("COVID_2020", as_of)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )
        ctx = _regime_context(tel)

        vet = hve.vet_proposed_trade(
            "SPY",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is False
        assert vet.get("veto_reason") == hve.C059_MACRO_CASCADE_VETO_TYPE
        assert vet["sizing"]["recommended_size"] == 0.0

        rm = RiskManager(limits=RiskLimits(enforce_c059_macro_gate=True), initial_capital=100_000.0)
        can_open, reason = rm.can_open_position(
            "SPY", 0.02, direction="LONG", regime_context=ctx
        )
        assert can_open is False
        assert hve.C059_MACRO_CASCADE_VETO_TYPE in reason

        tlt_vet = hve.vet_proposed_trade(
            "TLT",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
            credit_telemetry=tel,
        )
        assert tlt_vet.get("veto_reason") != hve.C059_MACRO_CASCADE_VETO_TYPE

        can_tlt, tlt_reason = rm.can_open_position(
            "TLT", 0.02, direction="LONG", regime_context=ctx
        )
        assert can_tlt is True
        assert tlt_reason == "OK"

    def test_crash_short_veto_on_spy_short_2020_03_16(self) -> None:
        data, vix, vix3m = _crisis_data("COVID_2020", "2020-03-16")
        vet = hve.vet_proposed_trade(
            "SPY",
            "SHORT",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is False
        assert vet["veto"]["veto_type"] == "CRASH_SHORT_VETO"


class TestRATES2022RealTreasuryShock:
    """2022 rate shock — IEF 20d breaches -3%; QQQ knife-catch blocked under C059."""

    @pytest.mark.parametrize("as_of_day", ["2022-06-13", "2022-06-14"])
    def test_ief_ret20_rate_floor_on_june_cpi_shock(self, as_of_day: str) -> None:
        data, vix, _ = _crisis_data("RATES_2022", as_of_day)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of_day,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )
        assert tel["ief_ret20"] < ROUND6_C059_RATE20_FLOOR
        assert tel["c059_rate20_pass"] is False
        assert tel["c059_macro_gate_pass"] is False

    def test_vet_blocks_qqq_long_on_2022_06_13(self) -> None:
        data, vix, vix3m = _crisis_data("RATES_2022", "2022-06-13")
        vet = hve.vet_proposed_trade(
            "QQQ",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is False
        assert vet.get("veto_reason") == hve.C059_MACRO_CASCADE_VETO_TYPE


class TestGFC2008LehmanRip:
    """GFC — H2 short rip veto on VIX>50 up days; SPY beta60 vs post-cut leakage."""

    def test_h2_short_rip_veto_on_spy_short_2008_10_13(self) -> None:
        data, vix, vix3m = _crisis_data("GFC_2008", "2008-10-13")
        vet = hve.vet_proposed_trade(
            "SPY",
            "SHORT",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is False
        assert vet["veto"]["veto_type"] == "H2_SHORT_RIP_KILLED_ROUND4"

        feats = hve.compute_point_in_time_features(data["SPY"], vix, vix3m)
        assert (feats.get("vix") or 0) > 50
        assert feats["ret1"] >= hve.H2_SHORT_RIP_RET1_THRESHOLD

    @pytest.mark.parametrize("symbol", ["QQQ", "IWM", "XLF", "SMH"])
    def test_point_in_time_spy_beta60_2008_10_15(self, symbol: str) -> None:
        as_of = "2008-10-15"
        data, _, _ = _crisis_data("GFC_2008", as_of)
        spy = hve._closes_by_trading_day(data["SPY"])
        asset = hve._closes_by_trading_day(data[symbol])

        beta = hve.compute_point_in_time_spy_beta60(asset, spy, as_of_day=as_of)
        assert beta is not None
        assert 0.50 <= beta <= 1.50

        aligned = pd.concat([asset, spy], axis=1, join="inner")
        aligned.columns = ["asset", "spy"]
        aligned = aligned[aligned.index <= as_of]
        rets = aligned.astype(float).pct_change().dropna().tail(60)
        r_a = rets["asset"].values
        r_s = rets["spy"].values
        var_s = float(np.var(r_s, ddof=1))
        cov = float(np.cov(r_a, r_s, ddof=1)[0, 1])
        assert beta == pytest.approx(cov / var_s, abs=1e-9)

        # No leakage: future bars after as_of must not change beta.
        data_full, _, _ = _crisis_data("GFC_2008", "2008-11-28")
        asset_full = hve._closes_by_trading_day(data_full[symbol])
        beta_leaky = hve.compute_point_in_time_spy_beta60(asset_full, spy, as_of_day=as_of)
        assert beta_leaky == pytest.approx(beta, abs=1e-9)


class TestYENCarry2024VIXBackwardation:
    """Yen carry unwind — frozen C059 blocks ratio stress; gate opens after stabilization."""

    def test_2024_08_05_flight_to_safety_blocks_c059_long(self) -> None:
        as_of = "2024-08-05"
        data, vix, vix3m = _crisis_data("YEN_CARRY_2024", as_of)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )

        assert tel["ief_ret20"] == pytest.approx(0.03811444951693388, rel=1e-5)
        assert tel["hyg_ief_ret20"] == pytest.approx(-0.03907942210365556, abs=1e-5)
        assert tel["c059_credit20_pass"] is False
        assert tel["c059_rate20_pass"] is True
        assert tel["c059_macro_gate_pass"] is False

        feats = hve.compute_point_in_time_features(data["QQQ"], vix, vix3m)
        assert feats["vix_backwardation"] is True
        for sym in ("SPY", "QQQ", "SMH"):
            f = hve.compute_point_in_time_features(data[sym], vix, vix3m)
            assert f["ret1"] <= -0.015

        vet_c059 = hve.vet_proposed_trade(
            "QQQ",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet_c059["approved"] is False
        assert vet_c059.get("veto_reason") == hve.C059_MACRO_CASCADE_VETO_TYPE

        vet_raw = hve.vet_proposed_trade(
            "QQQ",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=False,
        )
        assert vet_raw["approved"] is True

        smh_feats = hve.compute_point_in_time_features(data["SMH"], vix, vix3m)
        smh_eval = hve.evaluate_symbol_signals("SMH", smh_feats)
        assert any(
            s.get("signal_type") == "H1_CAPITULATION_LONG_1D" and s.get("action") == "LONG"
            for s in smh_eval.get("signals") or []
        )
        assert smh_feats["vix_backwardation"] is True

    def test_2024_08_08_macro_gate_reopens(self) -> None:
        as_of = "2024-08-08"
        data, vix, vix3m = _crisis_data("YEN_CARRY_2024", as_of)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )

        assert float(vix.loc[as_of]) == pytest.approx(23.79, rel=1e-4)
        assert tel["hyg_ief_ret20"] == pytest.approx(-0.01325817081004188, abs=1e-5)
        assert tel["ief_ret20"] == pytest.approx(0.016042216358838957, abs=1e-5)
        assert tel["c059_credit20_pass"] is True
        assert tel["c059_rate20_pass"] is True
        assert tel["c059_macro_gate_pass"] is True

        vet = hve.vet_proposed_trade(
            "QQQ",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is True


class TestPostPanicStabilizationApprovesLong:
    """Post-cascade stabilization windows: macro gate open + gated LONG + hedge ticket."""

    def test_post_panic_stabilization_approves_long_and_hedge_ticket_2020_04_21(self) -> None:
        as_of = "2020-04-21"
        data, vix, vix3m = _crisis_data("COVID_2020", as_of)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )

        assert float(vix.loc[as_of]) == pytest.approx(45.41, rel=1e-4)
        assert float(vix3m.loc[as_of]) == pytest.approx(43.28, rel=1e-4)
        assert tel["hyg_ief_ret20"] == pytest.approx(0.12514312733523592, rel=1e-5)
        assert tel["ief_ret20"] == pytest.approx(0.015429282455412752, rel=1e-5)
        assert tel["c059_credit20_pass"] is True
        assert tel["c059_rate20_pass"] is True
        assert tel["c059_macro_gate_pass"] is True

        smh = hve.compute_point_in_time_features(data["SMH"], vix, vix3m)
        qqq = hve.compute_point_in_time_features(data["QQQ"], vix, vix3m)
        assert smh["ret1"] <= -0.015
        assert qqq["ret1"] <= -0.015
        assert smh["vix_backwardation"] is True
        assert qqq["vix_backwardation"] is True

        for symbol in ("SMH", "QQQ"):
            vet = hve.vet_proposed_trade(
                symbol,
                "LONG",
                kill_count=0,
                data_override=data,
                vix_override=vix,
                vix3m_override=vix3m,
                enforce_c059_gate=True,
            )
            assert vet["approved"] is True
            assert vet["sizing"]["recommended_size"] > 0
            ticket = vet.get("spy_hedge_ticket") or {}
            assert ticket.get("eligible") is True
            beta = ticket.get("spy_beta_60d")
            assert beta is not None
            if symbol == "SMH":
                assert beta > 1.0
            else:
                assert beta == pytest.approx(0.973, abs=1e-3)

    def test_rates_2022_04_26_pre_june_cascade_allows_spy_long(self) -> None:
        as_of = "2022-04-26"
        data, vix, vix3m = _crisis_data("RATES_2022", as_of)
        tel = compute_credit_cascade_telemetry(
            as_of_day=as_of,
            hyg_override=data["HYG"],
            ief_override=data["IEF"],
            vix_override=vix,
            allow_network=False,
        )

        assert float(vix.loc[as_of]) == pytest.approx(33.52, rel=1e-4)
        assert float(vix3m.loc[as_of]) == pytest.approx(33.14, rel=1e-4)
        assert tel["hyg_ief_ret20"] == pytest.approx(-0.008159200821321932, abs=1e-5)
        assert tel["ief_ret20"] == pytest.approx(-0.020974416854777966, abs=1e-5)
        assert tel["c059_credit20_pass"] is True
        assert tel["c059_rate20_pass"] is True
        assert tel["c059_macro_gate_pass"] is True

        spy_feats = hve.compute_point_in_time_features(data["SPY"], vix, vix3m)
        assert spy_feats["ret1"] <= -0.015
        assert spy_feats["vix_backwardation"] is True

        vet = hve.vet_proposed_trade(
            "SPY",
            "LONG",
            kill_count=0,
            data_override=data,
            vix_override=vix,
            vix3m_override=vix3m,
            enforce_c059_gate=True,
        )
        assert vet["approved"] is True
        assert vet["sizing"]["recommended_size"] > 0
        c059_spy = vet["c059_strict_eligibility"]
        assert c059_spy["gap_gte_neg_1_0pct"] is True
        assert c059_spy["strict_c059_eligible"] is True
        sig_types = {s["signal_type"] for s in (vet["active_signals"] or [])}
        assert "C059_POST_PANIC_FIRST_UP_MOO" in sig_types

    def test_c059_signal_gap_filter_distinguishes_2020_04_21_gapdown_from_2022_04_26_orderly_selloff(
        self,
    ) -> None:
        # Real 2020-04-21 SMH opened -1.70% below prior close (< -1.0% C059 gap floor):
        # Round-4 H1/H3 fire and macro credit/rate pass, but strict 5-gate C059 is False.
        data_2020, vix_2020, vix3m_2020 = _crisis_data("COVID_2020", "2020-04-21")
        vet_smh = hve.vet_proposed_trade(
            "SMH",
            "LONG",
            kill_count=0,
            data_override=data_2020,
            vix_override=vix_2020,
            vix3m_override=vix3m_2020,
            enforce_c059_gate=True,
        )
        elig_smh = vet_smh["c059_strict_eligibility"]
        assert elig_smh["vix_gt_22"] is True
        assert elig_smh["ret1_lte_neg_1_5pct"] is True
        assert elig_smh["credit20_gte_neg_2_0pct"] is True
        assert elig_smh["rate20_gte_neg_3_0pct"] is True
        assert elig_smh["gap_gte_neg_1_0pct"] is False
        assert elig_smh["strict_c059_eligible"] is False
        assert "C059_SIGNAL_GAP_LT_NEG_1_0PCT" in elig_smh["disqualifiers"]
        sig_types_smh = {s["signal_type"] for s in (vet_smh["active_signals"] or [])}
        assert "H1_CAPITULATION_LONG_1D" in sig_types_smh
        assert "C059_POST_PANIC_FIRST_UP_MOO" not in sig_types_smh