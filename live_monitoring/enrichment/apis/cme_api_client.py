"""
CME Group API Client

Uses CME Group OAuth2 Client Credentials flow for authentication.

Authentication (OAuth2):
- CME_AUTH_URL: OAuth token endpoint (e.g., https://auth.cmegroup.com/oauth2/token)
- CME_API_ID: Your CME API client ID
- CME_API_PASSWORD: Your CME API client secret

The client acquires a Bearer token via Basic Auth at the OAuth endpoint,
then uses that token for subsequent API calls.

CME API Documentation:
- https://www.cmegroup.com/confluence/display/EPICSANDBOX/CME+Data+Mine+API
"""

import logging
import json
import os
import base64
import time
from typing import Optional, Dict, Any
from datetime import datetime

try:
    from live_monitoring.enrichment.apis._http import get_session
except ImportError:
    import requests
    def get_session():
        return requests

logger = logging.getLogger(__name__)


class CMEAPIClient:
    """
    CME Group API Client for FedWatch data.
    
    Uses OAuth2 Client Credentials flow:
    1. POST to CME_AUTH_URL with Basic Auth (api_id:password)
    2. Receive Bearer token
    3. Use Bearer token for subsequent API calls
    
    Token auto-refresh when expired.
    """
    
    # CME API base URLs
    BASE_URL = "https://www.cmegroup.com"
    FEDWATCH_ENDPOINT = f"{BASE_URL}/CmeWS/mvc/FedWatchTool/FedWatch"
    FEDWATCH_PROBABILITIES = f"{BASE_URL}/CmeWS/mvc/FedWatchTool/FedWatch/probabilities"
    
    def __init__(
        self,
        api_id: Optional[str] = None,
        api_password: Optional[str] = None,
        auth_url: Optional[str] = None,
        credential_path: Optional[str] = None,
    ):
        """
        Initialize CME API Client with OAuth2.
        
        Args:
            api_id: CME API ID (client_id)
            api_password: CME API Password (client_secret)
            auth_url: OAuth2 token endpoint
            credential_path: Path to JSON file with credentials
        """
        # OAuth2 credentials
        self.api_id = api_id or os.getenv('CME_API_ID', '')
        self.api_password = api_password or os.getenv('CME_API_PASSWORD', '')
        self.auth_url = auth_url or os.getenv('CME_AUTH_URL', '')
        
        # Legacy support
        self.token = os.getenv('CME_API_TOKEN', '')
        self.access_code = os.getenv('CME_ACCESS_CODE', '')
        
        # OAuth token cache
        self._oauth_token: Optional[str] = None
        self._oauth_expires_at: float = 0.0
        
        # Load from file if provided
        if credential_path and os.path.exists(credential_path):
            self._load_credentials_from_file(credential_path)
        
        # Generate auth header (legacy)
        self.auth_header = self._generate_auth_header()
        
        logger.info("🏦 CME API Client initialized")
        if self.api_id:
            logger.info(f"   API ID present: {len(self.api_id) > 0}")
        if self.auth_url:
            logger.info(f"   OAuth URL present: {len(self.auth_url) > 0}")

    # ══════════════════════════════════════════════════════════════════════════
    # OAuth2 Client Credentials Flow
    # ══════════════════════════════════════════════════════════════════════════

    def _acquire_oauth_token(self) -> Optional[str]:
        """
        Acquire OAuth2 Bearer token using client credentials flow.
        
        POST to CME_AUTH_URL with:
        - Authorization: Basic base64(api_id:api_password)
        - Body: grant_type=client_credentials
        
        Returns:
            Bearer token string or None on failure.
        """
        if not self.auth_url or not self.api_id or not self.api_password:
            logger.debug("CME OAuth credentials incomplete — skipping OAuth")
            return None

        try:
            credentials = f"{self.api_id}:{self.api_password}"
            encoded = base64.b64encode(credentials.encode()).decode()
            
            headers = {
                "Authorization": f"Basic {encoded}",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            payload = {"grant_type": "client_credentials"}

            r = get_session().post(
                self.auth_url,
                headers=headers,
                data=payload,
                timeout=15,
            )

            if r.status_code == 200:
                data = r.json()
                token = data.get("access_token")
                expires_in = int(data.get("expires_in", 3600))
                if token:
                    self._oauth_token = token
                    self._oauth_expires_at = time.time() + expires_in - 60
                    logger.info(f"🔐 CME OAuth token acquired (expires in {expires_in}s)")
                    return token
            else:
                logger.warning(f"CME OAuth failed: HTTP {r.status_code}")
                
        except Exception as exc:
            logger.warning(f"CME OAuth error: {exc}")
            
        return None

    def _get_oauth_token(self) -> Optional[str]:
        """Get valid OAuth token, refreshing if expired."""
        if self._oauth_token and time.time() < self._oauth_expires_at:
            return self._oauth_token
        return self._acquire_oauth_token()

    def _oauth_headers(self) -> Dict[str, str]:
        """Get headers with OAuth Bearer token (if available)."""
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "CME-API-Client/2.0",
        }
        
        token = self._get_oauth_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif self.auth_header:
            headers["Authorization"] = self.auth_header
            
        if self.api_id:
            headers["X-CME-API-ID"] = self.api_id
        if self.access_code:
            headers["X-CME-ACCESS-CODE"] = self.access_code
            
        return headers

    def test_oauth(self) -> Dict[str, Any]:
        """
        Test OAuth token acquisition and return status.
        Returns dict with success, token_acquired, expires_in, http_status.
        """
        result = {
            "success": False,
            "token_acquired": False,
            "expires_in": 0,
            "http_status": 0,
            "auth_url": bool(self.auth_url),
            "api_id": bool(self.api_id),
            "api_password": bool(self.api_password),
        }
        
        if not self.auth_url:
            result["error"] = "CME_AUTH_URL not set"
            return result
            
        token = self._acquire_oauth_token()
        if token:
            result["success"] = True
            result["token_acquired"] = True
            result["expires_in"] = int(self._oauth_expires_at - time.time())
            result["http_status"] = 200
        else:
            result["error"] = "Token acquisition failed"
            
        return result
    
    def _load_credentials_from_file(self, path: str):
        """Load credentials from JSON file"""
        try:
            with open(path, 'r') as f:
                creds = json.load(f)
            
            self.api_id = creds.get('api_id') or creds.get('API_ID')
            self.token = creds.get('token') or creds.get('TOKEN')
            self.access_code = creds.get('access_code') or creds.get('ACCESS_CODE')
            
            if not all([self.api_id, self.token, self.access_code]):
                logger.error(f"Missing credentials in {path}. Need: api_id, token, access_code")
            else:
                logger.info(f"✅ Loaded credentials from {path}")
                
        except Exception as e:
            logger.error(f"Failed to load credentials from {path}: {e}")
    
    def _generate_auth_header(self) -> Optional[str]:
        """
        Generate CME API authentication header.
        
        CME typically uses Basic Auth or custom header format:
        - Basic Auth: base64(api_id:token)
        - Or custom header with API ID, Token, Access Code
        """
        if not all([self.api_id, self.token]):
            return None
        
        try:
            # Method 1: Basic Auth (API ID:Token)
            credentials = f"{self.api_id}:{self.token}"
            encoded = base64.b64encode(credentials.encode()).decode()
            return f"Basic {encoded}"
        except Exception as e:
            logger.error(f"Failed to generate auth header: {e}")
            return None
    
    def get_fedwatch_probabilities(self, meeting_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Get FedWatch probability data.
        
        Args:
            meeting_date: FOMC meeting date (YYYY-MM-DD). If None, gets current probabilities.
        
        Returns:
            Dictionary with probability data or None if failed
        """
        try:
            # Build URL
            url = self.FEDWATCH_PROBABILITIES
            if meeting_date:
                url += f"?meetingDate={meeting_date}"
            
            # Use OAuth headers (falls back to legacy if OAuth unavailable)
            headers = self._oauth_headers()
            
            # Make request using shared session
            response = get_session().get(url, headers=headers, timeout=10)
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    logger.info(f"✅ Fetched FedWatch probabilities")
                    return data
                except json.JSONDecodeError:
                    # May be HTML or other format
                    logger.warning(f"Response is not JSON: {response.text[:200]}")
                    return None
            else:
                logger.warning(f"⚠️ FedWatch API returned {response.status_code}: {response.text[:200]}")
                return None
                
        except Exception as e:
            logger.error(f"Failed to fetch FedWatch probabilities: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def get_fedwatch_tool_data(self) -> Optional[Dict[str, Any]]:
        """
        Get FedWatch tool data (full tool state).
        
        Returns:
            Dictionary with FedWatch tool data or None if failed
        """
        try:
            url = self.FEDWATCH_ENDPOINT
            
            # Use OAuth headers (falls back to legacy if OAuth unavailable)
            headers = self._oauth_headers()
            
            response = get_session().get(url, headers=headers, timeout=10)
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    logger.info(f"✅ Fetched FedWatch tool data")
                    return data
                except json.JSONDecodeError:
                    logger.warning(f"Response is not JSON: {response.text[:200]}")
                    return None
            else:
                logger.warning(f"⚠️ FedWatch API returned {response.status_code}: {response.text[:200]}")
                return None
                
        except Exception as e:
            logger.error(f"Failed to fetch FedWatch tool data: {e}")
            return None
    
    def parse_fedwatch_probabilities(self, data: Dict[str, Any]) -> Dict[str, float]:
        """
        Parse FedWatch probability data into a clean format.
        
        Returns:
            Dictionary with rate change probabilities
            Example: {
                'cut_25bp': 89.0,
                'cut_50bp': 10.0,
                'hold': 1.0,
                'hike_25bp': 0.0
            }
        """
        try:
            probabilities = {}
            
            # CME FedWatch typically returns data in this format:
            # {
            #   "meetingDate": "2025-01-29",
            #   "probabilities": [
            #     {"rateChange": "-50", "probability": 10.0},
            #     {"rateChange": "-25", "probability": 89.0},
            #     {"rateChange": "0", "probability": 1.0}
            #   ]
            # }
            
            if 'probabilities' in data:
                for prob in data['probabilities']:
                    rate_change = prob.get('rateChange', '0')
                    prob_value = prob.get('probability', 0.0)
                    
                    # Map rate changes to keys
                    if rate_change == '-50':
                        probabilities['cut_50bp'] = prob_value
                    elif rate_change == '-25':
                        probabilities['cut_25bp'] = prob_value
                    elif rate_change == '0':
                        probabilities['hold'] = prob_value
                    elif rate_change == '25':
                        probabilities['hike_25bp'] = prob_value
                    elif rate_change == '50':
                        probabilities['hike_50bp'] = prob_value
            
            return probabilities
            
        except Exception as e:
            logger.error(f"Failed to parse FedWatch probabilities: {e}")
            return {}
    
    def get_cut_probability(self, meeting_date: Optional[str] = None) -> Optional[float]:
        """
        Get the probability of a rate cut (25bp or 50bp combined).
        
        Returns:
            Combined probability of rate cut (0-100) or None if failed
        """
        data = self.get_fedwatch_probabilities(meeting_date)
        if not data:
            return None
        
        probs = self.parse_fedwatch_probabilities(data)
        
        cut_prob = (
            probs.get('cut_50bp', 0.0) +
            probs.get('cut_25bp', 0.0)
        )
        
        return cut_prob if cut_prob > 0 else None
