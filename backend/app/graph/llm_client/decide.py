"""Buy/sell decision cascade (Gemini Decisions API + generateContent tiers)."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .constants import GEMINI_DECISION_MODEL, GEMINI_MID_MODEL, GEMINI_TOP_MODEL
from .env import _load_env
from .provider import _canon_tier, active_provider, provider_configured, resolve_model
from .state import (
    _google_billing_short_circuit,
    _is_google_billing_error,
    _remember,
    google_billing_dead,
    mark_google_billing_dead,
)

logger = logging.getLogger(__name__)

_DECISION_SYSTEM = (
    "You are an institutional quantitative buy/sell decision engine. "
    "Analyze the point-in-time market fixture and return STRICT JSON only, no markdown: "
    '{"action":"LONG"|"SHORT"|"WATCH","confidence":0.0,"sentence":"one sentence"}. '
    "action must be exactly LONG, SHORT, or WATCH. "
    "confidence is a float between 0.0 and 1.0 reflecting directional edge quality. "
    "sentence is one concise sentence citing exact numbers from the fixture. "
    "Pick LONG or SHORT when the fixture shows clear directional confluence; "
    "pick WATCH only when evidence is genuinely mixed or incomplete. "
    "Do not copy a pre-labeled kill_chain / spot_vs_call_wall verdict blindly — "
    "re-judge from the full fixture. Never invent data not present in the fixture."
)


def _parse_decision(content: str) -> Tuple[str, str, Optional[float]]:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE).strip()
    if text.endswith("```"):
        text = text[: text.rfind("```")].strip()
    data: Dict[str, Any] = {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group())
                if isinstance(parsed, dict):
                    data = parsed
            except json.JSONDecodeError:
                data = {}
    action = str(data.get("action") or "").strip().upper()
    sentence = " ".join(str(data.get("sentence") or "").split())
    conf_raw = data.get("confidence")
    confidence: Optional[float] = None
    if conf_raw is not None:
        try:
            c = float(conf_raw)
            if c > 1.0:
                c = c / 100.0
            confidence = max(0.0, min(1.0, c))
        except (TypeError, ValueError):
            confidence = None
    if action not in ("LONG", "SHORT", "WATCH"):
        found = re.search(r"\b(LONG|SHORT|WATCH)\b", text.upper())
        action = found.group(1) if found else ""
    if not sentence:
        sentence = " ".join(text.split())
        if "." in sentence:
            sentence = sentence.split(".", 1)[0].strip() + "."
        sentence = sentence[:400]
    else:
        sentence = sentence[:400]
    return action, sentence, confidence


def decide_buy_sell(
    fixture: Dict[str, Any],
    tier: str = "decision",
    provider: Optional[str] = None,
    min_confidence: float = 0.0,
) -> Dict[str, Any]:
    """Return action LONG, SHORT, or WATCH with calibrated probabilities/tier trace.

    Tiers (Gemini):
      - decision (default): models/gemini-decision-1 via POST /v1beta/decisions (0 output tokens)
      - mid:                models/gemini-3.8-flash mid-level reasoning
      - top:                models/gemini-4-hydrogen top-level reasoning
      - cascade:            decision-1 -> flash 3.8 (if uncertain) -> hydrogen 4 (if high-stakes/disagreement)

    Late-binds gemini_decide / _gemini_complete_with_fallback / decide_buy_sell via package
    so monkeypatches on backend.app.graph.llm_client stick.
    """
    from backend.app.graph import llm_client as _pkg

    _load_env()
    chosen_tier = _canon_tier(tier)
    chosen = active_provider(provider or "gemini")
    model = (
        resolve_model(provider=chosen, tier="decision")
        if chosen_tier == "cascade"
        else resolve_model(provider=chosen, tier=chosen_tier)
    )
    out: Dict[str, Any] = {
        "action": "",
        "sentence": "",
        "confidence": None,
        "probabilities": None,
        "conviction_score": None,
        "escalate_prob": None,
        "model": model,
        "tier": chosen_tier,
        "status": None,
        "provider": chosen,
        "latency_ms": None,
        "error": None,
    }
    if chosen != "gemini":
        out["error"] = "decide_buy_sell is the Gemini path"
        _remember(out)
        return out
    if not provider_configured("gemini"):
        out["error"] = "GOOGLE_API_KEY is not configured"
        _remember(out)
        return out
    if google_billing_dead():
        sc = _google_billing_short_circuit(model)
        out["status"] = sc.get("status")
        out["error"] = sc.get("error")
        out["billing_short_circuit"] = True
        out["latency_ms"] = 0
        _remember(out)
        return out

    # ── Tier 0: Native Gemini Decisions API (gemini-decision-1) ──
    # On Decisions API failure (e.g. 402): cascade generateContent mid -> top -> Gemma
    # for JSON LONG/SHORT/WATCH — aborted immediately when billing-dead tripwire fires.
    if chosen_tier == "decision":
        res = _pkg.gemini_decide(fixture, timeout=20.0)
        out["status"] = res.get("status")
        out["model"] = res.get("model") or model
        out["latency_ms"] = res.get("latency_ms")
        out["error"] = res.get("error")
        if res.get("error") or res.get("status") != 200:
            if _is_google_billing_error(res.get("status"), str(res.get("error") or "")) or google_billing_dead():
                if not google_billing_dead():
                    mark_google_billing_dead(str(res.get("error") or ""), status=res.get("status"))
                out["billing_short_circuit"] = True
                out["error"] = res.get("error") or out.get("error")
                _remember(out)
                return out
            logger.warning(
                "gemini-decision-1 failed status=%s; cascading generateContent mid/top/Gemma",
                res.get("status"),
            )
            cascade = _pkg._gemini_complete_with_fallback(
                messages=[
                    {"role": "system", "content": _DECISION_SYSTEM},
                    {"role": "user", "content": json.dumps(fixture, default=str)},
                ],
                model=resolve_model(provider="gemini", tier="mid"),
                max_tokens=2048,
                timeout=90,
                temperature=0.1,
                response_format={"type": "json_object"},
                tier="mid",
            )
            action, sentence, conf = _parse_decision(cascade.get("content") or "")
            out["status"] = cascade.get("status")
            out["model"] = cascade.get("model")
            out["latency_ms"] = cascade.get("latency_ms")
            out["fallback_attempts"] = cascade.get("fallback_attempts")
            out["decision_api_error"] = res.get("error")
            out["decision_api_status"] = res.get("status")
            out["tier"] = "decision_generateContent_fallback"
            if cascade.get("error") or cascade.get("status") != 200:
                out["error"] = cascade.get("error") or res.get("error")
                _remember({**out, **{k: cascade.get(k) for k in ("provider", "streamed")}})
                return out
            if action not in ("LONG", "SHORT", "WATCH"):
                out["error"] = "Gemma/Gemini generateContent fallback did not return LONG, SHORT, or WATCH"
                out["sentence"] = sentence
                _remember({**cascade, "error": out["error"], "tier": out["tier"]})
                return out
            out["action"] = action
            out["sentence"] = sentence
            out["confidence"] = conf
            out["error"] = None
            out["reasoning_tokens"] = cascade.get("reasoning_tokens")
            _remember({**cascade, "tier": out["tier"], "error": None})
            return out
        ans = res.get("answers") or {}
        act_ans = ans.get("action") or {}
        conv_ans = ans.get("conviction") or {}
        esc_ans = ans.get("escalate_to_top") or {}
        action = str(act_ans.get("choice") or "").strip().upper()
        probs = act_ans.get("probabilities") or {}
        conf = float(act_ans.get("confidence") or 0.0)
        conv_score = conv_ans.get("score")
        esc_prob = esc_ans.get("noul")
        if action not in ("LONG", "SHORT", "WATCH"):
            out["error"] = "gemini-decision-1 did not return LONG, SHORT, or WATCH"
            _remember(out)
            return out
        raw_action = action
        if min_confidence > 0 and action in ("LONG", "SHORT") and conf < min_confidence:
            action = "WATCH"
        sym = fixture.get("symbol") or fixture.get("ticker") or "SETUP"
        p_long = float(probs.get("LONG", 0.0))
        p_short = float(probs.get("SHORT", 0.0))
        p_watch = float(probs.get("WATCH", 0.0))
        conv_str = f"{float(conv_score):.2f}/4" if conv_score is not None else "n/a"
        esc_str = f"{float(esc_prob):.0%}" if esc_prob is not None else "n/a"
        gated_note = f" (gated from {raw_action} < {min_confidence:.0%})" if raw_action != action else ""
        out.update(
            {
                "action": action,
                "raw_action": raw_action,
                "confidence": round(conf, 4),
                "probabilities": {k: round(float(v), 4) for k, v in probs.items()},
                "conviction_score": round(float(conv_score), 3) if conv_score is not None else None,
                "escalate_prob": round(float(esc_prob), 4) if esc_prob is not None else None,
                "sentence": (
                    f"Gemini Decision-1 {sym}: {action}{gated_note} "
                    f"(P[L/S/W]={p_long:.0%}/{p_short:.0%}/{p_watch:.0%}, "
                    f"conviction {conv_str}, escalate {esc_str})."
                ),
                "usage": res.get("usage"),
            }
        )
        _remember({**out, "tier": "decision", "error": None})
        return out

    # ── 3-Tier Edge Cascade: Decision-1 -> Flash 3.8 -> Hydrogen 4 ──
    if chosen_tier == "cascade":
        t0 = time.time()
        d0 = _pkg.decide_buy_sell(fixture, tier="decision", provider="gemini")
        if d0.get("error"):
            return d0
        trace: List[Dict[str, Any]] = [
            {
                "tier": "decision",
                "model": d0.get("model"),
                "action": d0.get("action"),
                "confidence": d0.get("confidence"),
                "conviction_score": d0.get("conviction_score"),
                "escalate_prob": d0.get("escalate_prob"),
                "latency_ms": d0.get("latency_ms"),
            }
        ]
        escalated_path = [str(d0.get("model") or GEMINI_DECISION_MODEL)]
        conf0 = float(d0.get("confidence") or 0.0)
        esc0 = float(d0.get("escalate_prob") or 0.0)
        final = dict(d0)

        # Escalate to mid-tier (gemini-3.8-flash) when decision-1 is uncertain or flags complexity
        need_mid = conf0 < 0.72 or esc0 >= 0.60
        d1 = None
        if need_mid:
            enriched = {
                **fixture,
                "_tier0_decision": {
                    "action": d0.get("action"),
                    "probabilities": d0.get("probabilities"),
                    "conviction_score": d0.get("conviction_score"),
                    "escalate_prob": d0.get("escalate_prob"),
                },
            }
            d1 = _pkg.decide_buy_sell(enriched, tier="mid", provider="gemini")
            if not d1.get("error") and d1.get("action") in ("LONG", "SHORT", "WATCH"):
                escalated_path.append(str(d1.get("model") or GEMINI_MID_MODEL))
                trace.append(
                    {
                        "tier": "mid",
                        "model": d1.get("model"),
                        "action": d1.get("action"),
                        "confidence": d1.get("confidence"),
                        "latency_ms": d1.get("latency_ms"),
                    }
                )
                final = dict(d1)

        # Escalate to top-tier (gemini-4-hydrogen) on disagreement or high escalation score
        disagreed = bool(d1 and not d1.get("error") and d1.get("action") != d0.get("action"))
        need_top = disagreed or esc0 >= 0.72
        if need_top:
            enriched_top = {
                **fixture,
                "_tier0_decision": {
                    "action": d0.get("action"),
                    "probabilities": d0.get("probabilities"),
                    "conviction_score": d0.get("conviction_score"),
                    "escalate_prob": d0.get("escalate_prob"),
                },
                "_tier1_mid_reasoning": (
                    {"action": d1.get("action"), "sentence": d1.get("sentence")} if d1 else None
                ),
            }
            d2 = _pkg.decide_buy_sell(enriched_top, tier="top", provider="gemini")
            if not d2.get("error") and d2.get("action") in ("LONG", "SHORT", "WATCH"):
                escalated_path.append(str(d2.get("model") or GEMINI_TOP_MODEL))
                trace.append(
                    {
                        "tier": "top",
                        "model": d2.get("model"),
                        "action": d2.get("action"),
                        "confidence": d2.get("confidence"),
                        "latency_ms": d2.get("latency_ms"),
                    }
                )
                final = dict(d2)

        final["tier"] = "cascade"
        final["probabilities"] = d0.get("probabilities")
        final["conviction_score"] = d0.get("conviction_score")
        final["escalate_prob"] = d0.get("escalate_prob")
        final["escalated_path"] = escalated_path
        final["tier_trace"] = trace
        final["latency_ms"] = int(round((time.time() - t0) * 1000))
        _remember({**final, "tier": "cascade", "error": None})
        return final

    # ── Tier 1/2 + Gemma: mid/top generateContent with Google fallback chain ──
    result = _pkg._gemini_complete_with_fallback(
        messages=[
            {"role": "system", "content": _DECISION_SYSTEM},
            {"role": "user", "content": json.dumps(fixture, default=str)},
        ],
        model=model,
        max_tokens=2048,
        timeout=90,
        temperature=0.1,
        response_format={"type": "json_object"},
        tier=chosen_tier if chosen_tier in ("mid", "top", "gemma") else "mid",
    )
    result["tier"] = chosen_tier
    action, sentence, conf = _parse_decision(result.get("content") or "")
    out["status"] = result.get("status")
    out["model"] = result.get("model") or model
    out["latency_ms"] = result.get("latency_ms")
    out["error"] = result.get("error")
    out["fallback_attempts"] = result.get("fallback_attempts")
    if result.get("error") or result.get("status") != 200:
        _remember(result)
        return out
    if action not in ("LONG", "SHORT", "WATCH"):
        out["error"] = "Model did not return LONG, SHORT, or WATCH"
        out["sentence"] = sentence
        _remember({**result, "error": out["error"]})
        return out
    out["action"] = action
    out["sentence"] = sentence
    out["confidence"] = conf
    out["reasoning_tokens"] = result.get("reasoning_tokens")
    _remember({**result, "tier": chosen_tier, "error": None})
    return out
