"""
CME Group API Client — FedWatch Realtime REST API Integration

Uses CME Group OAuth2 Client Credentials flow for authentication.

Authentication (OAuth2):
- CME_AUTH_URL: OAuth token endpoint (e.g., https://auth.cmegroup.com/oauth2/token)
- CME_API_ID: Your CME API client ID
- CME_API_PASSWORD: Your CME API client secret

The client acquires a Bearer token via Basic Auth at the OAuth endpoint,
then uses that token for subsequent API calls.

CME FedWatch API Endpoints:
- GET /forecasts/latest   → Current rate probabilities for next meeting
- GET /meetings/future    → Future FOMC meeting schedule
- GET /meetings/history   → Historical rate decisions

CME API Documentation:
- https://www.cmegroup.com/confluence/display/EPICSANDBOX/CME+Data+Mine+API
"""

import logging
import json
import os
import base64
import time
import re
from typing import Optional, Dict, Any, List
from datetime import datetime
from dataclasses import dataclass, field, asdict

try:
    from live_monitoring.enrichment.apis._http import get_session
except ImportError:
    import requests
    def get_session():
        return requests

logger = logging.getLogger(__name__)


@dataclass
class FedWatchData:
    """
    FedWatch probability data contract.
    
    Fields:
        meeting_date: Next FOMC meeting date (YYYY-MM-DD)
        current_rate_range: Current target rate range (e.g., "5.25-5.50")
        current_rate_low: Lower bound of current range (e.g., 5.25)
        current_rate_high: Upper bound of current range (e.g., 5.50)
        p_cut_50: Probability of 50bp cut (0-100)
        p_cut_25: Probability of 25bp cut (0-100)
        p_hold: Probability of no change (0-100)
        p_hike_25: Probability of 25bp hike (0-100)
        p_hike_50: Probability of 50bp hike (0-100)
        total_cuts_priced: Total cuts priced by year-end (in bps)
        source: Data source identifier
        timestamp: ISO timestamp of data fetch
    """
    meeting_date: str = ""
    meeting_label: str = ""
    current_rate_range: str = ""
    current_rate_low: float = 0.0
    current_rate_high: float = 0.0
    p_cut_50: float = 0.0
    p_cut_25: float = 0.0
    p_hold: float = 0.0
    p_hike_25: float = 0.0
    p_hike_50: float = 0.0
    total_cuts_priced: float = 0.0
    source: str = "cme_realtime"
    timestamp: str = ""
    raw_response: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
    @property
    def dominant_probability(self) -> str:
        """Return the most likely scenario."""
        probs = {
            "cut_50": self.p_cut_50,
            "cut_25": self.p_cut_25,
            "hold": self.p_hold,
            "hike_25": self.p_hike_25,
            "hike_50": self.p_hike_50,
        }
        return max(probs, key=probs.get)
    
    @property
    def cut_probability(self) -> float:
        """Combined probability of any cut."""
        return self.p_cut_25 + self.p_cut_50
    
    @property
    def hike_probability(self) -> float:
        """Combined probability of any hike."""
        return self.p_hike_25 + self.p_hike_50


