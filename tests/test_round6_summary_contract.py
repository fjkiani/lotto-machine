"""Round-6 walk-forward audit artifact + regime-portfolio API contract."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.signals import high_vix_regime_engine as hve

REPO = Path(__file__).resolve().parents[1]
ROUND6_PATH = REPO / "artifacts" / "round6_summary.json"


def _load_round6() -> dict:
    assert ROUND6_PATH.is_file(), "artifacts/round6_summary.json missing"
    return json.loads(ROUND6_PATH.read_text(encoding="utf-8"))


def test_round6_summary_schema_and_freeze():
    data = _load_round6()
    assert data.get("schema") == "round6_complete/v1"
    assert str(data.get("freeze_sha256", "")).startswith("6d8421b1")
    assert data.get("source_base_commit")
    assert data.get("git", {}).get("commit", "").startswith("0505802")
    assert len(data.get("confirmatory_scores") or []) == 3
    assert len(data.get("portfolio_scores") or []) == 76


def test_round6_confirmatory_all_unproven():
    data = _load_round6()
    for row in data["confirmatory_scores"]:
        assert row.get("universe") == "ALL_16"
        assert row.get("verdict") == "UNPROVEN"
    assert all(r.get("verdict") == "UNPROVEN" for r in data["confirmatory_scores"])


def test_round6_summary_ground_truth_audit_blocks():
    data = _load_round6()
    indep = data.get("independent_audit") or {}
    assert indep.get("books_reconciled") == 76
    assert indep["max_daily_equity_error_dollars"] == pytest.approx(
        2.0372681319713593e-10,
        rel=1e-6,
    )
    tests = data.get("test_results") or {}
    assert tests.get("tests") == 20
    assert tests.get("returncode") == 0

    decomp = data.get("decomposition_evaluation") or []
    assert len(decomp) == 3
    all16 = next(r for r in decomp if r.get("universe") == "ALL_16")
    assert all16.get("n_signals") == 1957
    assert all16.get("intraday_gross_pct") == pytest.approx(
        0.2034789605013459,
        rel=1e-9,
    )


def test_build_round6_walkforward_audit_numbers():
    audit = hve.build_round6_walkforward_audit()
    assert audit.get("schema") == "round6_complete/v1"
    assert audit.get("overall_verdict") == hve.ROUND6_OVERALL_VERDICT
    assert str(audit.get("freeze_sha256", "")).startswith("6d8421b1")
    assert audit.get("git_commit", "").startswith("0505802")

    comps = audit.get("key_portfolio_comparisons") or {}
    r6_h3 = comps.get("R6_H3_PostPanic") or {}
    r6_h2 = comps.get("R6_H2_PostPanic_Intraday_OpenToClose") or {}
    unguarded = comps.get("R5_UNGUARDED") or {}

    assert r6_h3.get("max_dd_pct") == pytest.approx(-11.644031368371365, rel=1e-4)
    assert r6_h2.get("max_dd_pct") == pytest.approx(-8.353510125463071, rel=1e-4)
    assert unguarded.get("max_dd_pct") == pytest.approx(-31.907255278444513, rel=1e-4)

    h3_row = next(
        r for r in audit.get("confirmatory_scores") or [] if r.get("hypothesis") == "R6_H3_PostPanic"
    )
    assert h3_row.get("p_holm") == pytest.approx(0.20590499458047706, rel=1e-4)
    assert h3_row.get("verdict") == "UNPROVEN"

    indep = audit.get("independent_audit") or {}
    assert indep.get("books_reconciled") == 76
    assert indep["max_daily_equity_error_dollars"] == pytest.approx(
        2.0372681319713593e-10,
        rel=1e-6,
    )
    assert (audit.get("test_results") or {}).get("tests") == 20

    intraday = audit.get("intraday_vs_overnight_evaluation") or {}
    assert intraday.get("intraday_gross_pct") == pytest.approx(0.2034789605013459, rel=1e-9)
    assert intraday.get("overnight_gross_pct") == pytest.approx(0.050105512321836417, rel=1e-9)

    disclaimer = audit.get("evidence_disclaimer") or ""
    assert "UNPROVEN" in disclaimer
    assert "PROVEN" in disclaimer
    assert "not PROVEN" in disclaimer.lower() or "remain UNPROVEN" in disclaimer


def test_regime_portfolio_http_includes_round6_audit():
    from backend.app.api.v1 import oracle as oracle_mod

    app = FastAPI()
    app.include_router(oracle_mod.router, prefix="/api/v1")
    client = TestClient(app)
    resp = client.get("/api/v1/oracle/regime-portfolio")
    assert resp.status_code == 200
    body = resp.json()
    audit = body.get("round6_walkforward_audit") or {}
    assert audit.get("overall_verdict") == hve.ROUND6_OVERALL_VERDICT
    assert audit["key_portfolio_comparisons"]["R6_H3_PostPanic"]["max_dd_pct"] == pytest.approx(
        -11.644031368371365,
        rel=1e-4,
    )


def test_regime_unit_format_decimal_to_percent_contract():
    """Mirrors frontend regimeUnitFormat.formatReturnDecimal — single ×100, no double multiply."""
    decimals = (-0.02, -0.03, 0.02035, -0.015)
    expected = ("-2.00%", "-3.00%", "+2.04%", "-1.50%")
    for val, exp in zip(decimals, expected):
        pct = val * 100
        sign = "+" if pct >= 0 else ""
        rendered = f"{sign}{pct:.2f}%"
        assert rendered == exp