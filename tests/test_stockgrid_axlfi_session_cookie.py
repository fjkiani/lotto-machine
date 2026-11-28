"""
Prove StockgridClient attaches AXLFI Pro Authorization Bearer when env is set.
Does not invent live DP numbers. Never asserts on JWT contents beyond test fixtures.
"""

import os
import unittest
from unittest.mock import MagicMock, patch

from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient


class TestAxlfiSessionBearer(unittest.TestCase):
    def tearDown(self):
        for key in ("AXLFI_SESSION_COOKIE", "AXLFI_PRO_COOKIE"):
            os.environ.pop(key, None)

    def test_no_auth_when_env_unset(self):
        for key in ("AXLFI_SESSION_COOKIE", "AXLFI_PRO_COOKIE"):
            os.environ.pop(key, None)
        headers = StockgridClient()._request_headers()
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)

    def test_session_token_preferred_over_pro(self):
        os.environ["AXLFI_SESSION_COOKIE"] = "session_jwt_dummy"
        os.environ["AXLFI_PRO_COOKIE"] = "pro_jwt_other"
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), "Bearer session_jwt_dummy")
        self.assertNotIn("Cookie", headers)

    def test_pro_token_fallback(self):
        os.environ.pop("AXLFI_SESSION_COOKIE", None)
        os.environ["AXLFI_PRO_COOKIE"] = "pro_jwt_dummy"
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), "Bearer pro_jwt_dummy")

    def test_strips_bearer_prefix_if_pasted(self):
        os.environ["AXLFI_SESSION_COOKIE"] = "Bearer already_prefixed_jwt"
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), "Bearer already_prefixed_jwt")

    @patch("live_monitoring.enrichment.apis.stockgrid_client.get_session")
    def test_outgoing_get_includes_authorization_bearer(self, mock_get_session):
        os.environ["AXLFI_SESSION_COOKIE"] = "session_jwt_dummy"
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.headers = {"content-type": "application/json"}
        mock_resp.json.return_value = {"detail": "Pro subscription required"}
        mock_session = MagicMock()
        mock_session.get.return_value = mock_resp
        mock_get_session.return_value = mock_session

        client = StockgridClient(max_retries=1)
        with patch.object(client, "_browser_get", return_value=None), patch.object(
            client, "_read_disk_cache", return_value=None
        ), patch.object(client, "_repo_cache_lookup", return_value=None), patch.object(
            client, "_legacy_live_file_lookup", return_value=None
        ):
            client._get("/darkpools/ticker", {"ticker": "SPY", "window": "252"})

        self.assertTrue(mock_session.get.called)
        _, kwargs = mock_session.get.call_args
        self.assertEqual(
            kwargs["headers"].get("Authorization"), "Bearer session_jwt_dummy"
        )
        self.assertNotIn("Cookie", kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
