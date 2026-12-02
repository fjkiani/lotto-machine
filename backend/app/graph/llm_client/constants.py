"""Model ids, API roots, and path constants for the LLM client package."""
from __future__ import annotations

import re
from pathlib import Path
from typing import List

# llm_client/constants.py -> parents[4] = repo root
# (llm_client -> graph -> app -> backend -> repo)
_REPO_ROOT = Path(__file__).resolve().parents[4]
_NODE_CLIENT = _REPO_ROOT / "llm" / "client.mjs"

OPENROUTER_MODEL = "baidu/ernie-5.5-flash-preview:free"
# Rotating free pool (probe 2026-12-01). Preferred pin stays first via openrouter_model_pool().
# Override with CSV env OPENROUTER_FREE_MODELS. Skip dead/429 corpses at runtime.
OPENROUTER_FREE_MODELS: List[str] = [
    "baidu/ernie-5.5-flash-preview:free",
    "particle-ai/particle-1:free",
    "liquid/lfm-3-1.7b:free",
    "openrouter/free",
    "recursive/flint-v1.0:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
]
GROK_MODEL = "grok-4"
# Live models.list names (Gemma default from live list: gemma-4-31b-it + gemma-4-26b-a4b-it).
GEMINI_DECISION_MODEL = "models/gemini-decision-1"
GEMINI_MID_MODEL = "models/gemini-3.8-flash"
GEMINI_TOP_MODEL = "models/gemini-4-hydrogen"
# Prefer the larger listed Gemma instruct; override via GEMINI_MODEL_GEMMA / GOOGLE_GEMMA_MODEL.
GEMINI_GEMMA_MODEL = "models/gemma-4-31b-it"
GEMINI_API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_DECISIONS_URL = f"{GEMINI_API_ROOT}/decisions"

_SECRET_RE = re.compile(
    r"(sk-or-v1-[A-Za-z0-9]+|grok_[A-Za-z0-9_]+|Bearer\s+\S+|AQ\.[A-Za-z0-9_\-]+|AIza[A-Za-z0-9_\-]+)",
    re.IGNORECASE,
)
