"""
Prove StockgridClient Pro auth header selection.

- JWT (starts with eyJ) → Authorization: Bearer
- True cookie strings → Cookie header
- Prefer AXLFI_ACCESS_TOKEN over SESSION_COOKIE / PRO_COOKIE
Never asserts on real JWT contents beyond test fixtures. Never prints secrets.
"""

import os
import unittest
from unittest.mock import MagicMock, patch

from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient

_JWT_A = "eyJhbGciOiJFUzI1NiIsInR5cCI6IkpXVCJ9.aaa.sig"
_JWT_B = "eyJhbGciOiJFUzI1NiIsInR5cCI6IkpXVCJ9.bbb.sig"
_COOKIE = "sb-access-token=not-a-jwt; Path=/; HttpOnly"


class TestAxlfiSessionBearer(unittest.TestCase):
    _ENV_KEYS = ("AXLFI_ACCESS_TOKEN", "AXLFI_SESSION_COOKIE", "AXLFI_PRO_COOKIE")

    def tearDown(self):
        for key in self._ENV_KEYS:
            os.environ.pop(key, None)

    def test_no_auth_when_env_unset(self):
        for key in self._ENV_KEYS:
            os.environ.pop(key, None)
        headers = StockgridClient()._request_headers()
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)

    def test_access_token_preferred_over_session_cookie(self):
        os.environ["AXLFI_ACCESS_TOKEN"] = _JWT_A
        os.environ["AXLFI_SESSION_COOKIE"] = _JWT_B
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), f"Bearer {_JWT_A}")
        self.assertNotIn("Cookie", headers)

    def test_session_jwt_auto_bearer(self):
        """JWT stuffed into SESSION_COOKIE still becomes Bearer (Cloud Env inject)."""
        os.environ["AXLFI_SESSION_COOKIE"] = _JWT_A
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), f"Bearer {_JWT_A}")
        self.assertNotIn("Cookie", headers)

    def test_session_token_preferred_over_pro(self):
        os.environ["AXLFI_SESSION_COOKIE"] = _JWT_A
        os.environ["AXLFI_PRO_COOKIE"] = _JWT_B
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), f"Bearer {_JWT_A}")
        self.assertNotIn("Cookie", headers)

    def test_pro_token_fallback(self):
        os.environ.pop("AXLFI_ACCESS_TOKEN", None)
        os.environ.pop("AXLFI_SESSION_COOKIE", None)
        os.environ["AXLFI_PRO_COOKIE"] = _JWT_A
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), f"Bearer {_JWT_A}")

    def test_true_cookie_string_uses_cookie_header(self):
        os.environ["AXLFI_SESSION_COOKIE"] = _COOKIE
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Cookie"), _COOKIE)
        self.assertNotIn("Authorization", headers)

    def test_strips_bearer_prefix_if_pasted(self):
        os.environ["AXLFI_SESSION_COOKIE"] = f"Bearer {_JWT_A}"
        headers = StockgridClient()._request_headers()
        self.assertEqual(headers.get("Authorization"), f"Bearer {_JWT_A}")

    @patch("live_monitoring.enrichment.apis.stockgrid_client.get_session")
    def test_outgoing_get_includes_authorization_bearer(self, mock_get_session):
        os.environ["AXLFI_SESSION_COOKIE"] = _JWT_A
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
            kwargs["headers"].get("Authorization"), f"Bearer {_JWT_A}"
        )
        self.assertNotIn("Cookie", kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
