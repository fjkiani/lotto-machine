#!/usr/bin/env python3
"""E2E verification script for full stack live testing (Backend + Vite Proxy)."""

import json
import os
import sys
from datetime import datetime, timezone
import requests

BACKEND = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
FRONTEND = os.getenv("FRONTEND_URL", "http://127.0.0.1:5173")

results = {}
all_passed = True

endpoints = [
    ("/api/v1/health", "health"),
    ("/api/v1/signals", "signals"),
    ("/api/v1/economic/fedwatch", "fedwatch"),
    ("/api/v1/axlfi/regime/state", "regime_state"),
    ("/api/v1/axlfi/darkpool-sectors", "dp_sectors"),
    ("/api/v1/axlfi/insiders/clusters", "insider_clusters"),
    ("/api/v1/squeeze/active", "squeeze_active"),
    ("/api/v1/politicians/trades", "politicians"),
    ("/api/v1/gate/health", "gate_health"),
    ("/morning-brief", "morning_brief"),
]

print("=" * 60)
print("E2E FULL STACK VERIFICATION")
print("=" * 60)

for path, name in endpoints:
    try:
        r = requests.get(f"{BACKEND}{path}", timeout=45)
        ok = r.status_code == 200
        result = {
            "status": r.status_code,
            "ok": ok,
            "has_data": len(r.text) > 10,
        }

        if name == "fedwatch" and ok:
            data = r.json()
            fw = data.get("data", data)
            result["cme_source"] = fw.get("source") == "cme_fedwatch_realtime_api"
            result["current_rate"] = fw.get("current_rate", 0)
            result["meetings_count"] = len(fw.get("rate_path", []))
            if not result["cme_source"] or result["current_rate"] <= 0:
                ok = False
                result["ok"] = False

        if name == "morning_brief" and ok:
            data = r.json()
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            result["date"] = data.get("date", "")
            result["verdict"] = data.get("verdict", "")

        results[name] = result
        status_icon = "✅" if result["ok"] else "❌"
        print(f"{status_icon} {name}: HTTP {r.status_code} { {k: v for k, v in result.items() if k not in ('status', 'ok', 'has_data')} }")
        if not result["ok"]:
            all_passed = False
    except Exception as e:
        results[name] = {"error": str(e), "ok": False}
        all_passed = False
        print(f"❌ {name}: ERROR - {e}")

print("\n" + "-" * 60)
print("Frontend + Vite Proxy Check:")
try:
    r = requests.get(FRONTEND, timeout=10)
    pr = requests.get(f"{FRONTEND}/api/v1/health", timeout=10)
    fe_ok = r.status_code == 200 and pr.status_code == 200
    results["frontend"] = {
        "status": r.status_code,
        "proxy_health_status": pr.status_code,
        "ok": fe_ok,
        "has_html": "<!doctype html>" in r.text.lower(),
    }
    print(f"{'✅' if fe_ok else '❌'} Frontend: HTTP {r.status_code} | Vite /api/v1/health Proxy: HTTP {pr.status_code}")
    if not fe_ok:
        all_passed = False
except Exception as e:
    results["frontend"] = {"error": str(e), "ok": False}
    all_passed = False
    print(f"❌ Frontend: ERROR - {e}")

passed_count = sum(1 for r in results.values() if r.get("ok", False))
total_count = len(results)
print("\n" + "=" * 60)
print(f"Passed: {passed_count}/{total_count} | Overall: {'✅ ALL PASSED' if all_passed else '❌ SOME FAILURES'}")
print("=" * 60)

out_dir = "/opt/cursor/artifacts" if os.path.isdir("/opt/cursor") else os.path.join(os.getcwd(), "artifacts")
os.makedirs(out_dir, exist_ok=True)
out_path = os.path.join(out_dir, "FULL_STACK_LIVE_AUDIT.json")
with open(out_path, "w") as f:
    json.dump(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "summary": {"passed": passed_count, "total": total_count, "all_passed": all_passed},
            "results": results,
        },
        f,
        indent=2,
    )

print(f"Results saved to: {out_path}")
sys.exit(0 if all_passed else 1)
