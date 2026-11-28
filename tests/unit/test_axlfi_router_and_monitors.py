"""
Lane B unit tests: AXLFI router wiring + politician/insider/squeeze monitors.

Mocks StockgridClient — never hits live AXLFI / never dumps cookies.
"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


def _make_mock_client(**method_returns):
    client = MagicMock()
    client.last_fetch_meta = {
        "http_status": 200,
        "source": "mock",
        "paywall": False,
        "auth_mode": "none",
    }
    # Default all new methods to None unless overridden
    defaults = {
        "get_dashboard": {"status": "ok"},
        "get_signal_symbols": [],
        "get_volatility_regime": {"tier": 1},
        "get_movers": {"gainers": []},
        "get_option_walls": {"spot": 100.0, "ticker": "AAPL"},
        "get_option_walls_today": SimpleNamespace(
            date="2026-11-28",
            call_wall=110,
            call_wall_2=111,
            call_wall_3=112,
            put_wall=90,
            put_wall_2=89,
            put_wall_3=88,
            poc=100,
        ),
        "get_market_snapshot": {"market_snapshot": {"SPY": {"close": 680}}},
        "get_clusters": {"sp500": {"data": []}},
        "get_clusters_scan": {"scan": True},
        "get_symbol_info": {"symbol": {"symbol": "AAPL"}},
        "get_ticker_detail_raw": {"latest": {}},
        "get_earnings_intel": {"AAPL": {"status": "live"}},
        "get_short_interest_leaderboard": {
            "data": [{"ticker": "GME", "si_pct": 20.0}, {"ticker": "AMC", "si_pct": 15.0}]
        },
        "get_short_interest_fails": {
            "data": [
                {"ticker": "GME", "spike": True, "fails": 1_000_000, "avg_fails": 100_000},
                {"ticker": "BBBY", "persistent": True, "fails": 50_000},
            ]
        },
        "get_short_interest_ticker": {"ticker": "SPY", "points": []},
        "get_darkpool_sectors": {"sectors": [{"name": "Technology"}]},
        "get_insiders_overview": {"data": [{"ticker": "AAPL", "type": "Purchase"}]},
        "get_insiders_ticker": {"ticker": "AAPL", "trades": []},
        "get_institutions_ticker": {"ticker": "AAPL", "holders": []},
        "get_congress_trades": {
            "data": [
                {
                    "member": "Jane Doe",
                    "party": "Democrat",
                    "chamber": "House",
                    "ticker": "NVDA",
                    "tx_type": "buy",
                    "est_usd": 50000,
                    "tx_date": "2026-11-20",
                    "filed": "2026-11-25",
                },
                {
                    "member": "John Smith",
                    "party": "Republican",
                    "chamber": "Senate",
                    "ticker": "AAPL",
                    "tx_type": "buy",
                    "est_usd": 25000,
                    "tx_date": "2026-11-21",
                    "filed": "2026-11-26",
                },
                {
                    "member": "Alex Roe",
                    "party": "Democrat",
                    "chamber": "House",
                    "ticker": "MSFT",
                    "tx_type": "sell",
                    "est_usd": 10000,
                    "tx_date": "2026-11-22",
                    "filed": "2026-11-27",
                },
            ]
        },
        "get_congress_activity": {"as_of": "2026-11-27", "counts": {}},
        "get_earnings_upcoming": {"data": [{"ticker": "CRM"}]},
        "get_earnings_ticker": {"ticker": "CRM", "history": []},
        "get_market_themes": [{"theme": "AI"}],
        "get_market_sectors": [{"sector": "Technology", "ret_1d": 0.5}],
        "get_oil_overview": {"steo": "ok"},
        "get_oil_prices": {"wti": 75.0, "brent": 80.0},
        "get_nowcast_gdp": {"gdp_nowcast": 2.1},
        "get_breadth_signals": {"signals": []},
    }
    defaults.update(method_returns)
    for name, value in defaults.items():
        getattr(client, name).return_value = value
    return client


class TestAxlfiRouterEndpoints(unittest.TestCase):
    def setUp(self):
        # Import router after patches ready
        from backend.app.api.v1 import axlfi as axlfi_mod

        self.axlfi_mod = axlfi_mod
        self.mock_client = _make_mock_client()
        axlfi_mod._client = self.mock_client

        app = FastAPI()
        app.include_router(axlfi_mod.router, prefix="/api/v1")
        self.client = TestClient(app)

    def tearDown(self):
        self.axlfi_mod._client = None

    def test_option_walls_accepts_individual_ticker(self):
        """No hardcoded SPY/QQQ/IWM 400 gate — AAPL must succeed."""
        resp = self.client.get("/api/v1/axlfi/option-walls/AAPL")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.mock_client.get_option_walls.assert_called_with("AAPL")
        self.assertEqual(resp.json().get("ticker"), "AAPL")

    def test_short_interest_endpoints(self):
        r1 = self.client.get("/api/v1/axlfi/short-interest/leaderboard?limit=1")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["count"], 1)

        r2 = self.client.get("/api/v1/axlfi/short-interest/fails?limit=2")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["count"], 2)

        r3 = self.client.get("/api/v1/axlfi/short-interest/SPY")
        self.assertEqual(r3.status_code, 200)
        self.mock_client.get_short_interest_ticker.assert_called_with("SPY")

    def test_pro_darkpool_sectors_and_insiders(self):
        r = self.client.get("/api/v1/axlfi/darkpool-sectors")
        self.assertEqual(r.status_code, 200)
        self.mock_client.get_darkpool_sectors.assert_called()

        r2 = self.client.get("/api/v1/axlfi/insiders/overview")
        self.assertEqual(r2.status_code, 200)

        r3 = self.client.get("/api/v1/axlfi/insiders/AAPL")
        self.assertEqual(r3.status_code, 200)
        self.mock_client.get_insiders_ticker.assert_called_with("AAPL")

    def test_pro_fail_closed_404(self):
        self.mock_client.get_darkpool_sectors.return_value = None
        self.mock_client.last_fetch_meta = {
            "http_status": 403,
            "paywall": True,
            "source": "live",
            "auth_mode": "bearer",
        }
        r = self.client.get("/api/v1/axlfi/darkpool-sectors")
        self.assertEqual(r.status_code, 404)

    def test_congress_institutions_earnings_clusters(self):
        self.assertEqual(self.client.get("/api/v1/axlfi/congress/trades").status_code, 200)
        act = self.client.get("/api/v1/axlfi/congress/activity/NVDA")
        self.assertEqual(act.status_code, 200)
        self.assertEqual(act.json()["symbol"], "NVDA")
        self.assertEqual(act.json()["count"], 1)

        self.assertEqual(
            self.client.get("/api/v1/axlfi/institutions/AAPL").status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/v1/axlfi/earnings/upcoming").status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/v1/axlfi/earnings/CRM").status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/v1/axlfi/clusters/scan").status_code, 200
        )

    def test_themes_sectors_oil_nowcast_breadth(self):
        for path in (
            "/api/v1/axlfi/themes",
            "/api/v1/axlfi/sectors",
            "/api/v1/axlfi/oil",
            "/api/v1/axlfi/nowcast/gdp",
            "/api/v1/axlfi/breadth-signals",
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"{path} -> {resp.status_code} {resp.text}")


class TestPoliticianMonitorAxlfi(unittest.TestCase):
    def test_primary_axlfi_mapping_and_cluster_buys(self):
        from live_monitoring.agents.hidden_layers.politician_monitor import PoliticianMonitor

        mock = _make_mock_client()
        mon = PoliticianMonitor(stockgrid_client=mock)
        trades = mon.poll_latest_trades(limit=100)
        self.assertEqual(len(trades), 3)
        self.assertEqual(trades[0]["member"], "Jane Doe")
        self.assertEqual(trades[0]["ticker"], "NVDA")
        self.assertEqual(trades[0]["tx_type"], "buy")
        self.assertEqual(trades[0]["_source"], "axlfi_congress")
        mock.get_congress_trades.assert_called()

        cluster = mon.get_cluster_buys()
        self.assertEqual(cluster["politician_buys"], 2)
        self.assertEqual(cluster["politician_cluster"], 2)
        self.assertFalse(cluster["cluster_active"])  # needs >=3 buys
        self.assertIn("NVDA", cluster["tickers"])
        self.assertEqual(cluster["source"], "axlfi_congress")

    def test_fallback_when_axlfi_empty(self):
        from live_monitoring.agents.hidden_layers.politician_monitor import PoliticianMonitor

        mock = MagicMock()
        mock.get_congress_trades.return_value = {"data": []}
        mon = PoliticianMonitor(stockgrid_client=mock)
        with patch.object(
            mon,
            "_poll_diffbot_fallback",
            return_value=[{"Politician": "X", "Type": "buy", "Traded Issuer": "AAA"}],
        ) as fb:
            trades = mon.poll_latest_trades()
            fb.assert_called_once()
            self.assertEqual(len(trades), 1)


class TestInsiderMonitorAxlfi(unittest.TestCase):
    def test_enrichment_alongside_openinsider(self):
        from live_monitoring.agents.hidden_layers.insider_monitor import InsiderMonitor

        mock = _make_mock_client()
        mon = InsiderMonitor(stockgrid_client=mock)
        with patch.object(mon, "_get_extractor") as ext:
            ext.return_value.extract_table_bs4.return_value = [
                {
                    "Ticker": "AAPL",
                    "Trade Type": "P - Purchase",
                    "Value": "+$100,000",
                    "Company Name": "Apple",
                    "Ins": "2",
                    "Trade Date": "2026-11-27",
                    "Filing Date": "2026-11-28",
                }
            ]
            trades = mon.poll_latest_trades(enrich_axlfi=True)
        self.assertEqual(len(trades), 1)
        self.assertIn("axlfi_insider", trades[0])
        mock.get_insiders_overview.assert_called()
        mock.get_insiders_ticker.assert_called_with("AAPL")


class TestSqueezeCheckerAxlfiSeed(unittest.TestCase):
    def test_seeds_from_leaderboard_and_fails(self):
        from live_monitoring.orchestrator.checkers.squeeze_checker import SqueezeChecker

        mock_client = _make_mock_client()
        alert_mgr = MagicMock()
        alert_mgr.is_alert_duplicate.return_value = False

        signal = SimpleNamespace(
            symbol="GME",
            score=75,
            short_interest_pct=22.0,
            si_score=20,
            borrow_fee_pct=40.0,
            borrow_fee_score=15,
            ftd_spike_ratio=2.0,
            ftd_score=10,
            dp_buying_pressure=0.6,
            dp_support_score=10,
            entry_price=20.0,
            stop_price=18.0,
            target_price=30.0,
            risk_reward_ratio=5.0,
            reasoning=["high SI"],
            warnings=[],
        )
        detector = MagicMock()
        detector.analyze.return_value = signal

        checker = SqueezeChecker(
            alert_manager=alert_mgr,
            squeeze_detector=detector,
            opportunity_scanner=None,
            squeeze_candidates=["FALLBACK1"],
            stockgrid_client=mock_client,
        )
        alerts = checker.check()
        self.assertTrue(len(alerts) >= 1)
        mock_client.get_short_interest_leaderboard.assert_called()
        mock_client.get_short_interest_fails.assert_called()
        self.assertIn("GME", checker._ftd_enrichment)
        self.assertTrue(checker._ftd_enrichment["GME"]["spike"])
        # Alert content enriched with AXLFI FTD SPIKE
        self.assertIn("AXLFI FTD SPIKE", alerts[0].content)

    def test_fallback_static_watchlist_when_axlfi_empty(self):
        from live_monitoring.orchestrator.checkers.squeeze_checker import SqueezeChecker

        mock_client = MagicMock()
        mock_client.get_short_interest_leaderboard.return_value = {"data": []}
        mock_client.get_short_interest_fails.return_value = {"data": []}

        checker = SqueezeChecker(
            alert_manager=MagicMock(),
            squeeze_detector=MagicMock(),
            opportunity_scanner=None,
            squeeze_candidates=["ZZZ"],
            stockgrid_client=mock_client,
        )
        universe = checker._candidate_universe()
        self.assertEqual(universe, {"ZZZ"})


class TestRenderEnvVarsDeclared(unittest.TestCase):
    def test_render_yaml_has_lane_b_secrets(self):
        path = os.path.join(
            os.path.dirname(__file__), "..", "..", "render.yaml"
        )
        with open(os.path.abspath(path)) as f:
            text = f.read()
        for key in (
            "AXLFI_SESSION_COOKIE",
            "FMP_API_KEY",
            "TAVILY_API_KEY",
            "DIFFBOT_TOKEN",
        ):
            self.assertIn(key, text)


if __name__ == "__main__":
    unittest.main()
