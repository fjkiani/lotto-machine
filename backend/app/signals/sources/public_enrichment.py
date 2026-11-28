"""
PUBLIC (no Pro) AXLFI enrichment for HF signal pack path.

Uses StockgridClient methods from #16/#20 — does NOT re-implement walls.
Darkpools are NEVER labeled LIVE here (Pro-only; fail-closed elsewhere).
Insiders are Pro fail-closed — never counted as public LIVE.

Honesty:
  LIVE — HTTP 200 + non-empty payload + not paywall (PUBLIC endpoints only)
  HARD_BLOCK / PAYWALL_FALLBACK — non-200, empty, or Pro-gated (never invent numbers)
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


def _layer_from_meta(
    *,
    name: str,
    payload: Any,
    fetch_meta: Dict[str, Any],
    method: str,
    path_hint: str,
    allow_live: bool = True,
) -> Dict[str, Any]:
    """Classify a layer from StockgridClient.last_fetch_meta only."""
    meta = dict(fetch_meta or {})
    http_status = meta.get("http_status")
    source = meta.get("source")
    paywall = bool(meta.get("paywall"))
    has_payload = payload is not None and payload != {} and payload != []

    live_ok = (
        allow_live
        and http_status == 200
        and source in ("live", "browser")
        and has_payload
        and not paywall
    )
    if live_ok:
        status = "LIVE"
        freshness = "LIVE"
    elif http_status == 403 or paywall:
        status = "HARD_BLOCK"
        freshness = "PAYWALL_FALLBACK"
    elif not allow_live and http_status == 200 and has_payload and not paywall:
        # Pro-gated success — honest HTTP, never public LIVE
        status = "PRO_GATED"
        freshness = "LIVE"
    elif http_status is None and not has_payload:
        status = "HARD_BLOCK"
        freshness = "UNAVAILABLE"
    else:
        status = "HARD_BLOCK"
        freshness = "UNAVAILABLE"

    out: Dict[str, Any] = {
        "name": name,
        "method": method,
        "path": path_hint,
        "status": status,
        "freshness": freshness,
        "http_status": http_status,
        "source": source,
        "paywall": paywall,
        "live_ok": live_ok,
        "has_payload": has_payload,
        "pro_gated": not allow_live,
    }
    # Tiny non-secret summary keys only — never invent DP series
    if isinstance(payload, list) and (live_ok or has_payload):
        out["row_count"] = len(payload)
    if isinstance(payload, dict) and (live_ok or (not allow_live and has_payload)):
        for key in ("ticker", "as_of", "as_of_date", "spot", "narrative", "count"):
            if key in payload and payload[key] is not None:
                out[key] = payload[key]
        if "option_walls" in payload and isinstance(payload["option_walls"], dict):
            dates = sorted(payload["option_walls"].keys())
            out["walls_expiries"] = len(dates)
            if dates:
                nearest = payload["option_walls"][dates[0]]
                out["call_wall"] = nearest.get("call_wall")
                out["put_wall"] = nearest.get("put_wall")
                out["poc"] = nearest.get("poc")
        rows = (
            payload.get("rows")
            or payload.get("points")
            or payload.get("trades")
            or payload.get("fails")
            or payload.get("signals")
            or payload.get("contracts")
            or payload.get("events")
        )
        if isinstance(rows, list):
            out["row_count"] = len(rows)
    return out


def _probe(
    client,
    *,
    name: str,
    method_name: str,
    path_hint: str,
    call: Callable[[], Any],
    allow_live: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    payload = None
    meta: Dict[str, Any] = {}
    try:
        payload = call()
        meta = dict(getattr(client, "last_fetch_meta", {}) or {})
    except Exception as exc:
        logger.warning("public %s probe failed: %s", name, exc)
        meta = {"http_status": None, "source": None, "paywall": False}
    layer = _layer_from_meta(
        name=name,
        payload=payload,
        fetch_meta=meta,
        method=method_name,
        path_hint=path_hint,
        allow_live=allow_live,
    )
    return name, layer


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _live_meta(meta: Dict[str, Any]) -> bool:
    return (
        meta.get("http_status") == 200
        and meta.get("source") in ("live", "browser")
        and not meta.get("paywall")
    )


def _rows(payload: Any) -> list:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in (
        "rows",
        "data",
        "sectors",
        "clusters",
        "items",
        "trades",
        "days",
        "tickers",
        "bought",
        "sold",
        "held",
    ):
        block = payload.get(key)
        if isinstance(block, list):
            return [x for x in block if isinstance(x, dict)]
    return []


def _ticker_of(row: Dict[str, Any]) -> str:
    return str(row.get("ticker") or row.get("symbol") or "").upper()


def extract_edge_features(client, symbol: str, si_payload: Any = None, ftd_payload: Any = None) -> Dict[str, Any]:
    """
    Numeric features that actually move confidence.
    Only fields observed on HTTP 200 are set. 403/empty → flags stay off.
    """
    sym = (symbol or "SPY").upper()
    features: Dict[str, Any] = {
        "symbol": sym,
        "si_pct": None,
        "si_dtc": None,
        "si_change_pct": None,
        "si_elevated": False,
        "si_sector": None,
        "ftd_spike": False,
        "ftd_persistent": False,
        "sector_dp": None,
        "regime": None,
        "insiders": None,
        "institutions_consensus": None,
        "congress": None,
    }

    if isinstance(si_payload, dict):
        summary = si_payload.get("summary") if isinstance(si_payload.get("summary"), dict) else {}
        float_pct = _num(summary.get("float_pct"))
        dtc = _num(summary.get("days_to_cover"))
        chg = _num(summary.get("change_pct"))
        features["si_pct"] = float_pct
        features["si_dtc"] = dtc
        features["si_change_pct"] = chg
        features["si_sector"] = si_payload.get("sector") or summary.get("sector")
        features["si_elevated"] = bool(
            (float_pct is not None and float_pct >= 8.0)
            or (dtc is not None and dtc >= 4.0)
            or (chg is not None and chg >= 25.0)
        )
        features["si_http"] = 200

    if isinstance(ftd_payload, dict):
        days = _rows(ftd_payload) if ftd_payload.get("days") or ftd_payload.get("rows") else []
        if not days and isinstance(ftd_payload.get("days"), list):
            days = [d for d in ftd_payload["days"] if isinstance(d, dict)]
        vals = [_num(d.get("value_usd")) for d in days[-20:]]
        vals = [v for v in vals if v is not None]
        recent = ftd_payload.get("recent_days")
        spike = False
        persistent = False
        if len(vals) >= 5:
            ordered = sorted(vals)
            med = ordered[len(ordered) // 2]
            if med > 0:
                spike = vals[-1] > (2.0 * med)
                persistent = all(v > med for v in vals[-5:])
        if isinstance(recent, int) and recent >= 15:
            persistent = True
        features["ftd_spike"] = spike
        features["ftd_persistent"] = persistent
        features["ftd_recent_days"] = recent if isinstance(recent, int) else None
        features["ftd_http"] = 200

    sector_name = features.get("si_sector")
    try:
        sectors = client.get_darkpool_sectors()
        meta = dict(getattr(client, "last_fetch_meta", {}) or {})
        if _live_meta(meta) and sectors is not None:
            rows = _rows(sectors)
            match = None
            if sector_name:
                want = str(sector_name).strip().lower()
                for row in rows:
                    name = str(row.get("sector") or row.get("name") or "").strip().lower()
                    if name and name == want:
                        match = row
                        break
            if match:
                features["sector_dp"] = {
                    "sector": match.get("sector") or match.get("name"),
                    "net_usd": _num(match.get("net_usd") or match.get("net") or match.get("dollar_net_volume")),
                    "short_pct": _num(match.get("short_pct") or match.get("short_volume_pct")),
                    "http_status": 200,
                }
            else:
                features["sector_dp"] = {"http_status": 200, "matched": False, "sector": sector_name}
    except Exception as exc:
        logger.warning("sector DP feature failed: %s", exc)

    try:
        regime = client.get_regime_state()
        if isinstance(regime, dict):
            current = regime.get("current") if isinstance(regime.get("current"), dict) else {}
            label = current.get("label") or regime.get("label")
            level = current.get("level", regime.get("level"))
            if level is None and isinstance(label, str):
                digits = "".join(ch for ch in label if ch.isdigit())
                level = int(digits) if digits else None
            features["regime"] = {
                "label": label,
                "level": level,
                "long": current.get("long", regime.get("long")),
                "long_share_pct": current.get("long_share_pct", regime.get("long_share_pct")),
                "http_status": 200,
            }
    except Exception as exc:
        logger.warning("regime feature failed: %s", exc)

    try:
        clusters = client.get_insiders_clusters()
        trades = client.get_insiders_trades(limit=50)
        buy_usd = 0.0
        present = False

        def _touch(row: Dict[str, Any]) -> None:
            nonlocal buy_usd, present
            names: list = []
            if isinstance(row.get("tickers"), list):
                names.extend(str(t).upper() for t in row["tickers"] if t)
            one = _ticker_of(row)
            if one:
                names.append(one)
            if sym not in names:
                return
            present = True
            usd = _num(
                row.get("buy_usd")
                or row.get("value_usd")
                or row.get("est_usd")
                or row.get("net_usd")
            )
            side = str(row.get("side") or row.get("tx_type") or row.get("type") or "buy").lower()
            if usd is not None and side not in ("sell", "sale", "sold"):
                buy_usd += usd

        for payload in (clusters, trades):
            for row in _rows(payload):
                _touch(row)
        if clusters is not None or trades is not None:
            features["insiders"] = {
                "buy_usd": buy_usd,
                "cluster_present": present,
                "http_status": 200,
            }
    except Exception as exc:
        logger.warning("insider feature failed: %s", exc)

    try:
        consensus = client.get_institutions_consensus()
        if isinstance(consensus, dict):
            bought = _rows({"bought": consensus.get("bought")})
            sold = _rows({"sold": consensus.get("sold")})
            buy_usd = sum(_num(r.get("value_usd")) or 0.0 for r in bought if _ticker_of(r) == sym)
            sell_usd = sum(_num(r.get("value_usd")) or 0.0 for r in sold if _ticker_of(r) == sym)
            features["institutions_consensus"] = {
                "buy_usd": buy_usd,
                "sell_usd": sell_usd,
                "net_usd": buy_usd - sell_usd,
                "http_status": 200,
            }
    except Exception as exc:
        logger.warning("13F consensus feature failed: %s", exc)

    try:
        activity = client.get_congress_activity()
        meta = dict(getattr(client, "last_fetch_meta", {}) or {})
        if _live_meta(meta) and isinstance(activity, dict):
            tickers = activity.get("tickers") if isinstance(activity.get("tickers"), list) else []
            row = next((t for t in tickers if isinstance(t, dict) and _ticker_of(t) == sym), None)
            if row:
                purchases = int(row.get("purchases") or 0)
                sales = int(row.get("sales") or 0)
                features["congress"] = {
                    "purchases": purchases,
                    "sales": sales,
                    "net_buys": purchases - sales,
                    "net_usd": _num(row.get("net_usd")),
                    "http_status": 200,
                }
            else:
                features["congress"] = {"net_buys": 0, "net_usd": 0.0, "http_status": 200, "matched": False}
    except Exception as exc:
        logger.warning("congress feature failed: %s", exc)

    return features


def fetch_public_enrichment(client, symbol: str = "SPY") -> Dict[str, Any]:
    """
    Probe PUBLIC AXLFI layers via existing StockgridClient methods.

    PUBLIC (LIVE on HTTP 200):
      - get_option_walls(symbol)                  → /options/walls
      - get_short_interest_ticker(symbol)         → /short-interest/ticker
      - get_clusters_scan()                       → /clusters/scan
      - get_market_update()                       → /market/update
      - get_institutions_ticker(symbol)           → /institutions/ticker  (#20)
      - get_events_overview()                     → /events/overview     (#20)
      - get_breadth_signals()                     → /breadth/signals     (#20)
      - get_contracts_ticker(symbol)              → /contracts/ticker    (#20)
      - get_short_interest_fails_ticker(symbol)   → /short-interest/fails/ticker (#20)
      - get_market_themes()                       → /market/themes       (themes/sectors fold)
      - get_market_sectors()                      → /market/sectors      (themes/sectors fold)
      - get_oil_overview()                        → /oil/overview        (oil/nowcast fold)
      - get_oil_prices()                          → /oil/prices          (oil/nowcast fold)
      - get_chart_markers(symbol)                 → /charts/{t}/markers  (oil/nowcast fold)
      - get_nowcast_gdp()                         → /nowcast/gdp         (oil/nowcast fold)
      - get_watchlists_quotes([sym,QQQ])          → /watchlists/quotes   (oil/nowcast fold)
      - get_leadership()                          → /leadership ONLY IF HTTP 200
                                                    (else fail-closed skip note)

    PRO fail-closed (never public LIVE):
      - get_insiders_ticker(symbol)               → /insiders/ticker

    Never probes /darkpools/* — those stay fail-closed in the Pro path.
    """
    sym = (symbol or "SPY").upper()
    layers: Dict[str, Dict[str, Any]] = {}
    fail_closed_layers: Dict[str, Dict[str, Any]] = {}

    public_probes = [
        (
            "options_walls",
            "get_option_walls",
            "/options/walls",
            lambda: client.get_option_walls(sym),
        ),
        (
            "short_interest",
            "get_short_interest_ticker",
            "/short-interest/ticker",
            lambda: client.get_short_interest_ticker(sym),
        ),
        (
            "clusters",
            "get_clusters_scan",
            "/clusters/scan",
            lambda: client.get_clusters_scan(),
        ),
        (
            "market_update",
            "get_market_update",
            "/market/update",
            lambda: client.get_market_update(),
        ),
        # #20 PUBLIC fold
        (
            "institutions",
            "get_institutions_ticker",
            "/institutions/ticker",
            lambda: client.get_institutions_ticker(sym),
        ),
        (
            "events",
            "get_events_overview",
            "/events/overview",
            lambda: client.get_events_overview(),
        ),
        (
            "breadth",
            "get_breadth_signals",
            "/breadth/signals",
            lambda: client.get_breadth_signals(),
        ),
        (
            "contracts",
            "get_contracts_ticker",
            "/contracts/ticker",
            lambda: client.get_contracts_ticker(sym),
        ),
        (
            "short_interest_fails",
            "get_short_interest_fails_ticker",
            "/short-interest/fails/ticker",
            lambda: client.get_short_interest_fails_ticker(sym),
        ),
        # themes/sectors PUBLIC fold (wrappers already on StockgridClient)
        (
            "market_themes",
            "get_market_themes",
            "/market/themes",
            lambda: client.get_market_themes(),
        ),
        (
            "market_sectors",
            "get_market_sectors",
            "/market/sectors",
            lambda: client.get_market_sectors(),
        ),
        # oil / charts / nowcast / watchlists PUBLIC fold (#24 wrappers)
        (
            "oil_overview",
            "get_oil_overview",
            "/oil/overview",
            lambda: client.get_oil_overview(),
        ),
        (
            "oil_prices",
            "get_oil_prices",
            "/oil/prices",
            lambda: client.get_oil_prices(),
        ),
        (
            "chart_markers",
            "get_chart_markers",
            f"/charts/{sym}/markers",
            lambda: client.get_chart_markers(sym),
        ),
        (
            "nowcast_gdp",
            "get_nowcast_gdp",
            "/nowcast/gdp",
            lambda: client.get_nowcast_gdp(),
        ),
        (
            "watchlists_quotes",
            "get_watchlists_quotes",
            "/watchlists/quotes",
            lambda: client.get_watchlists_quotes([sym, "QQQ"]),
        ),
    ]

    captured: Dict[str, Any] = {}
    for name, method_name, path_hint, call in public_probes:
        key, layer = _probe(
            client,
            name=name,
            method_name=method_name,
            path_hint=path_hint,
            call=call,
            allow_live=True,
        )
        layers[key] = layer
        if key in ("short_interest", "short_interest_fails") and layer.get("live_ok"):
            try:
                captured[key] = call()
            except Exception:
                captured[key] = None

    # Leadership — public LIVE only on HTTP 200; else fail-closed skip (never invent)
    _, leadership_layer = _probe(
        client,
        name="leadership",
        method_name="get_leadership",
        path_hint="/leadership",
        call=lambda: client.get_leadership(),
        allow_live=True,
    )
    if leadership_layer.get("live_ok"):
        layers["leadership"] = leadership_layer
    else:
        leadership_layer["reason"] = (
            "skipped — /leadership not public HTTP 200 (fail-closed)"
        )
        fail_closed_layers["leadership"] = leadership_layer

    # Insiders — Pro fail-closed; never counted as public LIVE
    _, insiders_layer = _probe(
        client,
        name="insiders",
        method_name="get_insiders_ticker",
        path_hint="/insiders/ticker",
        call=lambda: client.get_insiders_ticker(sym),
        allow_live=False,
    )
    fail_closed_layers["insiders"] = insiders_layer

    live_layers = [k for k, v in layers.items() if v.get("live_ok")]
    features = extract_edge_features(
        client,
        sym,
        si_payload=captured.get("short_interest"),
        ftd_payload=captured.get("short_interest_fails"),
    )
    return {
        "symbol": sym,
        "layers": layers,
        "features": features,
        "fail_closed_layers": fail_closed_layers,
        "live_layer_names": live_layers,
        "public_live_count": len(live_layers),
        "public_live_ok": len(live_layers) > 0,
        "all_public_live": len(live_layers) == len(layers),
        # Explicit: darkpools are NOT part of public enrichment
        "darkpools_included": False,
        "insiders_public_live": False,
        "leadership_public_live": bool(
            (layers.get("leadership") or {}).get("live_ok")
        ),
    }


def darkpools_hard_block_layer(*, reason: str, http_status: Optional[int] = None) -> Dict[str, Any]:
    """Fail-closed darkpools layer — never LIVE without HTTP 200 Pro."""
    return {
        "name": "darkpools",
        "method": "get_ticker_detail_raw",
        "path": "/darkpools/ticker",
        "status": "HARD_BLOCK",
        "freshness": "PAYWALL_FALLBACK",
        "http_status": http_status,
        "live_ok": False,
        "reason": reason,
        "pro_gated": True,
    }
