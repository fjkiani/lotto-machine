"""Signal Brain master row — mapper + prepend. No network."""
from datetime import datetime, timezone

from live_monitoring.agents.signal_brain.models import (
    Bias,
    ConfluenceScore,
    TradeRecommendation,
    SynthesisResult,
    MarketContext,
)
from backend.app.signals.sources.synthesis_source import (
    prepend_synthesis,
    row_from_synthesis,
)


def _result(action: str = "WAIT") -> SynthesisResult:
    rec = TradeRecommendation(
        action=action,
        symbol="SPY",
        entry_price=728.0,
        stop_price=733.0,
        target_price=715.5,
        size="HALF",
        risk_reward=2.5,
        primary_reason="SPY and QQQ both at support",
        why_this_level="clustered prints",
        risks=["wall still overhead"],
        wait_for="Wait for a retest of 728",
    )
    return SynthesisResult(
        timestamp=datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc),
        symbols=["SPY", "QQQ"],
        context=MarketContext(timestamp=datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)),
        confluence=ConfluenceScore(score=62, bias=Bias.BULLISH),
        recommendation=rec,
        thinking="Clustered 728.00-728.40 into one zone.\nQQQ confirms.",
        cross_asset_detail="SPY + QQQ both at support",
    )


def test_wait_maps_to_watch_and_pins_master():
    row = row_from_synthesis(_result("WAIT"))
    assert row is not None
    assert row["source"] == "SignalBrain"
    assert row["type"] == "SYNTHESIS"
    assert row["action"] == "WATCH"
    assert row["confidence"] == 62.0
    assert row["is_master"] is True
    assert row["symbol"] == "SPY"
    assert row["entry_price"] == 728.0
    assert "SPY + QQQ both at support" in row["reasoning"][0] or "SPY + QQQ both at support" in row["reasoning"]
    assert any("retest" in w for w in row["warnings"])
    assert row["technical_context"]["trigger_source"] == "signal_brain"


def test_prepend_keeps_raw_stack_and_drops_duplicate_brain_rows():
    raw = [
        {"source": "AlertDB", "type": "DP", "symbol": "SPY", "action": "SHORT", "is_master": False},
        {"source": "SignalBrain", "type": "SYNTHESIS", "symbol": "SPY", "action": "LONG"},
    ]
    row = row_from_synthesis(_result("SHORT"))
    out = prepend_synthesis(raw, row)
    assert out[0]["source"] == "SignalBrain"
    assert out[0]["action"] == "SHORT"
    assert out[0]["is_master"] is True
    assert len(out) == 2
    assert out[1]["source"] == "AlertDB"


def test_prepend_none_leaves_stack():
    raw = [{"source": "LiveMonitor", "type": "SELLOFF", "symbol": "QQQ", "action": "SHORT"}]
    assert prepend_synthesis(raw, None) == raw


def test_fetch_clusters_stack_without_calling_yahoo(monkeypatch):
    import yfinance

    def _boom(*_a, **_k):
        raise AssertionError("yfinance must not run inside the signals request")

    monkeypatch.setattr(yfinance, "Ticker", _boom)
    from backend.app.signals.sources import synthesis_source as src

    src._CACHE["row"] = None
    src._CACHE["key"] = ""
    src._CACHE["ts"] = 0.0
    row = src.fetch_synthesis_master(
        [
            {
                "symbol": "SPY",
                "source": "AlertDB",
                "action": "SHORT",
                "entry_price": 728.32,
                "stop_price": 733.0,
                "target_price": 720.0,
            },
            {
                "symbol": "QQQ",
                "source": "AlertDB",
                "action": "SHORT",
                "entry_price": 650.76,
                "stop_price": 655.0,
                "target_price": 640.0,
            },
        ]
    )
    assert row is not None
    assert row["source"] == "SignalBrain"
    assert row["type"] == "SYNTHESIS"
    assert row["is_master"] is True
    assert row["symbol"] in {"SPY", "QQQ"}
    assert row["action"] in {"LONG", "SHORT", "WATCH", "AVOID"}


def test_spy_only_stack_does_not_invent_a_qqq_price(monkeypatch):
    import yfinance

    monkeypatch.setattr(yfinance, "Ticker", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("yahoo")))
    from backend.app.signals.sources import synthesis_source as src

    seen = []
    real = src.fetch_synthesis_master

    class _Brain:
        def __init__(self):
            self.clusterer = self
            self.cross_asset_analyzer = self
            self.confluence_scorer = self
            self.synthesizer = self

        def cluster_levels(self, levels, price, symbol):
            seen.append((symbol, price, len(levels)))
            return [], []

        def _build_state(self, symbol, price, supports, resistances):
            seen.append(("state", symbol, price))
            return None

        def analyze(self, spy_state, qqq_state):
            return {"signal": "NEUTRAL", "detail": "", "boost": 0}

        def calculate(self, spy_state, qqq_state, context, cross):
            from live_monitoring.agents.signal_brain.models import Bias, ConfluenceScore
            return ConfluenceScore(score=10, bias=Bias.NEUTRAL)

        def synthesize(self, spy_state, qqq_state, context, confluence, cross):
            assert qqq_state is None
            assert context.qqq_price == 0
            from live_monitoring.agents.signal_brain.models import SynthesisResult, MarketContext
            from datetime import datetime, timezone
            return SynthesisResult(
                timestamp=datetime.now(timezone.utc),
                symbols=["SPY"],
                context=MarketContext(),
                confluence=confluence,
                recommendation=None,
            )

    monkeypatch.setattr(
        "live_monitoring.agents.signal_brain.SignalBrainEngine",
        _Brain,
    )
    src._CACHE["row"] = None
    src._CACHE["ts"] = 0.0
    row = src.fetch_synthesis_master(
        [{"symbol": "SPY", "source": "AlertDB", "action": "SHORT", "entry_price": 728.32, "stop_price": 733.0, "target_price": 720.0}]
    )
    assert row is None
    assert ("QQQ", 728.32, 0) not in seen
    assert not any(item[0] == "state" and item[1] == "QQQ" for item in seen)
    assert real


def test_missing_recommendation_returns_none():
    result = _result()
    result.recommendation = None
    assert row_from_synthesis(result) is None
