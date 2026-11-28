#!/usr/bin/env python3
"""
LIVE DP probe — SPY + QQQ + IWM via Authorization Bearer.

Rules:
  - Never print JWT/cookie values (bool + len only)
  - Pro path uses Authorization: Bearer from AXLFI_SESSION_COOKIE / AXLFI_PRO_COOKIE
  - SELLABLE=Y only if all three return HTTP 200 with LIVE freshness
  - Writes /opt/cursor/artifacts/LIVE_DP_PROBE_<UTC>.json (no secrets)
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ARTIFACTS_DIR = Path("/opt/cursor/artifacts")
TICKERS = ("SPY", "QQQ", "IWM")


def _len_only(name: str) -> Dict[str, Any]:
    v = (os.environ.get(name) or "").strip()
    return {"present": bool(v), "len": len(v)}


def _envfile_len(name: str) -> Dict[str, Any]:
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return {"present": False, "len": 0, "file_exists": False}
    for line in env_path.read_text(errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, val = s.partition("=")
        if k.strip() == name:
            v = val.strip().strip('"').strip("'")
            return {"present": bool(v), "len": len(v), "file_exists": True}
    return {"present": False, "len": 0, "file_exists": True}


def _token() -> Optional[str]:
    for key in ("AXLFI_SESSION_COOKIE", "AXLFI_PRO_COOKIE"):
        val = (os.environ.get(key) or "").strip()
        if val:
            if val.lower().startswith("bearer "):
                val = val[7:].strip()
            if val:
                return val
    return None


def _classify(http_status: Optional[int], source: Optional[str], paywall: bool, has_series: bool) -> str:
    if paywall or http_status == 403:
        return "PAYWALL"
    if http_status == 200 and source in ("live", "browser") and has_series and not paywall:
        return "LIVE"
    if source in ("disk", "repo", "legacy"):
        return "CACHE"
    if http_status is None and not has_series:
        return "NO_DATA"
    return "CACHE" if has_series else "FAIL"


def _probe_one(client, symbol: str) -> Dict[str, Any]:
    raw = None
    err = None
    try:
        raw = client.get_ticker_detail_raw(symbol, window=10)
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    meta = dict(getattr(client, "last_fetch_meta", {}) or {})
    http_status = meta.get("http_status")
    source = meta.get("source")
    paywall = bool(meta.get("paywall"))
    as_of = None
    state_keys = []
    summary_keys = []
    has_series = False
    if isinstance(raw, dict):
        state_keys = sorted(list(raw.keys())[:40])
        dp = raw.get("individual_dark_pool_position_data") or {}
        if isinstance(dp, dict):
            summary_keys = sorted(list(dp.keys())[:20])
            dates = dp.get("dates") or []
            positions = dp.get("dp_position") or []
            has_series = bool(dates) and bool(positions)
            as_of = raw.get("as_of_date") or (dates[-1] if dates else None)
        if as_of is not None:
            as_of = str(as_of)[:10]
    freshness = _classify(http_status, source, paywall, has_series)
    return {
        "ticker": symbol,
        "http_status": http_status,
        "as_of": as_of,
        "state_keys": state_keys,
        "summary_keys": summary_keys,
        "data_freshness": freshness,
        "source": source,
        "paywall": paywall,
        "has_dp_series": has_series,
        "error": err,
    }


def _direct_http_probe(symbol: str, token: Optional[str]) -> Dict[str, Any]:
    """Direct requests probe — Authorization Bearer only when token present."""
    import requests

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Referer": "https://axlfi.com/darkpools",
        "Origin": "https://axlfi.com",
    }
    auth_mode = "none"
    if token:
        headers["Authorization"] = f"Bearer {token}"
        auth_mode = "Authorization_Bearer"
    url = "https://axlfi.com/api/darkpools/ticker"
    try:
        r = requests.get(url, headers=headers, params={"ticker": symbol, "window": 10}, timeout=25)
        detail = None
        body_keys = []
        as_of = None
        has_series = False
        try:
            body = r.json()
            if isinstance(body, dict):
                detail = body.get("detail")
                body_keys = sorted(list(body.keys())[:40])
                dp = body.get("individual_dark_pool_position_data") or {}
                if isinstance(dp, dict):
                    dates = dp.get("dates") or []
                    positions = dp.get("dp_position") or []
                    has_series = bool(dates) and bool(positions)
                    as_of = body.get("as_of_date") or (dates[-1] if dates else None)
                    if as_of is not None:
                        as_of = str(as_of)[:10]
        except Exception:
            body = None
        paywall = r.status_code == 403 or (
            isinstance(detail, str) and "pro" in detail.lower()
        )
        if r.status_code == 200 and has_series and not paywall:
            freshness = "LIVE"
        elif paywall:
            freshness = "PAYWALL"
        else:
            freshness = "FAIL"
        return {
            "ticker": symbol,
            "http_status": r.status_code,
            "as_of": as_of,
            "state_keys": body_keys,
            "summary_keys": [],
            "data_freshness": freshness,
            "auth_mode": auth_mode,
            "paywall": paywall,
            "has_dp_series": has_series,
            "detail_present": bool(detail),
            # never include detail text if it might leak; bool only
        }
    except Exception as exc:
        return {
            "ticker": symbol,
            "http_status": None,
            "as_of": None,
            "state_keys": [],
            "summary_keys": [],
            "data_freshness": "FAIL",
            "auth_mode": auth_mode,
            "paywall": False,
            "has_dp_series": False,
            "error": f"{type(exc).__name__}",
        }


def main() -> int:
    session = _len_only("AXLFI_SESSION_COOKIE")
    pro = _len_only("AXLFI_PRO_COOKIE")
    session_file = _envfile_len("AXLFI_SESSION_COOKIE")
    pro_file = _envfile_len("AXLFI_PRO_COOKIE")
    cookie_env_present = session["present"] or pro["present"]
    cookie_env_len = session["len"] if session["present"] else (pro["len"] if pro["present"] else 0)

    print("cookie_env_present", cookie_env_present, "len", cookie_env_len)
    print("AXLFI_SESSION_COOKIE present", session["present"], "len", session["len"])
    print("AXLFI_PRO_COOKIE present", pro["present"], "len", pro["len"])
    print("dotenv SESSION present", session_file["present"], "len", session_file["len"])
    print("dotenv PRO present", pro_file["present"], "len", pro_file["len"])

    token = _token()
    # Prefer StockgridClient (Bearer-wired) + also record direct HTTP for gate evidence
    from live_monitoring.enrichment.apis.stockgrid_client import StockgridClient

    client = StockgridClient(cache_ttl=0, max_retries=1)
    # Confirm auth header shape without printing token
    hdrs = client._request_headers()
    has_bearer = bool(hdrs.get("Authorization", "").startswith("Bearer "))
    has_cookie_hdr = "Cookie" in hdrs
    print("auth_header_mode", "Authorization_Bearer" if has_bearer else "none")
    print("cookie_header_attached", has_cookie_hdr)

    direct = [_direct_http_probe(t, token) for t in TICKERS]
    via_client = [_probe_one(client, t) for t in TICKERS]

    # LIVE vs CACHE rule
    live_rule = (
        "LIVE iff HTTP 200 + Authorization Bearer Pro + source=live + has_dp_series "
        "and not paywall; CACHE if disk/repo/legacy fallback; PAYWALL if 403/missing JWT"
    )
    all_live = all(p.get("data_freshness") == "LIVE" and p.get("http_status") == 200 for p in direct)
    live_vs_cache = "LIVE" if all_live else (
        "PAYWALL" if any(p.get("data_freshness") == "PAYWALL" for p in direct) else "CACHE_OR_FAIL"
    )

    sellable = bool(all_live and cookie_env_present and has_bearer)
    blocker = None
    if not cookie_env_present:
        blocker = "HARD_BLOCK — AXLFI_SESSION_COOKIE/AXLFI_PRO_COOKIE missing (len=0); Pro darkpools not authorized"
    elif not all_live:
        statuses = {p["ticker"]: p.get("http_status") for p in direct}
        blocker = f"HARD_BLOCK — DP not LIVE for all tickers; statuses={statuses}; mode={live_vs_cache}"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifact = {
        "artifact": f"LIVE_DP_PROBE_{stamp}",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "auth": {
            "mode": "Authorization_Bearer" if has_bearer else "none",
            "cookie_header_attached": has_cookie_hdr,
            "cookie_env_present": cookie_env_present,
            "cookie_env_len": cookie_env_len,
            "AXLFI_SESSION_COOKIE": {"present": session["present"], "len": session["len"]},
            "AXLFI_PRO_COOKIE": {"present": pro["present"], "len": pro["len"]},
            "dotenv": {
                "AXLFI_SESSION_COOKIE": session_file,
                "AXLFI_PRO_COOKIE": pro_file,
            },
        },
        "probes_direct": direct,
        "probes_stockgrid_client": via_client,
        "live_vs_cache": live_vs_cache,
        "live_vs_cache_rule": live_rule,
        "sellable": sellable,
        "SELLABLE": "Y" if sellable else "N",
        "blocker": blocker,
        "gates": {
            "cookie_env_present": "Y" if cookie_env_present else "N",
            "DP_SPY": direct[0].get("http_status"),
            "DP_QQQ": direct[1].get("http_status"),
            "DP_+1": {"ticker": "IWM", "http_status": direct[2].get("http_status")},
            "LIVE_vs_CACHE": live_vs_cache,
            "SELLABLE": "Y" if sellable else "N",
        },
    }

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    out = ARTIFACTS_DIR / f"LIVE_DP_PROBE_{stamp}.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
    print("ARTIFACT", str(out))
    print("SELLABLE", "Y" if sellable else "N")
    print("LIVE_vs_CACHE", live_vs_cache)
    for p in direct:
        print(
            "PROBE",
            p["ticker"],
            "http",
            p.get("http_status"),
            "freshness",
            p.get("data_freshness"),
            "as_of",
            p.get("as_of"),
        )
    return 0 if sellable else 1


if __name__ == "__main__":
    sys.exit(main())
