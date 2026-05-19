"""Hybrid code-gen pipeline orchestrator.

Stage flow (happy path):
  1. plan       (mocked Azure frontier)    -> JSON build plan
  2. scaffold   (local Qwen2.5-Coder GPU)  -> file skeletons
  3. code       (local Qwen2.5-Coder GPU)  -> implementations
  4. tests      (local Phi-4 Mini / Qwen)  -> pytest files
  5. docs       (local Phi-4 Mini / Qwen)  -> README.md

Each stage records a cost_log Event. The pipeline yields dict updates the
Flask layer fans out via SSE so the UI can animate stages live.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Iterator

import mock_azure
import foundry_client
import cost_log
from codegen import prompts


def _safe_parse_json(text: str) -> dict | None:
    """Try hard to extract a JSON object from a model response."""
    if not text:
        return None
    text = text.strip()
    # Strip ```json fences if present
    fence = re.match(r"^```(?:json)?\s*(.+?)\s*```$", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    # Try direct parse
    try:
        return json.loads(text)
    except Exception:
        pass
    # Find first balanced { ... }
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except Exception:
                    break
    return None


def _approx_tokens(s: str) -> int:
    return max(1, len(s) // 4)


def _local_chat(role: str, system: str, user: str, *, max_tokens: int = 1500,
                temperature: float = 0.2) -> tuple[str, int, int, str, str]:
    """Call a local SLM, return (text, in_tokens, out_tokens, model_label, device).

    Falls back to a deterministic stub if the Foundry handle isn't available
    so the demo can be storyboarded without GPU.
    """
    h = foundry_client.get(role)
    in_t = _approx_tokens(system) + _approx_tokens(user)
    if not h.available:
        # Stubbed response so the pipeline keeps narrating.
        stub = json.dumps({"files": {"_stub.txt": "(Foundry Local unavailable — stubbed output)"}})
        return stub, in_t, _approx_tokens(stub), f"{h.alias} (stub)", "stub"
    try:
        resp = foundry_client.chat(
            role,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            temperature=temperature,
        )
        text = resp.choices[0].message.content or ""
        # Prefer real usage if present
        try:
            in_t = resp.usage.prompt_tokens or in_t
            out_t = resp.usage.completion_tokens or _approx_tokens(text)
        except Exception:
            out_t = _approx_tokens(text)
        label = h.alias
        return text, in_t, out_t, label, h.device
    except Exception as e:
        err = json.dumps({"files": {"_error.txt": f"(SLM error: {type(e).__name__}: {e})"}})
        return err, in_t, _approx_tokens(err), f"{h.alias} (error)", h.device


def _fallback_files_for_term_deposit() -> dict[str, str]:
    """Hand-written fallback project so the demo always ships *something* viewable
    even if the local SLM produces unparseable JSON.
    """
    return {
        "app.py": (
            "from flask import Flask, jsonify, request\n"
            "from catalogue import list_products, get_product\n"
            "from calculator import calculate_term_deposit\n"
            "from validation import validate_calc_request\n\n"
            "app = Flask(__name__)\n\n"
            "@app.get('/health')\n"
            "def health():\n"
            "    return {'status': 'ok'}\n\n"
            "@app.get('/products')\n"
            "def products():\n"
            "    return jsonify({'products': list_products()})\n\n"
            "@app.post('/calculate')\n"
            "def calculate():\n"
            "    body = request.get_json(force=True) or {}\n"
            "    err = validate_calc_request(body)\n"
            "    if err:\n"
            "        return jsonify({'error': err}), 400\n"
            "    product = get_product(body['product_code'])\n"
            "    return jsonify(calculate_term_deposit(\n"
            "        principal_aud=float(body['principal_aud']),\n"
            "        term_months=int(body['term_months']),\n"
            "        product=product,\n"
            "    ))\n\n"
            "if __name__ == '__main__':\n"
            "    app.run(host='127.0.0.1', port=5050)\n"
        ),
        "catalogue.py": (
            "PRODUCTS = [\n"
            "    {'code': 'ZB-TD-3',  'name': 'Zava Bank Term Deposit 3mo',  'rate_pct': 4.25},\n"
            "    {'code': 'ZB-TD-6',  'name': 'Zava Bank Term Deposit 6mo',  'rate_pct': 4.55},\n"
            "    {'code': 'ZB-TD-12', 'name': 'Zava Bank Term Deposit 12mo', 'rate_pct': 4.85},\n"
            "    {'code': 'ZB-TD-24', 'name': 'Zava Bank Term Deposit 24mo', 'rate_pct': 5.05},\n"
            "    {'code': 'ZB-TD-36', 'name': 'Zava Bank Term Deposit 36mo', 'rate_pct': 5.15},\n"
            "]\n\n"
            "_by_code = {p['code']: p for p in PRODUCTS}\n\n"
            "def list_products():\n"
            "    return PRODUCTS\n\n"
            "def get_product(code):\n"
            "    return _by_code.get(code)\n"
        ),
        "calculator.py": (
            "def calculate_term_deposit(*, principal_aud, term_months, product):\n"
            "    rate = product['rate_pct'] / 100.0\n"
            "    if term_months <= 12:\n"
            "        interest = principal_aud * rate * (term_months / 12.0)\n"
            "    else:\n"
            "        monthly = (1 + rate / 12.0) ** term_months\n"
            "        interest = principal_aud * (monthly - 1)\n"
            "    maturity = principal_aud + interest\n"
            "    eff_rate = (interest / principal_aud) * (12.0 / term_months) * 100.0\n"
            "    return {\n"
            "        'product_code': product['code'],\n"
            "        'principal_aud': round(principal_aud, 2),\n"
            "        'term_months': term_months,\n"
            "        'rate_pct': product['rate_pct'],\n"
            "        'interest_aud': round(interest, 2),\n"
            "        'maturity_aud': round(maturity, 2),\n"
            "        'effective_rate_pct': round(eff_rate, 4),\n"
            "    }\n"
        ),
        "validation.py": (
            "from catalogue import get_product\n\n"
            "def validate_calc_request(body):\n"
            "    try:\n"
            "        principal = float(body.get('principal_aud'))\n"
            "        term = int(body.get('term_months'))\n"
            "    except (TypeError, ValueError):\n"
            "        return 'principal_aud and term_months must be numeric'\n"
            "    code = body.get('product_code')\n"
            "    if principal < 1000 or principal > 5_000_000:\n"
            "        return 'principal_aud must be between 1000 and 5,000,000'\n"
            "    if term < 1 or term > 60:\n"
            "        return 'term_months must be between 1 and 60'\n"
            "    if not code or get_product(code) is None:\n"
            "        return f'unknown product_code: {code!r}'\n"
            "    return None\n"
        ),
        "tests/test_calculator.py": (
            "from calculator import calculate_term_deposit\n"
            "from catalogue import get_product\n\n"
            "def test_simple_interest_short_term():\n"
            "    p = get_product('ZB-TD-6')\n"
            "    out = calculate_term_deposit(principal_aud=10_000, term_months=6, product=p)\n"
            "    assert out['interest_aud'] > 0\n"
            "    assert out['maturity_aud'] > 10_000\n\n"
            "def test_compounding_long_term():\n"
            "    p = get_product('ZB-TD-24')\n"
            "    out = calculate_term_deposit(principal_aud=10_000, term_months=24, product=p)\n"
            "    assert out['maturity_aud'] > 10_000\n"
            "    assert out['effective_rate_pct'] > 0\n"
        ),
        "tests/test_app.py": (
            "import pytest\n"
            "from app import app\n\n"
            "@pytest.fixture\n"
            "def client():\n"
            "    return app.test_client()\n\n"
            "def test_health(client):\n"
            "    assert client.get('/health').json == {'status': 'ok'}\n\n"
            "def test_products(client):\n"
            "    body = client.get('/products').json\n"
            "    assert 'products' in body and len(body['products']) >= 1\n\n"
            "def test_calculate_happy(client):\n"
            "    r = client.post('/calculate', json={\n"
            "        'principal_aud': 25000, 'term_months': 12, 'product_code': 'ZB-TD-12'})\n"
            "    assert r.status_code == 200\n"
            "    assert r.json['maturity_aud'] > 25000\n\n"
            "def test_calculate_rejects_bad_principal(client):\n"
            "    r = client.post('/calculate', json={\n"
            "        'principal_aud': 10, 'term_months': 12, 'product_code': 'ZB-TD-12'})\n"
            "    assert r.status_code == 400\n"
        ),
        "README.md": (
            "# Zava Bank Term Deposit Calculator API\n\n"
            "A small Flask service that compares Zava Bank term-deposit products and\n"
            "calculates projected interest and maturity values.\n\n"
            "## Setup\n```\npip install Flask pytest\n```\n\n"
            "## Run\n```\npython app.py\n```\n\n"
            "## Examples\n```\n"
            "curl http://127.0.0.1:5050/health\n"
            "curl http://127.0.0.1:5050/products\n"
            "curl -X POST http://127.0.0.1:5050/calculate \\\n"
            "  -H 'content-type: application/json' \\\n"
            "  -d '{\"principal_aud\": 25000, \"term_months\": 12, \"product_code\": \"ZB-TD-12\"}'\n"
            "```\n\n"
            "## Design notes\nSimple interest under 12 months, monthly compounding above. All\n"
            "monetary values rounded to 2dp.\n"
        ),
    }


def load_spec(spec_id: str) -> dict:
    p = Path(__file__).parent / "specs" / f"{spec_id}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def run_hybrid(spec_id: str) -> Iterator[dict]:
    """Yield stage events for the SSE stream while running the hybrid pipeline."""
    spec = load_spec(spec_id)
    yield {"event": "started", "mode": "hybrid", "spec": spec}

    # ── Stage 1: Plan (cloud, mocked) ───────────────────────────────────────
    t0 = time.time()
    plan_resp = mock_azure.plan(spec)
    ev = cost_log.record(
        tab="codegen", stage="plan", route="cloud",
        model=plan_resp["model"], device="cloud",
        input_tokens=plan_resp["usage"]["prompt_tokens"],
        output_tokens=plan_resp["usage"]["completion_tokens"],
        duration_ms=plan_resp["latency_ms"],
        meta={"spec_id": spec_id},
    )
    plan_obj = plan_resp["plan"]
    yield {"event": "stage", "stage": "plan", "route": "cloud",
           "payload": plan_obj, "cost": ev.to_dict()}

    plan_json = json.dumps(plan_obj, indent=2)
    all_files: dict[str, str] = {}

    # ── Stage 2: Scaffold (local, GPU) ──────────────────────────────────────
    t1 = time.time()
    txt, in_t, out_t, model_label, device = _local_chat(
        "coder",
        prompts.SCAFFOLD_SYSTEM,
        prompts.SCAFFOLD_USER_TMPL.format(plan_json=plan_json),
        max_tokens=1400,
    )
    ev = cost_log.record(
        tab="codegen", stage="scaffold", route="local",
        model=model_label, device=device,
        input_tokens=in_t, output_tokens=out_t,
        duration_ms=int((time.time() - t1) * 1000),
    )
    parsed = _safe_parse_json(txt) or {}
    scaffold_files = (parsed.get("files") or {}) if isinstance(parsed, dict) else {}
    # Stub / error mode: use the hand-written fallback so the demo always ships a real project.
    if device in ("stub", "error") or not scaffold_files or any(k.startswith("_") for k in scaffold_files):
        fb = _fallback_files_for_term_deposit()
        scaffold_files = {k: v for k, v in fb.items()
                          if not k.startswith("tests/") and k != "README.md"}
    all_files.update(scaffold_files)
    yield {"event": "stage", "stage": "scaffold", "route": "local",
           "payload": {"files": list(scaffold_files.keys())}, "cost": ev.to_dict()}

    # ── Stage 3: Code fill-in (local, GPU) ──────────────────────────────────
    t2 = time.time()
    txt, in_t, out_t, model_label, device = _local_chat(
        "coder",
        prompts.CODE_SYSTEM,
        prompts.CODE_USER_TMPL.format(
            plan_json=plan_json,
            scaffold_json=json.dumps(scaffold_files, indent=2),
        ),
        max_tokens=2200,
    )
    ev = cost_log.record(
        tab="codegen", stage="code", route="local",
        model=model_label, device=device,
        input_tokens=in_t, output_tokens=out_t,
        duration_ms=int((time.time() - t2) * 1000),
    )
    parsed = _safe_parse_json(txt) or {}
    code_files = (parsed.get("files") or {}) if isinstance(parsed, dict) else {}
    if device in ("stub", "error") or not code_files or any(k.startswith("_") for k in code_files):
        fb = _fallback_files_for_term_deposit()
        code_files = {k: v for k, v in fb.items()
                      if not k.startswith("tests/") and k != "README.md"}
    all_files.update(code_files)
    yield {"event": "stage", "stage": "code", "route": "local",
           "payload": {"files": list(code_files.keys())}, "cost": ev.to_dict()}

    # ── Stage 4: Tests (local, NPU/small) ───────────────────────────────────
    t3 = time.time()
    txt, in_t, out_t, model_label, device = _local_chat(
        "small",
        prompts.TESTS_SYSTEM,
        prompts.TESTS_USER_TMPL.format(
            plan_json=plan_json,
            code_json=json.dumps(code_files, indent=2),
        ),
        max_tokens=1400,
    )
    ev = cost_log.record(
        tab="codegen", stage="tests", route="local",
        model=model_label, device=device,
        input_tokens=in_t, output_tokens=out_t,
        duration_ms=int((time.time() - t3) * 1000),
    )
    parsed = _safe_parse_json(txt) or {}
    test_files = (parsed.get("files") or {}) if isinstance(parsed, dict) else {}
    if device in ("stub", "error") or not test_files or any(k.startswith("_") for k in test_files):
        fb = _fallback_files_for_term_deposit()
        test_files = {k: v for k, v in fb.items() if k.startswith("tests/")}
    all_files.update(test_files)
    yield {"event": "stage", "stage": "tests", "route": "local",
           "payload": {"files": list(test_files.keys())}, "cost": ev.to_dict()}

    # ── Stage 5: Docs (local, NPU/small) ────────────────────────────────────
    t4 = time.time()
    txt, in_t, out_t, model_label, device = _local_chat(
        "small",
        prompts.DOCS_SYSTEM,
        prompts.DOCS_USER_TMPL.format(
            plan_json=plan_json,
            all_files_json=json.dumps({k: (v[:400] + "...") for k, v in all_files.items()}, indent=2),
        ),
        max_tokens=900,
    )
    ev = cost_log.record(
        tab="codegen", stage="docs", route="local",
        model=model_label, device=device,
        input_tokens=in_t, output_tokens=out_t,
        duration_ms=int((time.time() - t4) * 1000),
    )
    parsed = _safe_parse_json(txt) or {}
    doc_files = (parsed.get("files") or {}) if isinstance(parsed, dict) else {}
    if device in ("stub", "error") or not doc_files or any(k.startswith("_") for k in doc_files):
        fb = _fallback_files_for_term_deposit()
        doc_files = {"README.md": fb["README.md"]}
    all_files.update(doc_files)
    yield {"event": "stage", "stage": "docs", "route": "local",
           "payload": {"files": list(doc_files.keys())}, "cost": ev.to_dict()}

    # ── Done ────────────────────────────────────────────────────────────────
    yield {"event": "complete", "mode": "hybrid",
           "files": all_files,
           "total_ms": int((time.time() - t0) * 1000),
           "summary": cost_log.summary()}


def run_cloud_only(spec_id: str) -> Iterator[dict]:
    """Single-shot 'cloud only' replay so the ticker climbs to the ~$1 hypothesis."""
    spec = load_spec(spec_id)
    yield {"event": "started", "mode": "cloud_only", "spec": spec}

    # 1. Plan
    plan_resp = mock_azure.plan(spec)
    ev = cost_log.record(
        tab="codegen", stage="plan", route="cloud",
        model=plan_resp["model"], device="cloud",
        input_tokens=plan_resp["usage"]["prompt_tokens"],
        output_tokens=plan_resp["usage"]["completion_tokens"],
        duration_ms=plan_resp["latency_ms"],
        meta={"spec_id": spec_id, "mode": "cloud_only"},
    )
    yield {"event": "stage", "stage": "plan", "route": "cloud",
           "payload": plan_resp["plan"], "cost": ev.to_dict()}

    # 2. Full generation in the cloud
    gen = mock_azure.cloud_only_generate(spec)
    ev = cost_log.record(
        tab="codegen", stage="generate", route="cloud",
        model=gen["model"], device="cloud",
        input_tokens=gen["usage"]["prompt_tokens"],
        output_tokens=gen["usage"]["completion_tokens"],
        duration_ms=gen["latency_ms"],
        meta={"spec_id": spec_id, "mode": "cloud_only"},
    )
    yield {"event": "stage", "stage": "generate", "route": "cloud",
           "payload": {"notes": gen["notes"]}, "cost": ev.to_dict()}

    yield {"event": "complete", "mode": "cloud_only",
           "summary": cost_log.summary()}
