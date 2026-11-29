"""
Signal Explainer — LLM-Powered Plain English Explanations
==========================================================
Takes raw signal data + per-signal prompt templates → Groq inference → 
2-3 sentence plain English explanation.

Backend: OpenRouter Nemotron 120B (free tier) — no monthly call limit.
Previously: Groq Llama 3.3 70B (migrated 2026-05-23).

Each signal gets:
  1. What this means for a trader
  2. What typically happens next
  3. What would INVALIDATE this signal
"""
import logging
import os
import json
import time
import hashlib
from typing import Dict, Optional
from pathlib import Path

logger = logging.getLogger(__name__)

# LLM routing via OpenRouter (Nemotron 120B free)
from backend.app.graph.openrouter_client import _openrouter_post, NEMOTRON_MODEL, OPENROUTER_API_KEY
GROQ_API_KEY = OPENROUTER_API_KEY  # backward-compat alias for init check

# 4-hour disk cache — survives restarts, keeps Groq rate limit safe
_CACHE_DIR = Path("/tmp/kill_shots_explanations")
_CACHE_TTL_SEC = 4 * 3600  # 4 hours


# ─── Per-Signal Prompt Templates ─────────────────────────────────────────────

SIGNAL_PROMPTS = {
    "BRAIN": """You are a trading intelligence system. Given this data:
- Divergence boost: {boost} points
- Reasons: {reasons}

In 2-3 sentences, explain:
1. What this insider/politician activity means for a trader
2. Historical pattern: politicians win 3-6 weeks, insiders win 3-6 months
3. What would INVALIDATE this signal
Be direct. No jargon.""",

    "COT": """You are a trading intelligence system. Given this COT data:
- Speculator net position: {specs_net:+,} contracts
- Commercial net position: {comms_net:+,} contracts
- Report date: {report_date}
- Divergent: {divergent}

In 2-3 sentences, explain:
1. What this means in plain English for a trader
2. At this spec extreme, markets historically reversed upward in what % of cases
3. What would INVALIDATE this signal (specs ADD to shorts = confirmation not reversal)
Be direct. No jargon. Assume the trader is smart but not a quant.""",

    "GEX": """You are a trading intelligence system. Given this GEX data:
- Total gamma exposure: ${total_gex_display}
- Gamma regime: {gamma_regime} (dealers {dealer_behavior} moves)
- Gamma flip level: {gamma_flip}
- Spot price: ${spot_price}

In 2-3 sentences, explain:
1. What negative/positive gamma means mechanically (dealers must sell/buy)
2. Snap-back velocity potential once gamma flip level is reclaimed
3. When this regime expires (next OPEX)
Be direct. No jargon.""",

    "FED_DP": """You are a trading intelligence system. Given this data:
- SPY short volume: {sv_pct:.1f}%
- Fed tone from officials: {fed_tone}
- Divergence detected: {divergence}

In 2-3 sentences, explain:
1. What {sv_pct:.1f}% short volume means (above/below 50% threshold)
2. Whether the Fed tone and dark pool flow agree or diverge
3. What would INVALIDATE this (SV% trend reversal)
Be direct.""",

    "COMBINED": """You are a trading intelligence system. Given combined signals:
- COT extreme: {cot_extreme} (specs deep short)
- GEX regime: {gex_regime}
- Combined score: +{combined_score}

In 2-3 sentences, explain:
1. What COT extreme + GEX convergence means (coil loaded)
2. Historical snap-back average when these converge
3. The specific trigger that releases the coil
Be direct.""",
}


# ─── Explainer Class ─────────────────────────────────────────────────────────

