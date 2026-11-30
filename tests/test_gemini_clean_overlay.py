"""Gemini clean overlay benchmark — unit + artifact integrity (no skipped cases)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts import benchmark_gemini_clean_overlay as bgo

REPO = Path(__file__).resolve().parents[1]
ARTIFACT = REPO / "artifacts" / "gemini_clean_overlay_round4.json"


def test_load_high_vix_1d_setups_counts():
    setups = bgo._load_high_vix_1d_setups()
    assert len(setups) == 235
    a = sum(1 for s in setups if s.get("candidate") == "A_mean_reversion_proxy")
    b = sum(1 for s in setups if s.get("candidate") == "B_matched_long_control")
    assert a == 169
    assert b == 66


def test_prompts_zero_leakage():
    setups = bgo._load_high_vix_1d_setups()
    leaked = bgo.assert_zero_leakage(setups)
    assert leaked == 0


def test_anonymized_fixture_fields_only():
    setups = bgo._load_high_vix_1d_setups()
    fx = bgo.build_anonymized_fixture(setups[0])
    assert fx["asset"] == "ASSET_INDEX_ETF"
    pit = fx["point_in_time_features"]
    assert set(pit) == {
        "vix",
        "ret1",
        "ret5",
        "sma20_lt_sma50",
        "close_gt_prev_high20",
        "atr_pct",
    }
    blob = bgo.build_tier2_prompt(fx)
    assert not bgo.DATE_LEAK_RE.search(blob)
    assert not bgo.TICKER_LEAK_RE.search(blob)


def test_date_regex_does_not_flag_decimal_year_fraction():
    text = '{"ret1": 0.2025, "vix": 22.4}'
    assert bgo.DATE_LEAK_RE.search(text) is None


def test_run_benchmark_dry_run_shape():
    receipt = bgo.run_benchmark(dry_run=True, max_workers=4)
    assert receipt["leaked_prompts"] == 0
    assert receipt["dry_run"] is True
    assert receipt["counts"]["high_vix_1d_total"] == 235
    for tier_key in ("tier1_decision", "tier2_flash", "tier3_hydrogen_B_only"):
        tier = receipt[tier_key]
        assert "calibration_threshold_confidence" in tier
        assert "oos" in tier
        oos = tier["oos"]
        assert "passive_take_all_oos" in oos
        assert "gemini_filtered_oos" in oos
        assert oos["verdict"] in (
            "OVERLAY_NO_INCREMENTAL_EDGE",
            "OVERLAY_INCREMENTAL_EDGE",
        )


def test_artifact_integrity_when_present():
    if not ARTIFACT.is_file():
        receipt = bgo.run_benchmark(dry_run=True, max_workers=4)
        ARTIFACT.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    data = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    assert data.get("schema") == "gemini_clean_overlay_round4_v1"
    assert data.get("leaked_prompts") == 0
    assert data["counts"]["high_vix_1d_total"] == 235
    assert "overall_verdict" in data
    blob = json.dumps(data)
    assert "GOOGLE_API_KEY" not in blob
    assert "GEMINI_API_KEY" not in blob
    assert not re.search(r"AIza[A-Za-z0-9_\-]{20,}", blob)
    for tier in ("tier1_decision", "tier2_flash", "tier3_hydrogen_B_only"):
        oos = data[tier]["oos"]
        for block in ("passive_take_all_oos", "gemini_filtered_oos"):
            m = oos[block]
            assert "n_trades" in m
            assert "stress_exp_pct" in m
            assert "double_stress_exp_pct" in m
            assert "p_hac" in m


def test_redact_receipt_scrubs_key_patterns():
    fake = {"error": "fail AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123456"}
    out = bgo._redact_receipt(fake)
    assert "AIza" not in out["error"]


def test_metrics_importable_from_round3_inference():
    setups = bgo._load_high_vix_1d_setups()[:5]
    frame = bgo._trades_frame(setups, [True] * 5)
    m = bgo.trade_metrics(frame)
    assert m["n_trades"] == 5
    assert "p_hac" in m