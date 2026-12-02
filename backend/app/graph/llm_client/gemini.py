"""Gemini / Gemma Generative Language API + Decisions API."""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from .constants import GEMINI_API_ROOT, GEMINI_DECISIONS_URL, GEMINI_GEMMA_MODEL
from .env import _load_env, redact
from .provider import (
    _canon_tier,
    _gemini_api_key,
    _resource_model,
    _strip_model,
    resolve_gemma_model,
    resolve_model,
)
from .state import (
    _google_billing_short_circuit,
    _is_google_billing_error,
    google_billing_dead,
    mark_google_billing_dead,
)

logger = logging.getLogger(__name__)


def _gemini_complete(
    messages: List[Dict[str, Any]],
    model: str,
    max_tokens: int,
    timeout: float,
    temperature: float,
    response_format: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """One generateContent call. No retry. Auth is x-goog-api-key only."""
    resource = _resource_model(model)
    short = _strip_model(resource)
    if google_billing_dead():
        sc = _google_billing_short_circuit(resource)
        return sc
    key = _gemini_api_key()
    base = {
        "content": "",
        "provider": "gemini",
        "model": resource,
        "reasoning_tokens": None,
        "status": None,
        "error": None,
        "streamed": False,
    }
    if not key:
        base["error"] = "GOOGLE_API_KEY is not configured"
        return base

    system_bits: List[str] = []
    contents: List[Dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role") or "user").lower()
        text = str(msg.get("content") or "")
        if role == "system":
            if text:
                system_bits.append(text)
            continue
        contents.append(
            {
                "role": "model" if role == "assistant" else "user",
                "parts": [{"text": text}],
            }
        )
    if not contents:
        contents = [{"role": "user", "parts": [{"text": ""}]}]

    # Thinking models (gemini-3.8-flash, gemini-4-hydrogen) count thoughts toward maxOutputTokens.
    # Floor at 2048 so internal thoughts never truncate or zero out the visible JSON answer.
    is_thinking = any(tok in short.lower() for tok in ("3.8", "3.7", "3.6", "3.5", "gemini-4", "hydrogen", "pro"))
    out_budget = int(max(2048 if is_thinking else 64, max_tokens))
    generation: Dict[str, Any] = {
        "maxOutputTokens": out_budget,
        "temperature": temperature,
    }
    if response_format and response_format.get("type") in ("json_object", "json"):
        generation["responseMimeType"] = "application/json"
    body: Dict[str, Any] = {"contents": contents, "generationConfig": generation}
    if system_bits:
        body["systemInstruction"] = {"parts": [{"text": "\n".join(system_bits)}]}

    t0 = time.time()
    url = f"{GEMINI_API_ROOT}/models/{short}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")[:800]
        base["status"] = exc.code
        base["error"] = redact(raw)
        base["latency_ms"] = int(round((time.time() - t0) * 1000))
        if _is_google_billing_error(exc.code, base["error"]):
            mark_google_billing_dead(base["error"], status=exc.code)
            base["billing_short_circuit"] = True
        return base
    except Exception as exc:
        base["error"] = redact(str(exc))
        base["latency_ms"] = int(round((time.time() - t0) * 1000))
        return base

    texts: List[str] = []
    for cand in payload.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            # Skip thought parts so the visible answer is the decision JSON.
            if part.get("thought"):
                continue
            bit = part.get("text")
            if bit:
                texts.append(bit)
    usage = payload.get("usageMetadata") or {}
    base["status"] = int(status)
    base["content"] = "\n".join(texts).strip()
    base["reasoning_tokens"] = usage.get("thoughtsTokenCount")
    base["usage"] = usage
    base["latency_ms"] = int(round((time.time() - t0) * 1000))
    if base["status"] and base["status"] >= 400:
        base["error"] = base["error"] or f"Gemini HTTP {base['status']}"
        if _is_google_billing_error(base["status"], base["error"]):
            mark_google_billing_dead(base["error"], status=base["status"])
            base["billing_short_circuit"] = True
    elif not base["content"]:
        base["error"] = "Gemini returned no text"
    return base


def _gemini_result_ok(result: Dict[str, Any]) -> bool:
    return (
        not result.get("error")
        and int(result.get("status") or 0) == 200
        and bool((result.get("content") or "").strip())
    )


def _google_generate_fallback_chain(
    requested: Optional[str] = None,
    tier: Optional[str] = None,
) -> List[str]:
    """Ordered unique Google generateContent models before abandoning Google for OpenRouter.

    Order: requested tier model -> other Gemini tiers (mid/top) -> Gemma.
    Decision-1 is Decisions API only and is not in this generateContent chain.
    """
    mid = resolve_model(provider="gemini", tier="mid")
    top = resolve_model(provider="gemini", tier="top")
    gemma = resolve_gemma_model()
    chosen = _canon_tier(tier) if tier else "mid"
    primary = _resource_model(requested) if requested else ""
    if not primary:
        if chosen == "top":
            primary = top
        elif chosen == "gemma":
            primary = gemma
        else:
            primary = mid

    ordered: List[str] = [primary]
    if chosen == "top":
        ordered.extend([mid, gemma])
    elif chosen == "gemma":
        ordered.extend([mid, top])
    else:
        # mid / decision-cascade generateContent backup / unknown
        ordered.extend([top, gemma] if primary == mid else [mid, top, gemma])
    # Always ensure Gemma is last Google attempt when not already primary-only success path.
    if gemma not in ordered:
        ordered.append(gemma)

    seen: set = set()
    out: List[str] = []
    for name in ordered:
        resource = _resource_model(name)
        if not resource or resource in seen:
            continue
        # Skip Decisions-API-only ids on generateContent.
        short = _strip_model(resource).lower()
        if short == "gemini-decision-1" or short.endswith("-decision-1"):
            continue
        seen.add(resource)
        out.append(resource)
    return out


def _gemini_complete_with_fallback(
    messages: List[Dict[str, Any]],
    model: Optional[str],
    max_tokens: int,
    timeout: float,
    temperature: float,
    response_format: Optional[Dict[str, Any]],
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Try Google generateContent models in fallback order; attach attempt trace.

    Billing 402 short-circuits the whole Google chain (mid/top/Gemma share the wallet).
    Late-binds `_gemini_complete` via package so monkeypatches on llm_client stick.
    """
    # Late-bind for tests that monkeypatch backend.app.graph.llm_client._gemini_complete
    from backend.app.graph import llm_client as _pkg

    if google_billing_dead():
        return _google_billing_short_circuit(model)
    chain = _google_generate_fallback_chain(requested=model, tier=tier)
    attempts: List[Dict[str, Any]] = []
    last: Dict[str, Any] = {
        "content": "",
        "provider": "gemini",
        "model": chain[0] if chain else GEMINI_GEMMA_MODEL,
        "reasoning_tokens": None,
        "status": None,
        "error": "No Google generateContent models to try",
        "streamed": False,
        "fallback_attempts": attempts,
    }
    per_timeout = float(timeout)
    if len(chain) > 1 and timeout > 30:
        # Keep total wall roughly bounded when cascading several models.
        per_timeout = max(20.0, float(timeout) / len(chain))
    for resource in chain:
        if google_billing_dead():
            sc = _google_billing_short_circuit(resource)
            sc["fallback_attempts"] = list(attempts)
            sc["fallback_used"] = bool(attempts)
            return sc
        result = _pkg._gemini_complete(
            messages,
            resource,
            max_tokens,
            per_timeout,
            temperature,
            response_format,
        )
        attempts.append(
            {
                "model": result.get("model") or resource,
                "status": result.get("status"),
                "error": redact(str(result.get("error") or ""))[:240] or None,
                "latency_ms": result.get("latency_ms"),
                "ok": _gemini_result_ok(result),
            }
        )
        result["fallback_attempts"] = list(attempts)
        result["fallback_used"] = resource != chain[0]
        last = result
        if _gemini_result_ok(result):
            if result.get("fallback_used"):
                logger.info(
                    "LLM gemini fallback OK model=%s after %s attempt(s)",
                    result.get("model"),
                    len(attempts),
                )
            return result
        # Account-level billing — do NOT burn mid→top→Gemma on the same 402 wallet.
        if _is_google_billing_error(result.get("status"), str(result.get("error") or "")):
            if not google_billing_dead():
                mark_google_billing_dead(str(result.get("error") or ""), status=result.get("status"))
            result["billing_short_circuit"] = True
            logger.warning(
                "LLM gemini billing 402 — aborting remaining Google backups after model=%s",
                result.get("model"),
            )
            return result
        logger.warning(
            "LLM gemini generateContent miss model=%s status=%s; trying next Google backup",
            result.get("model"),
            result.get("status"),
        )
    last["fallback_attempts"] = list(attempts)
    last["fallback_used"] = len(attempts) > 1
    return last


_DEFAULT_TRADE_QUESTIONS: Dict[str, Any] = {
    "action": {
        "type": "choice",
        "instructions": (
            "Choose the single best trading action (LONG, SHORT, or WATCH) for this setup based "
            "strictly on the point-in-time market structure, trend, level type, momentum, and volatility."
        ),
        "criteria": {
            "LONG": (
                "Clear bullish edge: favorable support bounce, upside breakout, or positive institutional "
                "confluence where expected forward return is positive."
            ),
            "SHORT": (
                "Clear bearish edge: resistance rejection, downside breakdown, heavy distribution, or "
                "macro/regime headwind where expected forward return is negative."
            ),
            "WATCH": (
                "Mixed, noisy, low-conviction, or conflicting signals (e.g., chop, mid-range, or "
                "kill_chain WATCH with no clean directional asymmetry). Stay flat."
            ),
        },
    },
    "conviction": {
        "type": "score",
        "instructions": (
            "Rate directional trade edge quality from 0 (no edge / chop) to 4 (A+ institutional confluence)."
        ),
        "criteria": [
            "0 - No edge / noisy chop / conflicting signals",
            "1 - Weak edge / marginal asymmetry",
            "2 - Moderate edge / decent alignment",
            "3 - Strong edge / clear structural asymmetry",
            "4 - Extreme A+ high-conviction institutional confluence",
        ],
    },
    "escalate_to_top": {
        "type": "noul",
        "instructions": (
            "Are the signals conflicting, regime-transitional, or high-stakes enough to require "
            "deep top-level reasoning before taking risk?"
        ),
    },
}


def gemini_decide(
    input_payload: Any,
    questions: Optional[Dict[str, Any]] = None,
    timeout: float = 20.0,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    """Call Google Gemini Decisions API (POST /v1beta/decisions) with gemini-decision-1.

    Zero output tokens, calibrated probabilities across choice/score/noul questions in one pass.
    """
    _load_env()
    resource = _resource_model(model or resolve_model(provider="gemini", tier="decision"))
    short = _strip_model(resource)
    if google_billing_dead():
        sc = _google_billing_short_circuit(resource)
        return {
            "answers": {},
            "usage": {},
            "provider": "gemini",
            "model": resource,
            "tier": "decision",
            "status": sc.get("status"),
            "error": sc.get("error"),
            "latency_ms": 0,
            "billing_short_circuit": True,
        }
    key = _gemini_api_key()
    out: Dict[str, Any] = {
        "answers": {},
        "usage": {},
        "provider": "gemini",
        "model": resource,
        "tier": "decision",
        "status": None,
        "error": None,
        "latency_ms": None,
    }
    if not key:
        out["error"] = "GOOGLE_API_KEY is not configured"
        return out

    if isinstance(input_payload, (str, list)):
        inp = input_payload
    else:
        inp = json.dumps(input_payload, default=str)

    body = {
        "model": short,
        "input": inp,
        "questions": questions or _DEFAULT_TRADE_QUESTIONS,
    }
    t0 = time.time()
    req = urllib.request.Request(
        GEMINI_DECISIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")[:800]
        out["status"] = exc.code
        out["error"] = redact(raw)
        out["latency_ms"] = int(round((time.time() - t0) * 1000))
        if _is_google_billing_error(exc.code, out["error"]):
            mark_google_billing_dead(out["error"], status=exc.code)
            out["billing_short_circuit"] = True
        return out
    except Exception as exc:
        out["error"] = redact(str(exc))
        out["latency_ms"] = int(round((time.time() - t0) * 1000))
        return out

    out["status"] = int(status)
    out["answers"] = payload.get("answers") or {}
    out["usage"] = payload.get("usage") or {}
    out["latency_ms"] = int(round((time.time() - t0) * 1000))
    if out["status"] >= 400:
        out["error"] = f"Gemini Decisions HTTP {out['status']}"
        if _is_google_billing_error(out["status"], out["error"]):
            mark_google_billing_dead(out["error"], status=out["status"])
            out["billing_short_circuit"] = True
    elif not out["answers"]:
        out["error"] = "Gemini Decisions returned empty answers"
    return out