class CMEAPIClient:
    """
    CME Group API Client for FedWatch Realtime REST API.
    
    Uses OAuth2 Client Credentials flow:
    1. POST to CME_AUTH_URL with Basic Auth (api_id:password)
    2. Receive Bearer token
    3. Use Bearer token for subsequent API calls
    
    Token auto-refresh when expired.
    
    CME FedWatch Realtime API Endpoints:
    - GET /forecasts/latest   → Current rate probabilities
    - GET /meetings/future    → Upcoming FOMC meetings
    - GET /meetings/history   → Historical rate decisions
    """
    
    # CME API base URLs
    BASE_URL = "https://www.cmegroup.com"
    FEDWATCH_ENDPOINT = f"{BASE_URL}/CmeWS/mvc/FedWatchTool/FedWatch"
    FEDWATCH_PROBABILITIES = f"{BASE_URL}/CmeWS/mvc/FedWatchTool/FedWatch/probabilities"
    
    # CME FedWatch Realtime REST API base URL (from environment or default)
    FEDWATCH_API_BASE = os.getenv("CME_FEDWATCH_BASE_URL", "https://markets.api.cmegroup.com/fedwatch_rt/v1")
    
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
        self.auth_url = auth_url or os.getenv('CME_AUTH_URL', 'https://auth.cmegroup.com/as/token.oauth2')
        self.FEDWATCH_API_BASE = os.getenv('CME_FEDWATCH_BASE_URL', 'https://markets.api.cmegroup.com/fedwatch_rt/v1').rstrip('/')
        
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

    # ══════════════════════════════════════════════════════════════════════════
    # CME FedWatch Realtime REST API Endpoints
    # ══════════════════════════════════════════════════════════════════════════

    def _parse_rate_range(self, rate_str: str) -> tuple:
        """
        Parse CME rate range string (e.g., "375-400") to decimal (3.75, 4.00).
        
        Args:
            rate_str: Rate string like "375-400" or "5.25-5.50"
            
        Returns:
            Tuple of (low, high) as floats
        """
        if not rate_str:
            return (0.0, 0.0)
        
        try:
            # Handle different formats: "375-400" or "5.25-5.50"
            parts = rate_str.replace(" ", "").split("-")
            if len(parts) != 2:
                return (0.0, 0.0)
            
            low_str, high_str = parts
            
            # If values are integers > 100, they're in basis points format (375 = 3.75%)
            low = float(low_str)
            high = float(high_str)
            
            if low > 100:
                low = low / 100.0
            if high > 100:
                high = high / 100.0
                
            return (round(low, 4), round(high, 4))
        except Exception as e:
            logger.warning(f"Failed to parse rate range '{rate_str}': {e}")
            return (0.0, 0.0)

    def get_forecasts_latest(self) -> Optional[Dict[str, Any]]:
        """
        GET /forecasts/latest — Current rate probabilities for next FOMC meeting.
        
        CME FedWatch Realtime REST API endpoint.
        
        Returns:
            Dict with probability data or None if failed.
        """
        url = f"{self.FEDWATCH_API_BASE}/forecasts/latest"
        headers = self._oauth_headers()
        
        try:
            r = get_session().get(url, headers=headers, timeout=12)
            
            if r.status_code == 200:
                data = r.json()
                logger.info("✅ CME FedWatch /forecasts/latest fetched")
                return data
            elif r.status_code == 401:
                logger.warning("CME FedWatch API: 401 Unauthorized — check CME_API_ID/CME_API_PASSWORD")
                return None
            elif r.status_code == 403:
                logger.warning("CME FedWatch API: 403 Forbidden — check API subscription")
                return None
            else:
                logger.warning(f"CME /forecasts/latest: HTTP {r.status_code}")
                return None
        except Exception as exc:
            logger.warning(f"CME /forecasts/latest error: {exc}")
            return None

    def get_meetings_future(self) -> Optional[List[Dict[str, Any]]]:
        """
        GET /meetings/future — Future FOMC meeting schedule.
        
        CME FedWatch Realtime REST API endpoint.
        
        Returns:
            List of future meeting dicts or None if failed.
        """
        url = f"{self.FEDWATCH_API_BASE}/meetings/future"
        headers = self._oauth_headers()
        
        try:
            r = get_session().get(url, headers=headers, timeout=12)
            
            if r.status_code == 200:
                data = r.json()
                logger.info(f"✅ CME FedWatch /meetings/future fetched ({len(data) if isinstance(data, list) else 1} meetings)")
                return data if isinstance(data, list) else [data]
            else:
                logger.warning(f"CME /meetings/future: HTTP {r.status_code}")
                return None
        except Exception as exc:
            logger.warning(f"CME /meetings/future error: {exc}")
            return None

    def get_meetings_history(self) -> Optional[List[Dict[str, Any]]]:
        """
        GET /meetings/history — Historical FOMC rate decisions.
        
        CME FedWatch Realtime REST API endpoint.
        
        Returns:
            List of historical meeting dicts or None if failed.
        """
        url = f"{self.FEDWATCH_API_BASE}/meetings/history"
        headers = self._oauth_headers()
        
        try:
            r = get_session().get(url, headers=headers, timeout=12)
            
            if r.status_code == 200:
                data = r.json()
                logger.info(f"✅ CME FedWatch /meetings/history fetched")
                return data if isinstance(data, list) else [data]
            else:
                logger.warning(f"CME /meetings/history: HTTP {r.status_code}")
                return None
        except Exception as exc:
            logger.warning(f"CME /meetings/history error: {exc}")
            return None

    def get_fedwatch_data(self) -> Optional[FedWatchData]:
        """
        Get FedWatch probability data as a FedWatchData contract.
        
        Primary method for FedWatch integration. Tries CME Realtime REST API first,
        then falls back to legacy FedWatch endpoints.
        
        Returns:
            FedWatchData with current probabilities or None if all sources fail.
        """
        now_iso = datetime.utcnow().isoformat() + "Z"
        
        # Try CME Realtime REST API first
        forecast = self.get_forecasts_latest()
        if forecast:
            try:
                # Official CME /fedwatch_rt/v1/forecasts/latest payload:
                # {"payload": [{"calculationTimestamp": "...", "currentReportingRt": "375-400",
                #   "productCode": ["ZQZ6"], "meetingDt": "2026-12-09", "reportingDt": "2026-11-27",
                #   "rateRange": [{"lowerRt": 375, "upperRt": 400, "probability": 0.010924}, ...]}, ...]}
                payload = forecast.get("payload") if isinstance(forecast, dict) else None
                if isinstance(payload, list) and payload:
                    first = payload[0]
                    meeting_date = first.get("meetingDt", "")
                    cur_str = first.get("currentReportingRt", "")
                    parts = [float(x) for x in cur_str.split("-") if x.strip()]
                    cur_lo_bps = parts[0] if len(parts) == 2 else 375.0
                    cur_hi_bps = parts[1] if len(parts) == 2 else 400.0
                    rate_low = cur_lo_bps / 100.0
                    rate_high = cur_hi_bps / 100.0
                    cur_mid_bps = (cur_lo_bps + cur_hi_bps) / 2.0

                    p_cut_50 = p_cut_25 = p_hold = p_hike_25 = p_hike_50 = 0.0
                    for rr in first.get("rateRange", []):
                        lo = float(rr.get("lowerRt", cur_lo_bps))
                        prob_pct = float(rr.get("probability", 0.0)) * 100.0
                        diff_bps = round(lo - cur_lo_bps)
                        if diff_bps <= -50:
                            p_cut_50 += prob_pct
                        elif diff_bps == -25:
                            p_cut_25 += prob_pct
                        elif diff_bps == 0:
                            p_hold += prob_pct
                        elif diff_bps == 25:
                            p_hike_25 += prob_pct
                        elif diff_bps >= 50:
                            p_hike_50 += prob_pct

                    # Compute cumulative cuts/hikes priced by final meeting in payload
                    last_mtg = payload[-1]
                    last_expected_mid_bps = sum(
                        ((float(rr["lowerRt"]) + float(rr["upperRt"])) / 2.0) * float(rr["probability"])
                        for rr in last_mtg.get("rateRange", [])
                    ) or cur_mid_bps
                    # Positive = net cuts in bps, Negative = net hikes in bps
                    total_cuts = round(cur_mid_bps - last_expected_mid_bps, 1)

                    return FedWatchData(
                        meeting_date=meeting_date,
                        meeting_label=meeting_date,
                        current_rate_range=f"{rate_low:.2f}-{rate_high:.2f}",
                        current_rate_low=rate_low,
                        current_rate_high=rate_high,
                        p_cut_50=round(p_cut_50, 2),
                        p_cut_25=round(p_cut_25, 2),
                        p_hold=round(p_hold, 2),
                        p_hike_25=round(p_hike_25, 2),
                        p_hike_50=round(p_hike_50, 2),
                        total_cuts_priced=total_cuts,
                        source="cme_fedwatch_realtime_api",
                        timestamp=first.get("calculationTimestamp") or now_iso,
                        raw_response=forecast,
                    )

                meeting_date = forecast.get("meetingDate", forecast.get("meeting_date", ""))
                meeting_label = forecast.get("meetingLabel", forecast.get("meeting_label", ""))
                current_rate = forecast.get("currentRate", forecast.get("current_rate", ""))
                rate_low, rate_high = self._parse_rate_range(current_rate)
                
                # Parse probabilities
                probs_list = forecast.get("probabilities", [])
                p_cut_50, p_cut_25, p_hold, p_hike_25, p_hike_50 = 0.0, 0.0, 0.0, 0.0, 0.0
                
                for prob_item in probs_list:
                    change = str(prob_item.get("change", prob_item.get("rateChange", "0")))
                    prob_val = float(prob_item.get("probability", 0.0))
                    
                    if change in ["-50", "-0.50"]:
                        p_cut_50 = prob_val
                    elif change in ["-25", "-0.25"]:
                        p_cut_25 = prob_val
                    elif change in ["0", "0.00"]:
                        p_hold = prob_val
                    elif change in ["25", "0.25", "+25"]:
                        p_hike_25 = prob_val
                    elif change in ["50", "0.50", "+50"]:
                        p_hike_50 = prob_val
                
                # Calculate total cuts priced (simple estimate)
                total_cuts = (p_cut_25 * 25 + p_cut_50 * 50 - p_hike_25 * 25 - p_hike_50 * 50) / 100.0
                
                return FedWatchData(
                    meeting_date=meeting_date,
                    meeting_label=meeting_label or meeting_date,
                    current_rate_range=current_rate,
                    current_rate_low=rate_low,
                    current_rate_high=rate_high,
                    p_cut_50=p_cut_50,
                    p_cut_25=p_cut_25,
                    p_hold=p_hold,
                    p_hike_25=p_hike_25,
                    p_hike_50=p_hike_50,
                    total_cuts_priced=round(total_cuts, 1),
                    source="cme_realtime_api",
                    timestamp=now_iso,
                    raw_response=forecast,
                )
            except Exception as parse_exc:
                logger.warning(f"Failed to parse CME Realtime response: {parse_exc}")
        
        # Fallback: try legacy FedWatch endpoint
        legacy_data = self.get_fedwatch_probabilities()
        if legacy_data:
            try:
                probs = self.parse_fedwatch_probabilities(legacy_data)
                meeting_date = legacy_data.get("meetingDate", "")
                
                return FedWatchData(
                    meeting_date=meeting_date,
                    meeting_label=meeting_date,
                    current_rate_range="",
                    current_rate_low=0.0,
                    current_rate_high=0.0,
                    p_cut_50=probs.get("cut_50bp", 0.0),
                    p_cut_25=probs.get("cut_25bp", 0.0),
                    p_hold=probs.get("hold", 0.0),
                    p_hike_25=probs.get("hike_25bp", 0.0),
                    p_hike_50=probs.get("hike_50bp", 0.0),
                    total_cuts_priced=0.0,
                    source="cme_legacy_api",
                    timestamp=now_iso,
                    raw_response=legacy_data,
                )
            except Exception as legacy_exc:
                logger.warning(f"Failed to parse legacy FedWatch response: {legacy_exc}")
        
        logger.warning("All CME FedWatch sources failed")
        return None
