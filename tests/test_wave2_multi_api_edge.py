"""
📊 Wave 2 Multi-API Edge — Integration Tests
=============================================
Tests for all Wave 2 deliverables:
- stockgrid_client.get_short_volume_pct
- FMP client endpoints
- Alpaca VWAP client
- Catalyst reranker
- CME OAuth
- darkpool_source multi-API confluence

Run:
    pytest tests/test_wave2_multi_api_edge.py -v

Author: Wave 2 Multi-API Edge (Nov 2026)
"""
import os
import sys
import pytest
from unittest.mock import patch, MagicMock
from dataclasses import dataclass

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestStockgridClient:
    """Tests for stockgrid_client.py Wave 2 additions."""

    def test_get_short_volume_pct_returns_float(self):
        """get_short_volume_pct returns float on 0-100 scale."""
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        
        client = StockgridClient()
        
        with patch.object(client, "get_ticker_latest") as mock_latest:
            @dataclass
            class MockPosition:
                short_volume_pct: float = 45.5
            
            mock_latest.return_value = MockPosition()
            result = client.get_short_volume_pct("SPY")
            
            assert result is not None
            assert isinstance(result, float)
            assert 0 <= result <= 100

    def test_get_short_volume_pct_handles_none(self):
        """get_short_volume_pct returns None when no data."""
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        
        client = StockgridClient()
        
        with patch.object(client, "get_ticker_latest") as mock_latest:
            mock_latest.return_value = None
            result = client.get_short_volume_pct("FAKE")
            
            assert result is None

    def test_get_short_volume_pct_scales_decimal(self):
        """get_short_volume_pct converts 0-1 to 0-100."""
        from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient
        
        client = StockgridClient()
        
        with patch.object(client, "get_ticker_latest") as mock_latest:
            @dataclass
            class MockPosition:
                short_volume_pct: float = 0.55
            
            mock_latest.return_value = MockPosition()
            result = client.get_short_volume_pct("SPY")
            
            assert result == 55.0


class TestFMPClient:
    """Tests for fmp_client.py."""

    def test_fmp_client_initializes(self):
        """FMPClient initializes without crash."""
        from live_monitoring.enrichment.apis.fmp_client import FMPClient
        
        client = FMPClient()
        assert client is not None

    def test_get_summary_returns_structured(self):
        """get_summary returns FMPSummary."""
        from live_monitoring.enrichment.apis.fmp_client import FMPClient, FMPSummary
        
        client = FMPClient()
        
        with patch.object(client, "get_quote") as mock_quote:
            mock_quote.return_value = {"price": 150.0}
            
            with patch.object(client, "get_price_target_consensus") as mock_pt:
                mock_pt.return_value = {"targetConsensus": 165.0}
                
                with patch.object(client, "get_grades_consensus") as mock_grades:
                    mock_grades.return_value = {"buy": 10, "hold": 5, "sell": 2}
                    
                    with patch.object(client, "get_earnings") as mock_earn:
                        mock_earn.return_value = []
                        
                        with patch.object(client, "get_shares_float") as mock_float:
                            mock_float.return_value = None
                            
                            result = client.get_summary("AAPL")
        
        assert isinstance(result, FMPSummary)
        assert result.symbol == "AAPL"
        assert result.price == 150.0

    def test_get_valuation_signal_long(self):
        """get_valuation_signal returns adjustment for LONG."""
        from live_monitoring.enrichment.apis.fmp_client import FMPClient, FMPSummary
        
        client = FMPClient()
        
        with patch.object(client, "get_summary") as mock_summary:
            mock_summary.return_value = FMPSummary(
                symbol="AAPL",
                price=150.0,
                target_consensus=170.0,
                upside_pct=13.3,
                buy_count=15,
                hold_count=5,
                sell_count=2,
                consensus="BUY",
                http_status=200,
            )
            
            result = client.get_valuation_signal("AAPL", "LONG")
            
            assert result["adjustment"] == 4
            assert len(result["reason"]) > 0


class TestAlpacaIntradayClient:
    """Tests for alpaca_intraday.py."""

    def test_alpaca_client_initializes(self):
        """AlpacaIntradayClient initializes without crash."""
        from live_monitoring.enrichment.apis.alpaca_intraday import AlpacaIntradayClient
        
        client = AlpacaIntradayClient()
        assert client is not None

    def test_get_vwap_signal_long_premium_confirms(self):
        """VWAP signal gives +5 for LONG at premium (tape confirms)."""
        from live_monitoring.enrichment.apis.alpaca_intraday import (
            AlpacaIntradayClient, VWAPSnapshot
        )
        
        client = AlpacaIntradayClient()
        
        with patch.object(client, "get_vwap_snapshot") as mock_snap:
            mock_snap.return_value = VWAPSnapshot(
                symbol="SPY",
                price=668.0,
                vwap=665.0,
                premium_pct=0.45,
                is_premium=True,
                high=669.0,
                low=664.0,
                volume=50_000_000,
                timestamp="2026-11-28T10:30:00Z",
                http_status=200,
            )
            
            result = client.get_vwap_signal("SPY", "LONG")
            
            assert result["adjustment"] == 5
            assert "above" in result["reason"][0].lower() or "confirms" in result["reason"][0].lower()

    def test_get_vwap_signal_long_discount_fights(self):
        """VWAP signal gives -4 for LONG at discount (fighting tape)."""
        from live_monitoring.enrichment.apis.alpaca_intraday import (
            AlpacaIntradayClient, VWAPSnapshot
        )
        
        client = AlpacaIntradayClient()
        
        with patch.object(client, "get_vwap_snapshot") as mock_snap:
            mock_snap.return_value = VWAPSnapshot(
                symbol="SPY",
                price=662.0,
                vwap=665.0,
                premium_pct=-0.45,
                is_premium=False,
                high=666.0,
                low=660.0,
                volume=50_000_000,
                timestamp="2026-11-28T10:30:00Z",
                http_status=200,
            )
            
            result = client.get_vwap_signal("SPY", "LONG")
            
            assert result["adjustment"] == -4
            assert "below" in result["reason"][0].lower() or "fighting" in result["reason"][0].lower()


