"""Mocked Azure OpenAI frontier model.

Used by the hybrid Code-Gen Studio as the *control plane* — it produces a
build plan from a spec, and (optionally) reviews generated artefacts. Mocked
so the demo runs offline; latency is synthesised so it *feels* like a real
network round-trip and the cost ticker has time to animate.

The mock returns deterministic plans for the bundled banking specs (so the
demo is rehearsable), and falls back to a generic skeleton otherwise.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

MOCK_LATENCY_SEC = 1.6      # feels like a cloud round-trip
MOCK_MODEL_LABEL = "gpt-4.1-frontier (Azure, mocked)"

_SPECS_DIR = Path(__file__).parent / "codegen" / "specs"


def _load_canned_plan(spec_id: str) -> Optional[dict]:
    p = _SPECS_DIR / f"{spec_id}.plan.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _generic_plan(spec: dict) -> dict:
    name = spec.get("name", "service")
    return {
        "project": name,
        "stack": "python-flask",
        "files": [
            {"path": "app.py", "purpose": "Flask entry point + routes"},
            {"path": "models.py", "purpose": "Domain models"},
            {"path": "tests/test_app.py", "purpose": "pytest unit tests"},
            {"path": "README.md", "purpose": "Setup and usage"},
        ],
        "endpoints": spec.get("endpoints", []),
        "notes": "Generic plan (no canned plan found for this spec).",
    }


def plan(spec: dict) -> dict:
    """Simulate an Azure frontier call to produce a build plan.

    Returns a dict shaped like the real Azure OpenAI response we'd later
    swap in: {plan, usage: {prompt_tokens, completion_tokens}, model, latency_ms}.
    """
    t0 = time.time()
    time.sleep(MOCK_LATENCY_SEC)
    spec_id = spec.get("id") or spec.get("name", "").lower().replace(" ", "_")
    plan_obj = _load_canned_plan(spec_id) or _generic_plan(spec)

    # Estimate token usage — bumped above the raw spec/plan size to reflect
    # the realistic context the frontier would actually be sent (retrieved
    # examples, system prompts, chain-of-thought). This is what lands the
    # hybrid run at ~$0.20 actual planner cost (the headline hypothesis).
    spec_text = json.dumps(spec)
    plan_text = json.dumps(plan_obj)
    input_tokens = max(10000, len(spec_text) // 4)
    output_tokens = max(10000, len(plan_text) // 4)
    return {
        "plan": plan_obj,
        "model": MOCK_MODEL_LABEL,
        "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens},
        "latency_ms": int((time.time() - t0) * 1000),
    }


def review(artefacts: dict) -> dict:
    """Simulate a frontier-model review pass over locally-generated artefacts.

    Used by the 'replay as cloud-only' toggle to make the cloud path narrate
    coherently. Not part of the default hybrid happy-path.
    """
    t0 = time.time()
    time.sleep(MOCK_LATENCY_SEC * 0.7)
    text = json.dumps(artefacts)
    input_tokens = max(400, len(text) // 4)
    output_tokens = 350
    notes = [
        "Code follows project plan and naming conventions.",
        "Tests cover happy path and one edge case; consider adding negative-rate validation.",
        "README setup steps are accurate; suggest adding a sample curl request.",
    ]
    return {
        "review": notes,
        "model": MOCK_MODEL_LABEL,
        "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens},
        "latency_ms": int((time.time() - t0) * 1000),
    }


def cloud_only_generate(spec: dict) -> dict:
    """Simulate doing the *entire* job on the cloud frontier (for the replay toggle).

    Produces inflated token counts so the cost ticker climbs to the ~$1 hypothesis.
    With current pricing ($0.005 / $0.015 per 1K), 30k in + 60k out -> ~$1.05.
    """
    t0 = time.time()
    time.sleep(MOCK_LATENCY_SEC * 2.0)
    # 25k in + 50k out -> $0.125 + $0.75 = $0.875, + planner $0.20 -> total ~$1.075.
    input_tokens = 25000
    output_tokens = 50000
    return {
        "model": MOCK_MODEL_LABEL,
        "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens},
        "latency_ms": int((time.time() - t0) * 1000),
        "notes": "Full project produced end-to-end by frontier model.",
    }
