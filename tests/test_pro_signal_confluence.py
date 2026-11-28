"""Pro confluence wiring: window clamp, regime, signal symbols, confidence math."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from backend.app.signals.sources.darkpool_source import apply_pro_confluence
from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient


def _json_resp(status, payload):
    mock = MagicMock()
    mock.status_code = status
    mock.headers = {"content-type": "application/json"}
    mock.json.return_value = payload
    mock.text = json.dumps(payload)
    return mock


class TestWindowClamp(unittest.TestCase):
    def test_window_below_60_is_clamped(self):
        self.assertEqual(StockgridClient._clamp_darkpool_window(5), 60)
        self.assertEqual(StockgridClient._clamp_darkpool_window(10), 60)
        self.assertEqual(StockgridClient._clamp_darkpool_window(252), 252)
        self.assertEqual(StockgridClient._clamp_darkpool_window(None), 252)

    @patch("live_monitoring.enrichment.apis.stockgrid_client.get_session")
    def test_get_ticker_detail_raw_sends_clamped_window(self, mock_get_session):
        mock_session = MagicMock()
        mock_session.get.return_value = _json_resp(
            200,
            {
                "ticker": "SPY",
                "as_of": "2026-11-27",
                "points": [{"d": "2026-11-27", "position_usd": 1, "short_pct": 50, "close": 100}],
            },
        )
        mock_get_session.return_value = mock_session
        client = StockgridClient(cache_ttl=0, max_retries=1)
        with patch.object(client, "_browser_get", return_value=None), patch.object(
            client, "_read_disk_cache", return_value=None
        ), patch.object(client, "_repo_cache_lookup", return_value=None), patch.object(
            client, "_legacy_live_file_lookup", return_value=None
        ), patch.object(client, "_write_disk_cache", return_value=None):
            raw = client.get_ticker_detail_raw("SPY", window=5)
        self.assertIsNotNone(raw)
        _, kwargs = mock_session.get.call_args
        self.assertEqual(kwargs["params"]["window"], "60")
        self.assertEqual(client.last_fetch_meta.get("http_status"), 200)


class TestRegimeAndSignals(unittest.TestCase):
    def tearDown(self):
        for key in ("AXLFI_ACCESS_TOKEN", "AXLFI_SESSION_COOKIE", "AXLFI_PRO_COOKIE"):
            os.environ.pop(key, None)

    def _client(self, route):
        mock_session = MagicMock()
        mock_session.get.side_effect = route
        client = StockgridClient(cache_ttl=0, max_retries=1)
        patches = [
            patch(
                "live_monitoring.enrichment.apis.stockgrid_client.get_session",
                return_value=mock_session,
            ),
            patch.object(client, "_browser_get", return_value=None),
            patch.object(client, "_read_disk_cache", return_value=None),
            patch.object(client, "_repo_cache_lookup", return_value=None),
            patch.object(client, "_legacy_live_file_lookup", return_value=None),
            patch.object(client, "_write_disk_cache", return_value=None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return client

    def test_volatility_regime_from_regime_state(self):
        def route(url, *args, **kwargs):
            if url.endswith("/regime/state"):
                return _json_resp(
                    200,
                    {
                        "current": {
                            "label": "Tier 2",
                            "level": 2,
                            "long": False,
                            "long_share_pct": 41.0,
                        }
                    },
                )
            return _json_resp(404, {"detail": "no"})

        client = self._client(route)
        regime = client.get_volatility_regime()
        self.assertEqual(regime["current_regime"], 2)
        self.assertEqual(regime["label"], "Tier 2")
        self.assertFalse(regime["long"])
        self.assertEqual(regime["long_share_pct"], 41.0)

    def test_volatility_regime_none_on_403(self):
        def route(url, *args, **kwargs):
            return _json_resp(403, {"detail": "This needs a Pro plan."})

        client = self._client(route)
        self.assertIsNone(client.get_volatility_regime())
        self.assertIsNone(client.get_insiders_clusters())
        self.assertIsNone(client.get_themes_book("momentum"))

    def test_signal_symbols_from_leaderboard_and_clusters(self):
        def route(url, *args, **kwargs):
            if "/darkpools/leaderboard" in url:
                return _json_resp(
                    200,
                    {
                        "rows": [
                            {"ticker": "AMD", "short_pct": 36.0, "position_usd": 5_000_000_000},
                            {"ticker": "TSLA", "short_pct": 62.0, "position_usd": 1_000_000},
                            {"ticker": "MSFT", "short_pct": 50.0, "position_usd": 9_000_000},
                        ]
                    },
                )
            if "/insiders/clusters" in url:
                return _json_resp(
                    200,
                    {"clusters": [{"ticker": "NVDA", "buy_usd": 2_000_000}]},
                )
            return _json_resp(404, {"detail": "no"})

        client = self._client(route)
        symbols = {row["symbol"]: row["dir"] for row in client.get_signal_symbols()}
        self.assertEqual(symbols["AMD"], 1)
        self.assertEqual(symbols["TSLA"], -1)
        self.assertNotIn("MSFT", symbols)
        self.assertEqual(symbols["NVDA"], 1)


class TestConfluenceMath(unittest.TestCase):
    def test_tier2_haircuts_unconfirmed_long_and_boosts_short(self):
        features = {
            "regime": {"label": "Tier 2", "level": 2, "long": False, "http_status": 200},
        }
        long_conf, long_lines = apply_pro_confluence(70, "LONG", True, features)
        short_conf, short_lines = apply_pro_confluence(70, "SHORT", False, features)
        self.assertEqual(long_conf, 62)
        self.assertEqual(short_conf, 75)
        self.assertTrue(any("-8" in line for line in long_lines))
        self.assertTrue(any("+5" in line for line in short_lines))

    def test_sector_si_and_insider_are_bounded(self):
        features = {
            "regime": {"label": "Tier 1", "level": 1, "long": True, "http_status": 200},
            "sector_dp": {"sector": "Technology", "net_usd": 1_000_000, "short_pct": 40, "http_status": 200},
            "si_elevated": True,
            "ftd_spike": True,
            "insiders": {"buy_usd": 500_000, "cluster_present": True, "http_status": 200},
        }
        conf, lines = apply_pro_confluence(80, "LONG", True, features)
        # +5 sector, +6 squeeze, +6 insider. No regime haircut (Tier 1, long=True).
        self.assertEqual(conf, 95)  # capped
        self.assertTrue(any("Sector DP" in line for line in lines))
        self.assertTrue(any("Squeeze/FTD +6" in line for line in lines))
        self.assertTrue(any("Insider/Congress/13F +6" in line for line in lines))

    def test_no_features_leaves_confidence(self):
        conf, lines = apply_pro_confluence(64.2, "LONG", True, {})
        self.assertEqual(conf, 64.2)
        self.assertEqual(lines, [])


class TestDpTrendScorerWindow(unittest.TestCase):
    def test_source_requests_window_60(self):
        path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "backend",
            "app",
            "signals",
            "dp_trend_scorer.py",
        )
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("window=60", text)
        self.assertNotIn("window=5", text)


if __name__ == "__main__":
    unittest.main()