class SignalExplainer:
    """
    LLM-powered explanation engine for Kill Shots signals.
    
    Backend: OpenRouter Nemotron 120B (free tier) — no monthly call limit.
    Disk cache: 4 hours per signal to stay under rate limits.
    Fallback: deterministic templates if Groq is unreachable.
    """

    def __init__(self, api_key: Optional[str] = None):
        from backend.app.graph.llm_client import active_provider, provider_configured
        self.api_key = api_key or GROQ_API_KEY
        self._mem_cache: Dict[str, str] = {}
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if self.api_key or provider_configured():
            logger.info(f"✅ SignalExplainer initialized (provider={active_provider()}, tier=mid)")
        else:
            logger.warning("⚠️ Active LLM provider not configured — explanations will use templates")

    def _disk_cache_key(self, signal_name: str, raw_data: dict) -> str:
        """Stable hash for disk cache keying."""
        payload = json.dumps({"signal": signal_name, **raw_data}, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def _read_disk_cache(self, cache_key: str) -> Optional[str]:
        """Read from 4-hour disk cache."""
        path = _CACHE_DIR / f"{cache_key}.json"
        if path.exists():
            try:
                data = json.loads(path.read_text())
                if time.time() - data.get("ts", 0) < _CACHE_TTL_SEC:
                    return data["text"]
            except Exception:
                pass
        return None

    def _write_disk_cache(self, cache_key: str, text: str):
        """Write to disk cache."""
        path = _CACHE_DIR / f"{cache_key}.json"
        try:
            path.write_text(json.dumps({"ts": time.time(), "text": text}))
        except Exception as e:
            logger.warning(f"Disk cache write failed: {e}")

    def explain(self, signal_name: str, raw_data: dict) -> str:
        """
        Generate plain-English explanation for a signal.
        
        Checks: mem cache → disk cache (4hr) → Groq API → template fallback.
        """
        dk = self._disk_cache_key(signal_name, raw_data)

        # 1. Memory cache
        if dk in self._mem_cache:
            return self._mem_cache[dk]

        # 2. Disk cache (4hr TTL)
        cached = self._read_disk_cache(dk)
        if cached:
            self._mem_cache[dk] = cached
            return cached

        # 3. Build prompt
        template = SIGNAL_PROMPTS.get(signal_name)
        if not template:
            return ""
        try:
            prompt = template.format(**raw_data)
        except KeyError as e:
            logger.warning(f"Missing key {e} for {signal_name} prompt")
            return ""

        from backend.app.graph.llm_client import provider_configured
        if not (self.api_key or provider_configured()):
            return self._template_fallback(signal_name, raw_data)

        # 4. Active LLM call (Gemini 3.8 Flash mid-tier by default)
        try:
            explanation = _openrouter_post(
                messages=[
                    {"role": "system", "content": (
                        "You are a concise trading intelligence explainer. "
                        "Answer in exactly 2-3 sentences. No bullet points. "
                        "No disclaimers. Be direct and actionable."
                    )},
                    {"role": "user", "content": prompt},
                ],
                model=NEMOTRON_MODEL,
                max_tokens=400,
                timeout=25,
                tier="mid",
            )
            if not explanation:
                raise ValueError("empty response")
            explanation = explanation.strip()

            self._mem_cache[dk] = explanation
            self._write_disk_cache(dk, explanation)
            logger.info(f"✅ OpenRouter explanation generated for {signal_name}")
            return explanation

        except Exception as e:
            logger.warning(f"⚠️ OpenRouter explanation failed for {signal_name}: {e}")
            return self._template_fallback(signal_name, raw_data)

    def _template_fallback(self, signal_name: str, data: dict) -> str:
        """Deterministic fallback when LLM is unavailable."""
        if signal_name == "COT":
            specs = data.get("specs_net", 0)
            comms = data.get("comms_net", 0)
            return (
                f"Speculators are net short {abs(specs):,} contracts — this is an extreme "
                f"positioning that historically precedes reversals. Commercials at +{comms:,} "
                f"are on the other side. Invalidated if specs add to shorts next report."
            )
        elif signal_name == "GEX":
            gex = data.get("total_gex_display", "N/A")
            regime = data.get("gamma_regime", "UNKNOWN")
            return (
                f"Gamma exposure is {gex} ({regime} regime). "
                f"Dealers must {'sell into drops and buy into rips, amplifying volatility' if 'NEG' in regime else 'buy dips and sell rips, dampening volatility'}. "
                f"Regime resets at next monthly OPEX expiration."
            )
        elif signal_name == "BRAIN":
            return (
                f"Insider/politician activity detected with +{data.get('boost', 0)} conviction boost. "
                f"Politicians tend to win the next 3-6 weeks; insiders tend to win 3-6 months."
            )
        elif signal_name == "FED_DP":
            sv = data.get("sv_pct", 0)
            return (
                f"SPY dark pool short volume is {sv:.1f}%. "
                f"{'Above 55% indicates institutional short positioning' if sv > 55 else 'Below 55% indicates normal flow'}. "
                f"Direction of the trend matters more than the absolute number."
            )
        elif signal_name == "COMBINED":
            return (
                f"COT extreme + GEX convergence detected. When these signals align, "
                f"snap-back rallies average 3-5% over 5-10 trading days historically. "
                f"The trigger is SPX reclaiming the gamma flip level."
            )
        return ""

    def explain_all(self, layers: dict) -> dict:
        """
        Generate explanations for all active signals in a kill-shots layers dict.
        Returns dict of {signal_name: explanation}.
        """
        explanations = {}

        # Brain — always explain (boost=0 is still a valid null signal to explain)
        explanations["BRAIN"] = self.explain("BRAIN", {
            "boost": layers.get("brain_boost", 0),
            "reasons": "; ".join(layers.get("brain_reasons", [])) or "No active conviction signals from this scan.",
        })

        # COT
        if layers.get("cot_divergent"):
            explanations["COT"] = self.explain("COT", {
                "specs_net": layers.get("cot_specs_net", 0),
                "comms_net": layers.get("cot_comm_net", 0),
                "report_date": layers.get("cot_source_date", "unknown"),
                "divergent": layers.get("cot_divergent", False),
            })

        # GEX — always explain when we have GEX data
        total_gex = layers.get("total_gex_dollars", 0)
        if total_gex != 0:
            regime = layers.get("gex_regime", "UNKNOWN")
            is_neg = "NEGATIVE" in regime
            explanations["GEX"] = self.explain("GEX", {
                "total_gex_display": f"{total_gex/1e9:.1f}B",
                "gamma_regime": regime,
                "dealer_behavior": "AMPLIFY" if is_neg else "DAMPEN",
                "gamma_flip": layers.get("gex_gamma_flip", "N/A"),
                "spot_price": f"{layers.get('gex_spot_price', 0):,.2f}",
            })

        # Fed vs DP
        if "spy_short_vol_pct" in layers:
            explanations["FED_DP"] = self.explain("FED_DP", {
                "sv_pct": layers.get("spy_short_vol_pct", 0),
                "fed_tone": "HAWKISH" if layers.get("fed_dp_divergence") else "NEUTRAL",
                "divergence": layers.get("fed_dp_divergence", False),
            })

        # Combined
        if layers.get("combined_boost", 0) > 0:
            explanations["COMBINED"] = self.explain("COMBINED", {
                "cot_extreme": layers.get("cot_boost", 0) >= 3,
                "gex_regime": layers.get("gex_regime", "UNKNOWN"),
                "combined_score": layers.get("combined_boost", 0),
            })

        return explanations

    def explain_unified(self, layers: dict) -> dict:
        """Single LLM call that produces structured per-signal reads with specific numbers.
        Returns JSON with one verdict per signal — not a narrative paragraph.
        Uses OpenRouter Nemotron 120B (free).
        """
        import json as _json

        # ── Build context with every number the LLM needs ────────────────────
        spy_spot = (layers.get("gex_spot_price") or layers.get("axlfi_spot") or
                    layers.get("spy_spot") or 0)
        call_wall = layers.get("axlfi_call_wall") or 0
        put_wall = layers.get("axlfi_put_wall") or 0
        above_call = round(float(spy_spot) - float(call_wall), 2) if spy_spot and call_wall else None
        gamma_flip = layers.get("gex_gamma_flip")
        cot_specs = layers.get("cot_specs_net", 0) or 0
        cot_comms = layers.get("cot_comm_net", 0) or 0
        sv_pct = layers.get("sv_pct") or layers.get("spy_short_vol_pct") or 0
        vix = layers.get("vix")
        fed_hours = layers.get("fed_veto_hours")
        fed_event = layers.get("fed_veto_next")
        alpha_verdict = layers.get("alpha_graph_verdict")
        alpha_conf = layers.get("alpha_graph_confidence")
        pol_tickers = layers.get("politician_tickers") or []
        pol_signal = layers.get("politician_signal", "NONE")
        absorption = layers.get("absorption_detected", False)
        absorption_price = layers.get("absorption_price")
        absorption_ratio = layers.get("absorption_vol_ratio")
        qqq_sv_delta = layers.get("qqq_sv_delta")
        qqq_sv_latest = layers.get("qqq_sv_latest")
        gex_regime = layers.get("gex_regime", "UNKNOWN")
        # total_gex_dollars is the key set by GexScorer — also check gex_total fallback
        gex_total_m = round(float(layers.get("total_gex_dollars") or layers.get("gex_total") or 0) / 1e6, 1)
        session_trend = layers.get("spy_session_trend")

        context = {
            # Position structure
            "COT": {
                "specs_net": cot_specs,
                "comms_net": cot_comms,
                "divergent": layers.get("cot_divergent", False),
                "read": "CROWDED_SHORT" if cot_specs < -80000 else "NEUTRAL",
            },
            # Options structure
            "WALLS": {
                "spy_spot": spy_spot,
                "call_wall": call_wall,
                "put_wall": put_wall,
                "pts_above_call_wall": above_call,
                "gamma_flip": gamma_flip,
                "session_trend": session_trend,
                "signal": layers.get("axlfi_signal", "UNKNOWN"),
            },
            # Volatility / GEX
            "GEX": {
                "regime": gex_regime,
                "total_millions": gex_total_m,
                "gamma_flip": gamma_flip,
                "vix": vix,
            },
            # Dark pool flow
            "FLOW": {
                "spy_short_vol_pct": sv_pct,
                "qqq_short_vol_latest": qqq_sv_latest,
                "qqq_short_vol_1day_delta": qqq_sv_delta,
                "absorption_detected": absorption,
                "absorption_price": absorption_price,
                "absorption_vol_ratio": absorption_ratio,
            },
            # Macro catalyst
            "CATALYST": {
                "fed_veto_hours": fed_hours,
                "fed_veto_event": fed_event,
                "veto_active": bool(fed_hours and fed_hours <= 4),
            },
            # Alpha graph
            "ALPHA_GRAPH": {
                "verdict": alpha_verdict,
                "confidence": alpha_conf,
            },
            # Smart money
            "SMART_MONEY": {
                "politician_tickers": pol_tickers,
                "politician_signal": pol_signal,
            },
        }

        # Build pre-filled JSON template — LLM only fills in the "read" fields
        # This is faster and more reliable than asking the LLM to construct the whole structure
        spy_spot_str = str(spy_spot) if spy_spot else "N/A"
        call_wall_str = str(call_wall) if call_wall else "N/A"
        above_str = f"+{above_call}pts above" if above_call and above_call > 0 else (f"{above_call}pts below" if above_call else "N/A")
        gex_str = f"{gex_regime} ${gex_total_m}M flip {gamma_flip} VIX {vix}"
        cot_str = f"{cot_specs:,} specs / {cot_comms:+,} comms" if cot_specs else "N/A"
        flow_parts = [f"SPY SV {sv_pct:.1f}%"]
        if qqq_sv_delta is not None:
            flow_parts.append(f"QQQ {qqq_sv_delta:+.1f}pp 1d")
        if absorption:
            flow_parts.append(f"ABSORPTION {absorption_price} at {absorption_ratio}x vol")
        flow_str = " / ".join(flow_parts)
        catalyst_str = f"{fed_event} in {fed_hours:.1f}h" if fed_hours and fed_event else "none"
        alpha_str = f"{alpha_verdict} {alpha_conf:.0%}" if alpha_verdict and alpha_conf else "N/A"

        # ── Politician cluster signal ─────────────────────────────────────────
        pol_cluster = layers.get("politician_cluster", 0) or 0
        pol_signal_val = layers.get("politician_signal", "NONE") or "NONE"
        has_pol_buy = pol_cluster >= 2 and "BUY" in str(pol_signal_val).upper()

        # Count bullish signals for COMBINED (now 5 signals)
        bullish_count = sum([
            cot_specs < -80000,                               # crowded short = squeeze fuel
            above_call is not None and above_call > 0,       # above call wall
            absorption is True,                               # absorption at close
            qqq_sv_delta is not None and qqq_sv_delta > 10,  # QQQ reshort spike
            has_pol_buy,                                      # politician cluster buy
        ])
        combined_str = f"{bullish_count}/5 BULLISH signals"

        # ── COMBINED verdict — dynamic based on bullish count ───────────────────
        if bullish_count >= 4:
            combined_verdict = "STRONG_BUY"
        elif bullish_count >= 3:
            combined_verdict = "BUY"
        elif bullish_count >= 2:
            combined_verdict = "HOLD"
        elif bullish_count == 1:
            combined_verdict = "WATCH"
        else:
            combined_verdict = "NEUTRAL"

        # ── Walls hint — conditional on position relative to call wall ────────
        if above_call is not None and above_call > 2:
            walls_hint = f"SPY is {above_call}pts ABOVE the {call_wall} call wall — this is breakout territory, dealers must buy to hedge = self-reinforcing"
            walls_verdict = "BREAKOUT"
        elif above_call is not None and above_call > 0:
            walls_hint = f"SPY is {above_call}pts above the {call_wall} call wall — just cleared resistance, watching for retest"
            walls_verdict = "BULLISH"
        elif above_call is not None and above_call > -5:
            walls_hint = f"SPY is {abs(above_call)}pts BELOW the {call_wall} call wall — resistance overhead, needs to reclaim"
            walls_verdict = "RESISTANCE"
        else:
            walls_hint = f"SPY is {abs(above_call) if above_call else '?'}pts below the {call_wall} call wall"
            walls_verdict = "BEARISH"

        # ── GEX hint — correct dealer mechanics ───────────────────────────────
        if "POSITIVE" in gex_regime:
            gex_hint = f"POSITIVE GEX ${gex_total_m}M: dealers are LONG gamma — they buy dips and sell rips, suppressing volatility. Moves are dampened. Good for slow grind up."
            gex_verdict = "VOL_SUPPRESSED"
        elif "NEGATIVE" in gex_regime:
            gex_hint = f"NEGATIVE GEX ${gex_total_m}M: dealers are SHORT gamma — they sell into drops and buy into rips, AMPLIFYING moves. Snap-back velocity is high."
            gex_verdict = "VOL_AMPLIFIED"
        else:
            gex_hint = f"GEX ${gex_total_m}M regime {gex_regime}: transitional — watch for flip at {gamma_flip}"
            gex_verdict = "NEUTRAL"

        # ── Flow hints — split into DP, QQQ delta, absorption ────────────────
        flow_dp_hint = (
            f"SPY dark pool short vol {sv_pct:.1f}% — "
            f"{'above 55% = institutions distributing' if sv_pct > 55 else 'below 45% = institutions accumulating' if sv_pct < 45 else 'neutral 45-55% range'}"
        )

        flow_qqq_hint = ""
        if qqq_sv_delta is not None and abs(qqq_sv_delta) > 5:
            if qqq_sv_delta > 10:
                flow_qqq_hint = f"QQQ short vol spiked +{qqq_sv_delta}pp in 1 day — institutions RE-SHORTING into strength. When SPY is above call wall, this is squeeze fuel (shorts will be forced to cover)."
            elif qqq_sv_delta > 5:
                flow_qqq_hint = f"QQQ short vol up +{qqq_sv_delta}pp — mild re-shorting, watch for acceleration."
            else:
                flow_qqq_hint = f"QQQ short vol down {qqq_sv_delta}pp — short covering in progress."

        flow_absorption_hint = ""
        if absorption:
            flow_absorption_hint = f"ABSORPTION DETECTED at ${absorption_price} ({absorption_ratio}x avg vol, near-zero price move) — large buyer absorbing supply. This is a pre-move signal: price held despite heavy volume = sellers exhausted."

        # ── Smart money string ────────────────────────────────────────────────
        smart_money_str = ""
        if has_pol_buy:
            smart_money_str = f"CLUSTER_BUY: {pol_cluster} politicians buying {', '.join((layers.get('politician_tickers') or [])[:3])}"

        # ── Catalyst hint ─────────────────────────────────────────────────────
        if fed_hours and fed_event and fed_hours < 36 and cot_specs < -80000:
            catalyst_hint = f"{fed_event} in {fed_hours:.1f}h with {abs(cot_specs):,} specs net short = DETONATOR — forced covering when data drops"
            catalyst_verdict = "DETONATOR"
        elif fed_hours and fed_event and fed_hours <= 4:
            catalyst_hint = f"{fed_event} in {fed_hours:.1f}h — VETO ZONE, stay flat until event passes"
            catalyst_verdict = "VETO"
        elif fed_hours and fed_event:
            catalyst_hint = f"{fed_event} in {fed_hours:.1f}h — approaching catalyst, size accordingly"
            catalyst_verdict = "WATCH"
        else:
            catalyst_hint = "no major catalyst in next 36h — clean tape"
            catalyst_verdict = "CLEAR"

        # ── COT verdict ───────────────────────────────────────────────────────
        cot_verdict = "SQUEEZE_FUEL" if cot_specs < -80000 else "NEUTRAL"

        # ── FLOW_DP verdict ───────────────────────────────────────────────────
        flow_dp_verdict = "DISTRIBUTING" if sv_pct > 55 else "ACCUMULATING" if sv_pct < 45 else "NEUTRAL"

        # ── Build FLOW_QQQ and FLOW_ABS blocks conditionally ─────────────────
        flow_qqq_block = ""
        if qqq_sv_delta is not None:
            qqq_verdict = "SQUEEZE_FUEL" if qqq_sv_delta > 10 else "NEUTRAL"
            flow_qqq_block = f',"FLOW_QQQ":{{"number":"QQQ delta {qqq_sv_delta}pp","read":"FILL — {flow_qqq_hint}","verdict":"{qqq_verdict}","invalidation":"QQQ SV reverts next session"}}'

        flow_abs_block = ""
        if absorption:
            flow_abs_block = f',"FLOW_ABS":{{"number":"absorption at {absorption_price}","read":"FILL — {flow_absorption_hint}","verdict":"ACCUMULATION","invalidation":"price breaks below absorption level"}}'

        # ── SMART_MONEY block (only if politician cluster buy) ────────────────
        smart_money_block = ""
        if has_pol_buy:
            smart_money_block = f',"SMART_MONEY":{{"number":"{smart_money_str}","read":"FILL — politicians buying non-routine positions. They win 3-6 weeks out. This is a directional signal not a timing signal.","verdict":"BULLISH","invalidation":"routine 10b5-1 plan filing"}}'

        prompt = f"""Output JSON only. Fill in each "read" field with one specific sentence using the numbers in "number". No markdown.

{{"COT":{{"number":"{cot_str}","read":"FILL — {cot_specs:,} specs are net short. Explain: when a catalyst hits, these shorts MUST cover = forced buying = price goes up regardless of fundamentals. This is squeeze fuel, not a bearish signal.","verdict":"{cot_verdict}","invalidation":"specs add to shorts next report"}},"WALLS":{{"number":"SPY {spy_spot_str} / call wall {call_wall_str} / {above_str}","read":"FILL — {walls_hint}","verdict":"{walls_verdict}","invalidation":"SPY closes below {call_wall_str}"}},"GEX":{{"number":"{gex_str}","read":"FILL — {gex_hint}","verdict":"{gex_verdict}","invalidation":"GEX flips negative"}},"FLOW_DP":{{"number":"SPY SV {sv_pct:.1f}%","read":"FILL — {flow_dp_hint}","verdict":"{flow_dp_verdict}","invalidation":"SV% trend reverses"}}{flow_qqq_block}{flow_abs_block},"CATALYST":{{"number":"{catalyst_str}","read":"FILL — {catalyst_hint}","verdict":"{catalyst_verdict}","invalidation":"{fed_event} miss triggers risk-off"}},"COMBINED":{{"number":"{combined_str} / alpha {alpha_str}","read":"FILL — {bullish_count} of 5 signals aligned: SPY {above_str} call wall {call_wall_str}, {fed_event} approaching. Explain why this combination is actionable.","verdict":"{combined_verdict}","invalidation":"SPY breaks below {call_wall_str}"}}{smart_money_block}}}"""

        try:
            from backend.app.graph.openrouter_client import call_openrouter as _call_or
            from backend.app.graph.openrouter_client import extract_json as _extract_json
            response = _call_or(
                prompt=prompt,
                role="explain",
                max_tokens=700,
                timeout=20,
                use_cache=False,  # always fresh — data changes every call
            )
            raw_content = response.get("content", "")
            if not raw_content:
                raise ValueError("Empty response from OpenRouter")

            parsed = _extract_json(raw_content)
            if not parsed:
                raise ValueError(f"JSON parse failed. Raw: {raw_content[:200]}")

            # Format each signal block into a labeled string for the UI
            def _fmt(block: dict, label: str) -> str:
                if not block:
                    return ""
                number = block.get("number", "")
                read = block.get("read", "")
                verdict = block.get("verdict", "")
                inv = block.get("invalidation", "")
                parts = []
                if number:
                    parts.append(f"[{number}]")
                if read:
                    parts.append(read)
                if verdict:
                    parts.append(f"→ {verdict}")
                if inv:
                    parts.append(f"| Invalidated if: {inv}")
                return " ".join(parts)

            cot_text = _fmt(parsed.get("COT", {}), "COT")
            walls_text = _fmt(parsed.get("WALLS", {}), "WALLS")
            gex_text = _fmt(parsed.get("GEX", {}), "GEX")
            flow_dp_text = _fmt(parsed.get("FLOW_DP", {}), "FLOW_DP")
            flow_qqq_text = _fmt(parsed.get("FLOW_QQQ", {}), "FLOW_QQQ")
            flow_abs_text = _fmt(parsed.get("FLOW_ABS", {}), "FLOW_ABS")
            catalyst_text = _fmt(parsed.get("CATALYST", {}), "CATALYST")
            combined_text = _fmt(parsed.get("COMBINED", {}), "COMBINED")
            smart_money_text = _fmt(parsed.get("SMART_MONEY", {}), "SMART_MONEY")

            # ── Deterministic reads for auxiliary scorers (no LLM needed) ──────
            _vix_val = layers.get("vix")
            _vix_regime = layers.get("vix_regime") or ("EXTREME_FEAR" if _vix_val and _vix_val > 30 else "ELEVATED" if _vix_val and _vix_val > 20 else "SUPPRESSED" if _vix_val and _vix_val < 16 else "NORMAL")
            _rsi = layers.get("rsi_14")
            _oil_chg = layers.get("oil_pct_change")
            _days_opex = layers.get("days_to_opex")
            _pin = layers.get("pin_strike")
            _sv_delta = layers.get("sv_2d_delta")

            sentiment_text = (
                f"[VIX {_vix_val}] {_vix_regime} — {'extreme fear, snap-back risk' if _vix_val and _vix_val > 30 else 'elevated fear, watch for vol crush' if _vix_val and _vix_val > 20 else 'suppressed vol, dealers long gamma' if _vix_val and _vix_val < 16 else 'normal vol regime'}"
                if _vix_val else "VIX unavailable"
            )
            tech_text = (
                f"[RSI-14 {_rsi}] {'OVERSOLD — potential reversal' if _rsi and _rsi < 30 else 'OVERBOUGHT — caution on longs' if _rsi and _rsi > 70 else 'neutral momentum'}"
                if _rsi else "RSI unavailable"
            )
            geo_text = (
                f"[Oil {_oil_chg:+.1f}%] GEO WARNING — crude spike signals risk-off"
                if _oil_chg and _oil_chg > 4
                else f"[Oil {_oil_chg:+.1f}%] no geo risk" if _oil_chg else "Oil data unavailable"
            )
            opex_text = (
                f"[{_days_opex}d to OPEX] pinning window active near {_pin}" if _days_opex is not None and _days_opex <= 3
                else f"[{_days_opex}d to OPEX] approaching — watch {_pin}" if _days_opex is not None and _days_opex <= 7
                else f"[{_days_opex}d to OPEX] no pinning pressure" if _days_opex is not None
                else "OPEX data unavailable"
            )
            dp_trend_text = (
                f"[SPY SV {layers.get('sv_pct_today', '?')}% / {_sv_delta:+.1f}pp 2d] {'ACCUMULATION — institutions reducing shorts' if _sv_delta and _sv_delta < -5 else 'DISTRIBUTION — institutions increasing shorts' if _sv_delta and _sv_delta > 5 else 'neutral trend'}"
                if _sv_delta is not None else "DP trend unavailable"
            )

            return {
                "COT": cot_text,
                "GEX": gex_text,
                # Backward compat: FED_DP still set to the DP read so existing consumers don't break
                "FED_DP": flow_dp_text,
                # New split FLOW keys
                "FLOW_DP": flow_dp_text,
                "FLOW_QQQ": flow_qqq_text,
                "FLOW_ABS": flow_abs_text,
                # BRAIN = smart money / politician signal (not catalyst)
                "BRAIN": smart_money_text or combined_text,
                "COMBINED": combined_text,
                # Extra structured fields for frontend
                "WALLS": walls_text,
                "CATALYST": catalyst_text,
                "SMART_MONEY": smart_money_text,
                # Auxiliary scorer reads (deterministic, no LLM)
                "SENTIMENT": sentiment_text,
                "TECH": tech_text,
                "GEO": geo_text,
                "OPEX": opex_text,
                "DP_TREND": dp_trend_text,
                "signal_reads": parsed,  # raw JSON for any consumer that wants it
                "_unified": True,
                "_model": response.get("model", "unknown"),
                "_source": response.get("source", "unknown"),
            }
        except Exception as e:
            logger.warning(f"explain_unified failed: {e} — falling back to explain_all()")
            return self.explain_all(layers)
