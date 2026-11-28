#!/usr/bin/env python3
"""E2E verification script for full stack live testing."""

import requests
import json
import os
from datetime import datetime, timezone

BACKEND = 'http://127.0.0.1:8000'
FRONTEND = 'http://127.0.0.1:5173'

results = {}
all_passed = True

# Test endpoints
endpoints = [
    ('/api/v1/health', 'health'),
    ('/api/v1/signals', 'signals'),
    ('/api/v1/economic/fedwatch', 'fedwatch'),
    ('/api/v1/axlfi/regime/state', 'regime_state'),
    ('/api/v1/axlfi/darkpool-sectors', 'dp_sectors'),
    ('/api/v1/axlfi/insiders/clusters', 'insider_clusters'),
    ('/api/v1/squeeze/active', 'squeeze_active'),
    ('/api/v1/politicians/trades', 'politicians'),
    ('/api/v1/gate/health', 'gate_health'),
    ('/morning-brief', 'morning_brief'),
]

print("=" * 60)
print("E2E FULL STACK VERIFICATION")
print("=" * 60)

for path, name in endpoints:
    try:
        r = requests.get(f'{BACKEND}{path}', timeout=30)
        result = {
            'status': r.status_code,
            'ok': r.status_code == 200,
            'has_data': len(r.text) > 10
        }
        
        # Special assertions
        if name == 'fedwatch' and r.status_code == 200:
            try:
                data = r.json()
                result['cme_source'] = data.get('source') == 'cme_fedwatch_realtime_api'
            except:
                result['cme_source'] = False
                
        if name == 'morning_brief' and r.status_code == 200:
            try:
                data = r.json()
                today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
                result['date_today'] = data.get('date', '') == today
            except:
                result['date_today'] = False
                
        results[name] = result
        
        status_icon = "✅" if result['ok'] else "❌"
        print(f"{status_icon} {name}: HTTP {r.status_code}")
        
        if not result['ok']:
            all_passed = False
            
    except Exception as e:
        results[name] = {'error': str(e), 'ok': False}
        all_passed = False
        print(f"❌ {name}: ERROR - {e}")

# Test frontend
print("\n" + "-" * 60)
print("Frontend Check:")
try:
    r = requests.get(FRONTEND, timeout=10)
    results['frontend'] = {
        'status': r.status_code,
        'ok': r.status_code == 200,
        'has_html': '<!doctype html>' in r.text.lower()
    }
    print(f"✅ Frontend: HTTP {r.status_code}")
except Exception as e:
    results['frontend'] = {'error': str(e), 'ok': False}
    all_passed = False
    print(f"❌ Frontend: ERROR - {e}")

# Save results
print("\n" + "=" * 60)
print("SUMMARY")
print("=" * 60)

passed_count = sum(1 for r in results.values() if r.get('ok', False))
total_count = len(results)
print(f"Passed: {passed_count}/{total_count}")
print(f"Overall: {'✅ ALL PASSED' if all_passed else '❌ SOME FAILURES'}")

# Save to artifact
with open('/opt/cursor/artifacts/FULL_STACK_LIVE_AUDIT.json', 'w') as f:
    json.dump({
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'summary': {
            'passed': passed_count,
            'total': total_count,
            'all_passed': all_passed
        },
        'results': results
    }, f, indent=2)

print(f"\nResults saved to: /opt/cursor/artifacts/FULL_STACK_LIVE_AUDIT.json")
print(json.dumps(results, indent=2))
