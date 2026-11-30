"""Contract tests for Round-5 summary artifact wired into regime portfolio."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.signals import high_vix_regime_engine as hve

ROUND5_PATH = Path(__file__).resolve().parents[1] / "artifacts" / "round5_summary.json"


def test_round5_summary_file_exists_and_schema():
    assert ROUND5_PATH.is_file()
    data = json.loads(ROUND5_PATH.read_text())
    assert data.get("schema") == "round5_complete/v1"
    assert len(data.get("primary_scores") or []) == 6


def test_build_round5_holdout_audit_primary_all_unproven():
    audit = hve.build_round5_holdout_audit()
    assert audit.get("overall_verdict") == hve.ROUND5_OVERALL_VERDICT
    primary = audit.get("primary_scores") or []
    assert len(primary) == 6
    assert all(row.get("verdict") == "UNPROVEN" for row in primary)
    contexts = {row.get("context") for row in primary}
    assert contexts == {"OLD_CRISIS", "NEW_CRISIS", "NEW_RECENT"}
    holm = [row["p_holm"] for row in primary]
    assert min(holm) == pytest.approx(0.181173836743444, rel=1e-4)
    assert max(holm) == pytest.approx(0.27038963235353314, rel=1e-4)


def test_build_round5_holdout_audit_lock_and_commit():
    audit = hve.build_round5_holdout_audit()
    assert (audit.get("lock_sha256") or "").startswith("a0e2d5fa")
    commit = audit.get("source_commit") or ""
    assert commit.startswith("574228a")


def test_build_round5_holdout_audit_key_books_numbers():
    audit = hve.build_round5_holdout_audit()
    books = audit.get("key_unified_books") or {}
    new_recent = books["NEW_RECENT"]["unified_bil_1x"]
    assert new_recent["cagr_pct"] == pytest.approx(11.204671934545729, rel=1e-4)
    assert new_recent["sharpe"] == pytest.approx(1.3249465293973948, rel=1e-3)
    assert new_recent["max_dd_pct"] == pytest.approx(-7.608259967484288, rel=1e-3)

    all_crisis = books["ALL_CRISIS"]["unified_bil_1x"]
    assert all_crisis["cagr_pct"] == pytest.approx(8.359349127688965, rel=1e-4)
    assert all_crisis["max_dd_pct"] == pytest.approx(-27.954225849790248, rel=1e-4)
    assert all_crisis["year_2008_pct"] == pytest.approx(29.46315733856313, rel=1e-4)

    assert audit.get("crisis_tail_warning")
    assert "UNPROVEN" in audit["crisis_tail_warning"]


def test_round5_symbol_constants():
    assert hve.ROUND5_UNSEEN_SYMBOLS == (
        "XLK", "XLV", "XLI", "XLY", "XLP", "XLU", "EEM", "GLD",
    )
    assert len(hve.ROUND5_ALL_16_SYMBOLS) == 16
    assert hve.DEFAULT_SYMBOLS + hve.ROUND5_UNSEEN_SYMBOLS == hve.ROUND5_ALL_16_SYMBOLS