class TestCatalystReranker:
    """Tests for catalyst_reranker.py."""

    def test_reranker_initializes(self):
        """CatalystReranker initializes without crash."""
        from live_monitoring.enrichment.apis.catalyst_reranker import CatalystReranker
        
        reranker = CatalystReranker()
        assert reranker is not None

    def test_get_catalyst_signal_structure(self):
        """get_catalyst_signal returns expected structure."""
        from live_monitoring.enrichment.apis.catalyst_reranker import (
            CatalystReranker, RankedCatalyst
        )
        
        reranker = CatalystReranker()
        
        with patch.object(reranker, "get_catalysts") as mock_cats:
            mock_cats.return_value = [
                RankedCatalyst(
                    headline="AAPL beats earnings",
                    summary="Apple reported Q4...",
                    source="Reuters",
                    url="https://example.com",
                    published="2026-11-28T08:00:00",
                    relevance_score=0.85,
                    relevance_rank=1,
                )
            ]
            
            result = reranker.get_catalyst_signal("AAPL", "LONG")
            
            assert "symbol" in result
            assert "adjustment" in result
            assert "catalysts" in result
            assert result["adjustment"] == 3


class TestCMEOAuth:
    """Tests for cme_api_client.py OAuth."""

    def test_cme_client_initializes(self):
        """CMEAPIClient initializes without crash."""
        from live_monitoring.enrichment.apis.cme_api_client import CMEAPIClient
        
        client = CMEAPIClient()
        assert client is not None

    def test_oauth_headers_method(self):
        """_oauth_headers returns dict with required keys."""
        from live_monitoring.enrichment.apis.cme_api_client import CMEAPIClient
        
        client = CMEAPIClient()
        headers = client._oauth_headers()
        
        assert isinstance(headers, dict)
        assert "Accept" in headers
        assert "Content-Type" in headers

    def test_test_oauth_returns_structure(self):
        """test_oauth returns diagnostic structure."""
        from live_monitoring.enrichment.apis.cme_api_client import CMEAPIClient
        
        client = CMEAPIClient()
        result = client.test_oauth()
        
        assert isinstance(result, dict)
        assert "success" in result
        assert "auth_url" in result
        assert "api_id" in result


class TestDarkpoolSourceConfluence:
    """Tests for darkpool_source.py multi-API confluence."""

    def test_apply_pro_confluence_no_crash(self):
        """apply_pro_confluence runs without crash."""
        from backend.app.signals.sources.darkpool_source import apply_pro_confluence
        
        conf, lines = apply_pro_confluence(
            base_confidence=50.0,
            direction="LONG",
            dp_improving=True,
            features={"symbol": "SPY"},
        )
        
        assert isinstance(conf, float)
        assert isinstance(lines, list)
        assert 0 <= conf <= 95

    def test_apply_pro_confluence_with_vwap(self):
        """apply_pro_confluence includes VWAP when available."""
        from backend.app.signals.sources.darkpool_source import apply_pro_confluence
        
        with patch("backend.app.signals.sources.darkpool_source._get_alpaca_client") as mock_alpaca:
            mock_client = MagicMock()
            mock_client.get_vwap_signal.return_value = {
                "adjustment": 5,
                "reason": ["VWAP discount -0.5% → +5 LONG conf"],
                "http_status": 200,
            }
            mock_alpaca.return_value = mock_client
            
            conf, lines = apply_pro_confluence(
                base_confidence=50.0,
                direction="LONG",
                dp_improving=True,
                features={"symbol": "SPY"},
            )
            
            assert conf >= 50
            assert any("VWAP" in line or "Alpaca" in line for line in lines)


class TestAXLFIRouter:
    """Tests for axlfi.py Wave 2 endpoints."""

    def test_router_has_regime_state(self):
        """Router has /regime/state endpoint."""
        from backend.app.api.v1.axlfi import router
        
        routes = [r.path for r in router.routes]
        assert "/axlfi/regime/state" in routes

    def test_router_has_insiders_clusters(self):
        """Router has /insiders/clusters endpoint."""
        from backend.app.api.v1.axlfi import router
        
        routes = [r.path for r in router.routes]
        assert "/axlfi/insiders/clusters" in routes

    def test_router_has_backtester_metrics(self):
        """Router has /backtester/metrics endpoint."""
        from backend.app.api.v1.axlfi import router
        
        routes = [r.path for r in router.routes]
        assert "/axlfi/backtester/metrics" in routes

    def test_router_has_charts_fundamentals(self):
        """Router has /charts/{symbol}/fundamentals endpoint."""
        from backend.app.api.v1.axlfi import router
        
        routes = [r.path for r in router.routes]
        assert any("fundamentals" in r for r in routes)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
