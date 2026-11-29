"""Unit tests for the 3-tier Google Gemini LLM wiring (no live network)."""
from backend.app.graph import llm_client, openrouter_client


def test_resolve_model_three_tiers(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_MODEL_DECISION", raising=False)
    monkeypatch.delenv("GEMINI_MODEL_MID", raising=False)
    monkeypatch.delenv("GEMINI_MODEL_TOP", raising=False)

    assert llm_client.resolve_model(provider="gemini", tier="decision") == "models/gemini-decision-1"
    assert llm_client.resolve_model(provider="gemini", tier="mid") == "models/gemini-3.8-flash"
    assert llm_client.resolve_model(provider="gemini", tier="top") == "models/gemini-4-hydrogen"


def test_role_tier_routing():
    assert openrouter_client.ROLE_TIER_REGISTRY["synthesis"] == "top"
    for mid_role in ("macro", "flow", "regime", "quick", "explain"):
        assert openrouter_client.ROLE_TIER_REGISTRY[mid_role] == "mid"


def test_decide_buy_sell_decision_tier_and_confidence_gate(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "AQ.fake_test_token_1234567890")

    def fake_decide(payload, questions=None, timeout=20.0, model=None):
        return {
            "status": 200,
            "model": "models/gemini-decision-1",
            "latency_ms": 320,
            "error": None,
            "usage": {"total_input_tokens": 200, "total_output_tokens": 0},
            "answers": {
                "action": {
                    "type": "choice",
                    "choice": "SHORT",
                    "confidence": 0.58,
                    "probabilities": {"LONG": 0.05, "SHORT": 0.58, "WATCH": 0.37},
                },
                "conviction": {"type": "score", "score": 2.4, "confidence": 0.4},
                "escalate_to_top": {"type": "noul", "noul": 0.71, "confidence": 0.71},
            },
        }

    monkeypatch.setattr(llm_client, "gemini_decide", fake_decide)

    raw = llm_client.decide_buy_sell({"symbol": "SPY"}, tier="decision")
    assert raw["action"] == "SHORT"
    assert raw["model"] == "models/gemini-decision-1"
    assert raw["confidence"] == 0.58
    assert raw["conviction_score"] == 2.4
    assert raw["escalate_prob"] == 0.71

    gated = llm_client.decide_buy_sell({"symbol": "SPY"}, tier="decision", min_confidence=0.65)
    assert gated["action"] == "WATCH"
    assert gated["raw_action"] == "SHORT"


def test_decide_buy_sell_cascade_escalates_on_disagreement(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "AQ.fake_test_token_1234567890")

    def fake_decide(payload, questions=None, timeout=20.0, model=None):
        return {
            "status": 200,
            "model": "models/gemini-decision-1",
            "latency_ms": 300,
            "error": None,
            "usage": {"total_input_tokens": 150, "total_output_tokens": 0},
            "answers": {
                "action": {
                    "type": "choice",
                    "choice": "SHORT",
                    "confidence": 0.61,
                    "probabilities": {"LONG": 0.09, "SHORT": 0.61, "WATCH": 0.30},
                },
                "conviction": {"type": "score", "score": 2.1, "confidence": 0.35},
                "escalate_to_top": {"type": "noul", "noul": 0.68, "confidence": 0.68},
            },
        }

    calls = []

    def fake_complete(messages, model, max_tokens, timeout, temperature, response_format):
        calls.append(model)
        if "3.8-flash" in model:
            return {
                "status": 200,
                "model": "models/gemini-3.8-flash",
                "content": '{"action":"WATCH","confidence":0.62,"sentence":"Mixed intraday flow."}',
                "latency_ms": 1800,
                "error": None,
            }
        return {
            "status": 200,
            "model": "models/gemini-4-hydrogen",
            "content": '{"action":"SHORT","confidence":0.81,"sentence":"Call wall breach with negative gamma favors downside."}',
            "latency_ms": 2600,
            "error": None,
        }

    monkeypatch.setattr(llm_client, "gemini_decide", fake_decide)
    monkeypatch.setattr(llm_client, "_gemini_complete", fake_complete)

    res = llm_client.decide_buy_sell({"symbol": "SPY"}, tier="cascade")
    assert res["tier"] == "cascade"
    assert res["action"] == "SHORT"
    assert res["model"] == "models/gemini-4-hydrogen"
    assert res["escalated_path"] == [
        "models/gemini-decision-1",
        "models/gemini-3.8-flash",
        "models/gemini-4-hydrogen",
    ]
    assert len(calls) == 2
