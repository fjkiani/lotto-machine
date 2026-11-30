"""Round-7 UNTOUCHED_12 artifact + regime-portfolio / vet hedge-ticket contract."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.signals import high_vix_regime_engine as hve

REPO = Path(__file__).resolve().parents[1]
ROUND7_PATH = REPO / "artifacts" / "round7_summary.json"
CRISIS_FIXTURE = REPO / "tests" / "fixtures" / "real_historical_crisis_ohlcv.json"
COVID_AS_OF = "2020-04-21"


def _load_round7() -> dict:
    assert ROUND7_PATH.is_file(), "artifacts/round7_summary.json missing"
    return json.loads(ROUND7_PATH.read_text(encoding="utf-8"))


def _crisis_data(
    window_id: str,
    as_of_day: str,
) -> Tuple[Dict[str, pd.DataFrame], pd.Series, pd.Series]:
    root = json.loads(CRISIS_FIXTURE.read_text(encoding="utf-8"))
    series = root["windows"][window_id]["series"]
    data: Dict[str, pd.DataFrame] = {}
    for sym, bars in series.items():
        rows = [b for b in bars if b["day"] <= as_of_day]
        assert rows, f"{window_id}/{sym}: no rows on or before {as_of_day}"
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["day"])
        df = df.set_index("date")[["open", "high", "low", "close", "volume"]]
        data[sym] = df

    def _close_series(sym: str) -> pd.Series:
        idx = [i.strftime("%Y-%m-%d") for i in data[sym].index]
        return pd.Series(data[sym]["close"].astype(float).values, index=idx)

    return data, _close_series("VIX"), _close_series("VIX3M")


def test_round7_summary_hashes_and_h1_numbers():
    data = _load_round7()
    assert data.get("schema") == "round7_summary/v1"
    assert data.get("freeze_sha256") == (
        "611a3364ca9af53e66bf703b45bf9145d1cc8b51530499f08b7d405e110eef8c"
    )
    assert data.get("original_book_sha256") == (
        "a48cae1526bc96179292a5cdefe8737c7d28b206be3dc1165ed8c4b1b5203b85"
    )
    h1 = data["primary_h1"]
    assert h1["n_trades"] == 314
    assert h1["n_entry_days"] == 163
    assert h1["p_primary"] == pytest.approx(0.042013825787444316, rel=1e-4)
    assert h1["p_holm_m2_conservative"] == pytest.approx(0.08402765157488863, rel=1e-4)
    assert h1["out_of_universe_verdict"] == "UNPROVEN"
    assert 0.19 < h1["capital_mean_pct"] < 0.20


def test_round7_h2_gdx_collateral_blocker():
    data = _load_round7()
    h2 = data["primary_h2"]
    assert h2["stop_day"] == "2022-12-29"
    assert h2["stop_symbol"] == "GDX"
    assert h2["shortfall_usd"] == pytest.approx(291.1969995023574, rel=1e-4)
    assert h2["out_of_universe_verdict"] == "KILLED_COLLATERAL_SHORTFALL"


def test_build_round7_out_of_universe_audit_contract():
    audit = hve.build_round7_out_of_universe_audit()
    assert audit.get("overall_verdict") == hve.ROUND7_OVERALL_VERDICT
    assert audit.get("unified_verdict") == "NO_PROVEN_EDGE"
    assert str(audit.get("freeze_sha256", "")).startswith("611a3364")
    h1 = audit.get("r7_h1_long_only_c059") or {}
    assert h1.get("n_trades") == 314
    assert h1.get("p_holm_m2_conservative") == pytest.approx(0.08402765157488863, rel=1e-4)
    assert 0.19 < (h1.get("capital_mean_pct") or 0) < 0.20
    h2 = audit.get("r7_h2_beta_hedged_cash_book") or {}
    assert h2.get("shortfall_usd") == pytest.approx(291.1969995023574, rel=1e-4)


def test_regime_portfolio_http_round7_audit():
    from backend.app.api.v1 import oracle as oracle_mod

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-portfolio")
    assert resp.status_code == 200
    body = resp.json()
    audit = body.get("round7_out_of_universe_audit") or {}
    assert audit.get("overall_verdict") == hve.ROUND7_OVERALL_VERDICT
    assert body.get("unified_verdict") == "NO_PROVEN_EDGE"
    assert audit["r7_h1_long_only_c059"]["out_of_universe_verdict"] == "UNPROVEN"
    cap = audit["r7_h1_long_only_c059"].get("capital_mean_pct")
    assert cap is not None
    assert 0.19 < cap < 0.20


def test_vet_spy_hedge_ticket_round7_cash_verdict_on_crisis_bars():
    data, vix, vix3m = _crisis_data("COVID_2020", COVID_AS_OF)
    vet = hve.vet_proposed_trade(
        "SMH",
        "LONG",
        kill_count=0,
        data_override=data,
        vix_override=vix,
        vix3m_override=vix3m,
        enforce_c059_gate=True,
    )
    ticket = vet.get("spy_hedge_ticket") or {}
    assert ticket.get("round7_h2_cash_verdict") == "KILLED_COLLATERAL_SHORTFALL"
    assert ticket.get("execution_mode") == hve.ROUND7_H2_EXECUTION_MODE
    assert ticket.get("round7_h2_warning")