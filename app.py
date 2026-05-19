"""Zava Bank On-Device + Hybrid AI Showcase.

Single-file Flask app, inline HTML/CSS/JS. Sibling to surface-npu-demo.

Tabs:
  1. Hybrid Code-Gen Studio   — mocked Azure planner + local SLMs on GPU
  2. Customer Assistant        — local SLM, Zava Bank product Q&A
  3. Pre-Qual Helper           — local SLM, form fill + term explainers
  4. Money Insights            — local SLM, transaction categorisation
  5. Document Intelligence     — Tesseract OCR + local SLM extraction
  6. Cost Dashboard            — cumulative cost tally + savings %

All model calls fan through cost_log.record() so the live ticker stays honest.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
import zipfile
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

import cost_log
import foundry_client
import pricing
from codegen import pipeline

APP_DIR = Path(__file__).parent
STATIC_DIR = APP_DIR / "static"
DEMO_DIR = APP_DIR / "demo_data"

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


# ── Background warm-up so first demo click isn't cold ─────────────────────────
def _warmup():
    try:
        foundry_client.warmup()
    except Exception as e:
        print(f"  warmup failed: {e}", flush=True)


threading.Thread(target=_warmup, daemon=True).start()


# ─────────────────────────────────────────────────────────────────────────────
# System endpoints
# ─────────────────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    return jsonify({"status": "ok", "ts": time.time()})


@app.post("/warmup")
def warmup_endpoint():
    """Idempotent warmup of both model roles. Used by warmup.ps1 heartbeat."""
    return jsonify(foundry_client.warmup())


@app.get("/status")
def status():
    return jsonify({
        "foundry": foundry_client.status(),
        "pricing": pricing.constants(),
        "summary": cost_log.summary(),
    })


@app.get("/cost/snapshot")
def cost_snapshot():
    return jsonify({"events": cost_log.snapshot(), "summary": cost_log.summary()})


@app.post("/cost/reset")
def cost_reset():
    cost_log.reset()
    return jsonify({"ok": True})


@app.get("/cost/stream")
def cost_stream():
    q = cost_log.subscribe()

    def gen():
        try:
            # Initial summary so the client paints immediately
            yield f"event: hello\ndata: {json.dumps(cost_log.summary())}\n\n"
            while True:
                try:
                    ev = q.get(timeout=15)
                    yield cost_log.sse_format(ev)
                except Exception:
                    yield ": keepalive\n\n"
        finally:
            cost_log.unsubscribe(q)

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ─────────────────────────────────────────────────────────────────────────────
# Tab 1: Hybrid Code-Gen Studio
# ─────────────────────────────────────────────────────────────────────────────
@app.get("/codegen/specs")
def codegen_specs():
    specs = []
    for p in sorted((APP_DIR / "codegen" / "specs").glob("*.json")):
        if p.name.endswith(".plan.json"):
            continue
        try:
            specs.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return jsonify({"specs": specs})


def _stream_pipeline(it):
    def gen():
        files_payload = None
        for upd in it:
            if upd.get("event") == "complete":
                files_payload = upd.get("files")
            yield f"data: {json.dumps(upd)}\n\n"
        if files_payload is not None:
            # Final marker so client can finalise download link
            yield f"data: {json.dumps({'event': 'files_ready'})}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# Stash latest generated artefacts in memory keyed by spec for zip download.
_LAST_ARTEFACTS: dict[str, dict[str, str]] = {}
_ART_LOCK = threading.Lock()


@app.post("/codegen/run")
def codegen_run():
    body = request.get_json(silent=True) or {}
    spec_id = body.get("spec_id", "term_deposit_api")
    mode = body.get("mode", "hybrid")

    def gen():
        it = pipeline.run_hybrid(spec_id) if mode == "hybrid" else pipeline.run_cloud_only(spec_id)
        for upd in it:
            if upd.get("event") == "complete" and upd.get("files"):
                with _ART_LOCK:
                    _LAST_ARTEFACTS[spec_id] = upd["files"]
            yield f"data: {json.dumps(upd)}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/codegen/download/<spec_id>")
def codegen_download(spec_id):
    with _ART_LOCK:
        files = _LAST_ARTEFACTS.get(spec_id)
    if not files:
        return jsonify({"error": "no artefacts yet — run the pipeline first"}), 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, content in files.items():
            z.writestr(path, content)
    buf.seek(0)
    return Response(buf.read(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{spec_id}.zip"'})


# ─────────────────────────────────────────────────────────────────────────────
# Tab 2: Customer Assistant
# ─────────────────────────────────────────────────────────────────────────────
_PRODUCTS_CACHE: dict | None = None


def _load_products() -> dict:
    global _PRODUCTS_CACHE
    if _PRODUCTS_CACHE is None:
        p = DEMO_DIR / "products" / "zava_products.json"
        _PRODUCTS_CACHE = json.loads(p.read_text(encoding="utf-8"))
    return _PRODUCTS_CACHE


@app.post("/assistant/ask")
def assistant_ask():
    body = request.get_json(silent=True) or {}
    question = (body.get("question") or "").strip()
    if not question:
        return jsonify({"error": "question required"}), 400

    products = _load_products()
    system = (
        "You are a Zava Bank customer assistant. Answer in plain English, 2-4 sentences. "
        "Use ONLY the product information below. If the answer isn't there, say you'll "
        "connect them with a Zava Bank banker. Never give regulated financial advice.\n\n"
        f"PRODUCT KNOWLEDGE:\n{json.dumps(products, indent=2)[:3000]}"
    )

    h = foundry_client.get("small")
    t0 = time.time()
    if not h.available:
        answer = ("(Local model unavailable in this environment.) "
                  "Based on the catalogue, please contact a Zava Bank banker.")
        cost_log.record(tab="assistant", stage="answer", route="local",
                        model=f"{h.alias} (stub)", device="stub",
                        input_tokens=len(system) // 4, output_tokens=len(answer) // 4,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({"answer": answer, "stub": True})

    try:
        resp = foundry_client.chat(
            "small",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": question}],
            max_tokens=400, temperature=0.3,
        )
        answer = resp.choices[0].message.content or ""
        try:
            in_t = resp.usage.prompt_tokens
            out_t = resp.usage.completion_tokens
        except Exception:
            in_t = len(system + question) // 4
            out_t = len(answer) // 4
        cost_log.record(tab="assistant", stage="answer", route="local",
                        model=h.alias, device=h.device,
                        input_tokens=in_t, output_tokens=out_t,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({"answer": answer})
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


# ─────────────────────────────────────────────────────────────────────────────
# Tab 3: Pre-Qual Helper
# ─────────────────────────────────────────────────────────────────────────────
@app.post("/prequal/extract")
def prequal_extract():
    body = request.get_json(silent=True) or {}
    narrative = (body.get("narrative") or "").strip()
    if not narrative:
        return jsonify({"error": "narrative required"}), 400

    system = (
        "Extract loan pre-qualification fields from the user's narrative. "
        "Respond with JSON ONLY, no prose, no markdown fences. Fields:\n"
        '{ "annual_income_aud": number|null, "deposit_aud": number|null, '
        '"property_price_aud": number|null, "dependents": number|null, '
        '"employment": "full_time"|"part_time"|"self_employed"|"casual"|null, '
        '"existing_debt_aud": number|null, "notes": "one-sentence summary" }\n'
        "Use null for anything not stated. Don't invent numbers."
    )

    h = foundry_client.get("small")
    t0 = time.time()
    if not h.available:
        out = {"annual_income_aud": None, "deposit_aud": None,
               "property_price_aud": None, "dependents": None,
               "employment": None, "existing_debt_aud": None,
               "notes": "(local model unavailable — narrative not parsed)"}
        cost_log.record(tab="prequal", stage="extract", route="local",
                        model=f"{h.alias} (stub)", device="stub",
                        input_tokens=len(narrative) // 4, output_tokens=80,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({"fields": out, "stub": True})

    try:
        resp = foundry_client.chat(
            "small",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": narrative}],
            max_tokens=400, temperature=0.1,
        )
        text = resp.choices[0].message.content or ""
        fields = pipeline._safe_parse_json(text) or {}  # reuse robust parser
        try:
            in_t = resp.usage.prompt_tokens
            out_t = resp.usage.completion_tokens
        except Exception:
            in_t = len(system + narrative) // 4
            out_t = len(text) // 4
        cost_log.record(tab="prequal", stage="extract", route="local",
                        model=h.alias, device=h.device,
                        input_tokens=in_t, output_tokens=out_t,
                        duration_ms=int((time.time() - t0) * 1000))

        # Cheap derived signals
        decision = "indicative_eligible"
        reason = ""
        try:
            income = float(fields.get("annual_income_aud") or 0)
            price = float(fields.get("property_price_aud") or 0)
            deposit = float(fields.get("deposit_aud") or 0)
            debt = float(fields.get("existing_debt_aud") or 0)
            lvr = ((price - deposit) / price * 100.0) if price > 0 else None
            dti = ((price - deposit + debt) / income) if income > 0 else None
            if lvr is not None and lvr > 95:
                decision, reason = "needs_human", f"LVR ~{lvr:.0f}% above 95%"
            elif dti is not None and dti > 7:
                decision, reason = "needs_human", f"Debt-to-income ~{dti:.1f}× above 7×"
            fields["_derived"] = {
                "lvr_pct": round(lvr, 1) if lvr is not None else None,
                "debt_to_income": round(dti, 1) if dti is not None else None,
            }
        except Exception:
            pass

        return jsonify({"fields": fields, "decision": decision, "reason": reason})
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


# ─────────────────────────────────────────────────────────────────────────────
# Tab 4: Money Insights
# ─────────────────────────────────────────────────────────────────────────────
@app.get("/insights/demo_csv")
def insights_demo_csv():
    return send_from_directory(str(DEMO_DIR), "transactions_demo.csv")


def _parse_txn_csv(text: str) -> list[dict]:
    rows = []
    reader = csv.DictReader(io.StringIO(text))
    for r in reader:
        try:
            rows.append({
                "date": r.get("date", ""),
                "description": r.get("description", ""),
                "amount_aud": float(r.get("amount_aud", "0") or 0),
            })
        except Exception:
            continue
    return rows


@app.post("/insights/analyze")
def insights_analyze():
    body = request.get_json(silent=True) or {}
    csv_text = body.get("csv") or ""
    if not csv_text:
        # default to demo csv
        csv_text = (DEMO_DIR / "transactions_demo.csv").read_text(encoding="utf-8")
    rows = _parse_txn_csv(csv_text)
    if not rows:
        return jsonify({"error": "no rows parsed"}), 400

    # Trim payload to fit small-SLM context.
    sample = rows[-40:]
    sample_text = "\n".join(f"{r['date']} | {r['description']} | {r['amount_aud']:.2f}"
                            for r in sample)

    system = (
        "You are a friendly personal-finance coach for a Zava Bank customer. "
        "Look at the recent AUD transactions and produce JSON ONLY (no fences):\n"
        '{ "categories": [{"name": "string", "spend_aud": number}], '
        '"insights": ["bullet 1", "bullet 2", "bullet 3"] }\n'
        "Group spend into 4-6 sensible categories (groceries, dining, transport, "
        "utilities, housing, subscriptions, other). Insights should be specific "
        "and reference categories or merchants. No advice, just observations."
    )

    h = foundry_client.get("small")
    t0 = time.time()
    if not h.available:
        result = {
            "categories": [
                {"name": "Groceries", "spend_aud": 887.43},
                {"name": "Dining", "spend_aud": 862.45},
                {"name": "Housing", "spend_aud": 4300.00},
                {"name": "Utilities", "spend_aud": 660.60},
                {"name": "Subscriptions", "spend_aud": 92.94},
            ],
            "insights": [
                "Dining at Crown Perth was your top discretionary category this month.",
                "Two Zava Bank home loan repayments cleared on schedule.",
                "Subscriptions are stable at ~$23 / week.",
            ],
        }
        cost_log.record(tab="insights", stage="analyze", route="local",
                        model=f"{h.alias} (stub)", device="stub",
                        input_tokens=len(sample_text) // 4, output_tokens=180,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({**result, "stub": True})

    try:
        resp = foundry_client.chat(
            "small",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": sample_text}],
            max_tokens=600, temperature=0.2,
        )
        text = resp.choices[0].message.content or ""
        parsed = pipeline._safe_parse_json(text) or {}
        try:
            in_t = resp.usage.prompt_tokens
            out_t = resp.usage.completion_tokens
        except Exception:
            in_t = len(system + sample_text) // 4
            out_t = len(text) // 4
        cost_log.record(tab="insights", stage="analyze", route="local",
                        model=h.alias, device=h.device,
                        input_tokens=in_t, output_tokens=out_t,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify(parsed or {"categories": [], "insights": []})
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


# ─────────────────────────────────────────────────────────────────────────────
# Tab 5: Document Intelligence
# ─────────────────────────────────────────────────────────────────────────────
@app.post("/docintel/extract")
def docintel_extract():
    body = request.get_json(silent=True) or {}
    text = (body.get("ocr_text") or "").strip()
    if not text:
        return jsonify({"error": "ocr_text required"}), 400

    system = (
        "You are a KYC extractor. From the OCR text of a payslip or bank statement, "
        "extract JSON ONLY (no fences):\n"
        '{ "doc_type": "payslip"|"bank_statement"|"other", '
        '"full_name": string|null, "employer": string|null, '
        '"net_pay_aud": number|null, "pay_period": string|null, '
        '"bsb": string|null, "account_last4": string|null, '
        '"confidence": "high"|"medium"|"low" }\n'
        "Return null for any field not clearly present. Confidence is low if the OCR text is short or noisy."
    )

    h = foundry_client.get("small")
    t0 = time.time()
    if not h.available:
        out = {"doc_type": "other", "full_name": None, "employer": None,
               "net_pay_aud": None, "pay_period": None, "bsb": None,
               "account_last4": None, "confidence": "low"}
        cost_log.record(tab="docintel", stage="extract", route="local",
                        model=f"{h.alias} (stub)", device="stub",
                        input_tokens=len(text) // 4, output_tokens=60,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({"fields": out, "stub": True})

    try:
        resp = foundry_client.chat(
            "small",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": text[:4000]}],
            max_tokens=350, temperature=0.1,
        )
        out_text = resp.choices[0].message.content or ""
        fields = pipeline._safe_parse_json(out_text) or {}
        try:
            in_t = resp.usage.prompt_tokens
            out_t = resp.usage.completion_tokens
        except Exception:
            in_t = len(system + text) // 4
            out_t = len(out_text) // 4
        cost_log.record(tab="docintel", stage="extract", route="local",
                        model=h.alias, device=h.device,
                        input_tokens=in_t, output_tokens=out_t,
                        duration_ms=int((time.time() - t0) * 1000))
        return jsonify({"fields": fields})
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


# ─────────────────────────────────────────────────────────────────────────────
# UI
# ─────────────────────────────────────────────────────────────────────────────
INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>[DEMO] Zava Bank On-Device + Hybrid AI Showcase</title>
<link rel="icon" type="image/svg+xml" href="/static/zava-bank-logo.svg">
<style>
  :root {
    --zava-yellow: #FFCC00;
    --zava-black: #000000;
    --zava-red: #E60023;
    --ZB-yellow: #FFD200;
    --ZB-navy: #0A1F44;
    --bg: #0E1117;
    --panel: #161B22;
    --panel-2: #1F2630;
    --muted: #8B98A8;
    --text: #E6EDF3;
    --ok: #2EA043;
    --warn: #D29922;
    --cloud: #58A6FF;
    --local: #3FB950;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; height: 100%; background: var(--bg); color: var(--text);
    font-family: -apple-system, "Segoe UI", system-ui, sans-serif; font-size: 14px; }
  a { color: var(--cloud); text-decoration: none; }
  button { font-family: inherit; }

  /* Layout */
  .app { display: grid; grid-template-columns: 240px 1fr 340px; height: 100vh; }
  .sidebar { background: linear-gradient(180deg, #000 0%, #0A1F44 100%);
    border-right: 1px solid #222; padding: 16px 12px; display: flex; flex-direction: column; gap: 4px; }
  .brand { display: flex; flex-direction: column; gap: 10px; padding: 4px 6px 16px;
    border-bottom: 1px solid rgba(255,255,255,0.08); margin-bottom: 12px; }
  .brand img { width: 100%; height: auto; max-height: 38px; object-fit: contain; }
  .brand .tag { font-size: 10px; letter-spacing: 1.5px; color: var(--ZB-yellow);
    text-transform: uppercase; font-weight: 700; }

  .nav-item { display: flex; align-items: center; gap: 10px; padding: 9px 10px;
    border-radius: 8px; color: var(--text); cursor: pointer; user-select: none;
    border: 1px solid transparent; }
  .nav-item:hover { background: rgba(255,255,255,0.04); }
  .nav-item.active { background: rgba(255, 204, 0, 0.12); border-color: rgba(255, 204, 0, 0.3); }
  .nav-item .badge { margin-left: auto; font-size: 10px; color: var(--ZB-yellow); }
  .nav-item .ico { width: 18px; text-align: center; }

  .sidebar-foot { margin-top: auto; font-size: 11px; color: var(--muted); padding: 8px; line-height: 1.5; }
  .pill { display: inline-flex; align-items: center; gap: 6px; padding: 2px 8px; border-radius: 999px;
    font-size: 11px; font-weight: 600; background: #20262E; border: 1px solid #2A303A; }
  .pill .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); }
  .pill.ok .dot { background: var(--ok); } .pill.warn .dot { background: var(--warn); }

  /* Main */
  .main { overflow: auto; padding: 20px 28px; }
  .tab { display: none; }
  .tab.active { display: block; }
  .h1 { font-size: 22px; font-weight: 700; margin: 0 0 4px; }
  .sub { color: var(--muted); margin: 0 0 18px; }
  .card { background: var(--panel); border: 1px solid #222C38; border-radius: 12px;
    padding: 16px; margin-bottom: 16px; }
  .card h3 { margin: 0 0 10px; font-size: 14px; letter-spacing: 0.3px; text-transform: uppercase; color: var(--muted); }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }

  /* Buttons */
  .btn { background: var(--zava-yellow); color: #000; border: none; padding: 9px 14px;
    border-radius: 8px; font-weight: 700; cursor: pointer; }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn.secondary { background: var(--panel-2); color: var(--text); border: 1px solid #2A303A; }
  .btn.cloud { background: var(--cloud); color: #001022; }
  .btn-row { display: flex; gap: 10px; flex-wrap: wrap; }

  /* Pipeline stages */
  .pipeline { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-bottom: 14px; }
  .stage { background: var(--panel-2); border: 1px solid #2A303A; border-radius: 10px; padding: 12px; min-height: 96px;
    display: flex; flex-direction: column; gap: 6px; position: relative; transition: border-color 0.3s; }
  .stage.active { border-color: var(--ZB-yellow); box-shadow: 0 0 0 1px var(--ZB-yellow) inset; }
  .stage.done   { border-color: var(--ok); }
  .stage .route { font-size: 10px; letter-spacing: 1.5px; font-weight: 800; text-transform: uppercase; }
  .stage .route.cloud { color: var(--cloud); }
  .stage .route.local { color: var(--local); }
  .stage .name { font-size: 15px; font-weight: 700; }
  .stage .meta { font-size: 11px; color: var(--muted); margin-top: auto; }
  .stage .spinner { display: none; width: 12px; height: 12px; border: 2px solid #2A303A; border-top-color: var(--ZB-yellow);
    border-radius: 50%; animation: spin 0.9s linear infinite; }
  .stage.active .spinner { display: inline-block; }
  @keyframes spin { to { transform: rotate(360deg); } }

  /* Files panel */
  .files { display: grid; grid-template-columns: 220px 1fr; gap: 0; border: 1px solid #2A303A; border-radius: 10px;
    overflow: hidden; min-height: 360px; }
  .files .list { background: #0B0F14; border-right: 1px solid #2A303A; overflow: auto; }
  .files .list .f { padding: 8px 12px; cursor: pointer; font-size: 12px; border-bottom: 1px solid #161B22; }
  .files .list .f:hover { background: rgba(255,255,255,0.04); }
  .files .list .f.sel { background: rgba(255, 204, 0, 0.10); color: var(--ZB-yellow); }
  .files pre { margin: 0; padding: 14px; overflow: auto; font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px; line-height: 1.5; max-height: 520px; }

  /* Cost ticker (right rail) */
  .rail { background: #0B0F14; border-left: 1px solid #222; padding: 18px 16px; overflow: auto; }
  .rail h2 { font-size: 12px; letter-spacing: 1.5px; color: var(--muted); text-transform: uppercase; margin: 0 0 10px; }
  .rail .big { font-size: 30px; font-weight: 800; }
  .rail .big.local { color: var(--local); }
  .rail .big.cloud { color: var(--cloud); }
  .rail .savings { background: linear-gradient(135deg, #0E2B14 0%, #122E1A 100%);
    border: 1px solid #1E5A2B; border-radius: 10px; padding: 14px; margin-bottom: 14px; }
  .rail .savings .label { font-size: 11px; color: #7AD491; letter-spacing: 1px; text-transform: uppercase; }
  .rail .savings .amt { font-size: 32px; font-weight: 800; color: var(--ok); }
  .rail .row { display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px dashed #1F2630; font-size: 12px; }
  .rail .row .k { color: var(--muted); }
  .rail .feed { max-height: 280px; overflow: auto; font-size: 11px; }
  .rail .feed .ev { padding: 6px 0; border-bottom: 1px dashed #1F2630; display: grid; grid-template-columns: 56px 1fr auto; gap: 8px; }
  .rail .feed .ev .r { font-weight: 700; font-size: 10px; }
  .rail .feed .ev .r.cloud { color: var(--cloud); }
  .rail .feed .ev .r.local { color: var(--local); }

  /* Forms */
  textarea, input[type=text], input[type=number], select {
    width: 100%; background: #0B0F14; border: 1px solid #2A303A; color: var(--text);
    padding: 10px 12px; border-radius: 8px; font-family: inherit; font-size: 13px; resize: vertical; }
  label { display: block; font-size: 11px; color: var(--muted); letter-spacing: 1px; text-transform: uppercase; margin: 8px 0 4px; }

  /* Assistant chat */
  .chat { display: flex; flex-direction: column; gap: 10px; max-height: 380px; overflow: auto; padding: 8px; }
  .msg { padding: 10px 12px; border-radius: 10px; max-width: 80%; }
  .msg.user { align-self: flex-end; background: rgba(255, 204, 0, 0.12); }
  .msg.bot { align-self: flex-start; background: var(--panel-2); }

  /* Insights */
  .cat-bar { display: grid; grid-template-columns: 140px 1fr 80px; align-items: center; gap: 10px; padding: 6px 0; }
  .cat-bar .bar { background: #161B22; border-radius: 6px; height: 10px; overflow: hidden; }
  .cat-bar .bar .fill { background: var(--ZB-yellow); height: 100%; }
  .cat-bar .amt { text-align: right; font-variant-numeric: tabular-nums; }

  /* Dashboard */
  .kpi { background: var(--panel); border: 1px solid #222C38; border-radius: 12px; padding: 18px; text-align: center; }
  .kpi .label { color: var(--muted); font-size: 11px; letter-spacing: 1.5px; text-transform: uppercase; }
  .kpi .val { font-size: 32px; font-weight: 800; margin-top: 6px; }
  .kpi.cloud .val { color: var(--cloud); }
  .kpi.local .val { color: var(--local); }
  .kpi.save .val { color: var(--ok); }

  .privacy-pill { display: inline-flex; align-items: center; gap: 6px;
    background: rgba(63, 185, 80, 0.1); color: var(--ok);
    border: 1px solid rgba(63, 185, 80, 0.3); border-radius: 999px;
    padding: 3px 10px; font-size: 11px; font-weight: 700; letter-spacing: 0.5px; }

  /* DEMO badge — shown next to every screen's h1 to make it obvious this is
     illustrative reference code, not a production banking surface. */
  .demo-badge { display: inline-block; vertical-align: middle; margin-left: 10px;
    background: var(--zava-red); color: #fff; font-size: 11px; font-weight: 800;
    letter-spacing: 2px; padding: 3px 9px; border-radius: 4px;
    text-transform: uppercase; box-shadow: 0 0 0 1px rgba(255,255,255,0.08) inset;
    transform: translateY(-3px); }
  /* Sidebar DEMO ribbon — also visible from every screen via the sticky nav. */
  .demo-ribbon { background: var(--zava-red); color: #fff; text-align: center;
    font-weight: 800; letter-spacing: 4px; font-size: 11px; padding: 4px 0;
    margin: -16px -12px 12px; }
</style>
</head>
<body>
<div class="app">

  <!-- ── Sidebar ─────────────────────────────────────────────────────── -->
  <aside class="sidebar">
    <div class="demo-ribbon">DEMO · ILLUSTRATIVE ONLY</div>
    <div class="brand">
      <img src="/static/zava-bank-logo.svg" alt="Zava Bank (placeholder)">
      <span class="tag">On-Device + Hybrid AI Showcase</span>
    </div>

    <div class="nav-item active" data-tab="codegen">
      <span class="ico">⚙️</span> Hybrid Code-Gen <span class="badge">HERO</span>
    </div>
    <div class="nav-item" data-tab="assistant">
      <span class="ico">💬</span> Customer Assistant
    </div>
    <div class="nav-item" data-tab="prequal">
      <span class="ico">🏠</span> Pre-Qual Helper
    </div>
    <div class="nav-item" data-tab="insights">
      <span class="ico">📊</span> Money Insights
    </div>
    <div class="nav-item" data-tab="docintel">
      <span class="ico">🪪</span> Document Intelligence
    </div>
    <div class="nav-item" data-tab="dashboard">
      <span class="ico">📈</span> Cost Dashboard
    </div>

    <div class="sidebar-foot">
      <div id="silicon-pill" class="pill"><span class="dot"></span><span>detecting silicon…</span></div>
      <div style="margin-top: 6px;">Placeholder branding — not an official Zava Bank trademarked mark.</div>
    </div>
  </aside>

  <!-- ── Main ────────────────────────────────────────────────────────── -->
  <main class="main">

    <!-- TAB 1: HYBRID CODE-GEN STUDIO -->
    <section class="tab active" data-tab="codegen">
      <h1 class="h1">Hybrid Code-Gen Studio <span class="demo-badge">Demo</span></h1>
      <p class="sub">
        Azure frontier as the <strong>control plane</strong>; local SLMs on the
        <strong>GPU and NPU</strong> do the heavy lifting — GPU runs the bigger code model
        (scaffold + code), NPU runs the smaller model (tests + docs) in parallel.
        Hypothesis: ~$1 / project cloud-only vs ~$0.20 / project hybrid.
      </p>

      <div class="card">
        <h3>Spec</h3>
        <div id="spec-summary" style="padding: 4px 0 10px;">Loading…</div>
        <div class="btn-row">
          <button id="btn-run-hybrid" class="btn">▶ Run hybrid pipeline</button>
          <button id="btn-run-cloud" class="btn cloud">☁ Replay as cloud-only</button>
          <button id="btn-reset" class="btn secondary">Reset cost ticker</button>
          <a id="dl-link" class="btn secondary" href="#" style="display:none;">⬇ Download project zip</a>
        </div>
      </div>

      <div class="card">
        <h3>Pipeline</h3>
        <div class="pipeline" id="pipeline">
          <div class="stage" data-stage="plan">
            <span class="route cloud">☁ Azure (mocked)</span>
            <span class="name">Spec → Plan</span>
            <span class="meta"><span class="spinner"></span> <span class="status">idle</span></span>
          </div>
          <div class="stage" data-stage="scaffold">
            <span class="route local">🖥 Local GPU</span>
            <span class="name">Plan → Scaffold</span>
            <span class="meta"><span class="spinner"></span> <span class="status">idle</span></span>
          </div>
          <div class="stage" data-stage="code">
            <span class="route local">🖥 Local GPU</span>
            <span class="name">Scaffold → Code</span>
            <span class="meta"><span class="spinner"></span> <span class="status">idle</span></span>
          </div>
          <div class="stage" data-stage="tests">
            <span class="route local">🖥 Local NPU</span>
            <span class="name">Code → Tests</span>
            <span class="meta"><span class="spinner"></span> <span class="status">idle</span></span>
          </div>
          <div class="stage" data-stage="docs">
            <span class="route local">🖥 Local NPU</span>
            <span class="name">Tests → Docs</span>
            <span class="meta"><span class="spinner"></span> <span class="status">idle</span></span>
          </div>
        </div>
      </div>

      <div class="card">
        <h3>Generated Project</h3>
        <div class="files">
          <div class="list" id="file-list"><div class="f" style="color:var(--muted)">Run the pipeline to see files…</div></div>
          <pre id="file-view">// select a file</pre>
        </div>
      </div>
    </section>

    <!-- TAB 2: CUSTOMER ASSISTANT -->
    <section class="tab" data-tab="assistant">
      <h1 class="h1">Customer Assistant <span class="demo-badge">Demo</span> <span class="privacy-pill">● 0 tokens to cloud</span></h1>
      <p class="sub">Plain-English answers about Zava Bank products. Runs entirely on the device.</p>
      <div class="card">
        <div class="chat" id="chat"></div>
        <div style="display:flex; gap:10px; margin-top:10px;">
          <input id="chat-input" type="text" placeholder="Ask about offset accounts, term deposits, fees…">
          <button id="chat-send" class="btn">Ask</button>
        </div>
        <div style="margin-top:10px; font-size:11px; color:var(--muted);">
          Examples:
          <a href="#" class="ex">What's an offset account?</a> ·
          <a href="#" class="ex">How do I get the Hero Savings bonus rate?</a> ·
          <a href="#" class="ex">What's the rate on a 12-month term deposit?</a>
        </div>
      </div>
    </section>

    <!-- TAB 3: PRE-QUAL HELPER -->
    <section class="tab" data-tab="prequal">
      <h1 class="h1">Pre-Qualification Helper <span class="demo-badge">Demo</span></h1>
      <p class="sub">Tell us about your situation. The on-device SLM fills the form; complex cases route to a human banker.</p>
      <div class="grid-2">
        <div class="card">
          <h3>Your situation</h3>
          <textarea id="pq-narrative" rows="8" placeholder="Example: I earn about $135k a year, my partner earns $90k, we've saved $130k deposit and we're looking at a $920k house in Subiaco. We have one car loan with about $18k left."></textarea>
          <div class="btn-row" style="margin-top:10px;">
            <button id="pq-extract" class="btn">Extract fields</button>
            <button id="pq-sample" class="btn secondary">Use sample</button>
          </div>
        </div>
        <div class="card">
          <h3>Extracted</h3>
          <div id="pq-fields" style="font-size:13px; color:var(--muted)">Run extract to populate.</div>
          <div id="pq-decision" style="margin-top:14px;"></div>
        </div>
      </div>
    </section>

    <!-- TAB 4: MONEY INSIGHTS -->
    <section class="tab" data-tab="insights">
      <h1 class="h1">Money Insights <span class="demo-badge">Demo</span></h1>
      <p class="sub">Drop a CSV of transactions (or use the Zava Bank-style demo file). Categorisation runs on the device.</p>
      <div class="card">
        <div class="btn-row">
          <button id="in-demo" class="btn">Analyze demo transactions</button>
          <label class="btn secondary" style="cursor:pointer; padding: 9px 14px;">
            Upload CSV<input id="in-file" type="file" accept=".csv" style="display:none;">
          </label>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <h3>Categories</h3>
          <div id="in-cats">Run an analysis to see categories.</div>
        </div>
        <div class="card">
          <h3>Insights</h3>
          <ul id="in-bullets" style="padding-left:18px; line-height:1.6;"><li style="color:var(--muted)">No analysis yet.</li></ul>
        </div>
      </div>
    </section>

    <!-- TAB 5: DOCUMENT INTELLIGENCE -->
    <section class="tab" data-tab="docintel">
      <h1 class="h1">Document Intelligence <span class="demo-badge">Demo</span> <span class="privacy-pill">● OCR on device</span></h1>
      <p class="sub">Paste OCR text from a payslip or bank statement (real OCR pipeline ports in from the existing demo).</p>
      <div class="grid-2">
        <div class="card">
          <h3>OCR Text</h3>
          <textarea id="di-text" rows="14" placeholder="Paste OCR output from a payslip or bank statement…"></textarea>
          <div class="btn-row" style="margin-top:10px;">
            <button id="di-extract" class="btn">Extract KYC fields</button>
            <button id="di-sample" class="btn secondary">Use sample payslip</button>
          </div>
        </div>
        <div class="card">
          <h3>Structured fields</h3>
          <pre id="di-fields" style="background:#0B0F14; padding:12px; border-radius:8px; font-size:12px; min-height:200px;">{}</pre>
        </div>
      </div>
    </section>

    <!-- TAB 6: COST DASHBOARD -->
    <section class="tab" data-tab="dashboard">
      <h1 class="h1">Cost Dashboard <span class="demo-badge">Demo</span></h1>
      <p class="sub">Cumulative across this session. Compares actual hybrid spend vs the projected cloud-only equivalent.</p>
      <div class="grid-3">
        <div class="kpi cloud"><div class="label">Cloud-only projection</div><div class="val" id="kpi-cloud">$0.00</div></div>
        <div class="kpi local"><div class="label">Hybrid actual</div><div class="val" id="kpi-local">$0.00</div></div>
        <div class="kpi save"><div class="label">Savings</div><div class="val" id="kpi-save">0%</div></div>
      </div>
      <div class="card" style="margin-top:16px;">
        <h3>🌱 Sustainability</h3>
        <div class="grid-3">
          <div class="kpi cloud"><div class="label">Cloud-only energy</div><div class="val" id="sus-cloud-wh">0 Wh</div></div>
          <div class="kpi local"><div class="label">Hybrid actual energy</div><div class="val" id="sus-local-wh">0 Wh</div></div>
          <div class="kpi save"><div class="label">CO₂e avoided</div><div class="val" id="sus-co2">0 g</div></div>
        </div>
        <div style="margin-top:14px;">
          <div class="row"><span class="k">Cooling water avoided</span><span><span id="sus-water">0</span> mL</span></div>
          <div class="row"><span class="k">≈ km not driven (avg ICE car)</span><span id="sus-km">0.0</span></div>
          <div class="row"><span class="k">≈ phone charges saved</span><span id="sus-phones">0</span></div>
          <div class="row"><span class="k">≈ tree-years of absorption</span><span id="sus-trees">0</span></div>
        </div>
        <div style="margin-top:14px; padding:10px; background:rgba(63,185,80,0.06); border:1px solid rgba(63,185,80,0.2); border-radius:8px;">
          <div style="font-size:11px; letter-spacing:1.5px; color:var(--ok); text-transform:uppercase; font-weight:700;">Fleet projection</div>
          <div style="margin-top:8px; display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
            <label style="margin:0; color:var(--muted);">Developers in scope</label>
            <input id="sus-fleet" type="number" min="1" value="5000" style="width:120px;">
            <label style="margin:0; color:var(--muted);">Projects / dev / year</label>
            <input id="sus-projects" type="number" min="1" value="50" style="width:80px;">
          </div>
          <div id="sus-fleet-out" style="margin-top:10px; font-size:13px;">Run a pipeline to see the fleet-scale projection.</div>
        </div>
        <div style="margin-top:10px; font-size:10px; color:var(--muted); line-height:1.5;">
          Methodology: cloud frontier ~3 Wh / 1k tokens; on-device SLM ~0.1 Wh / 1k tokens; grid
          intensity 520 gCO₂e / kWh (Australia NEM 2025); cooling water 1.8 L / kWh (Microsoft
          2024 disclosure). Illustrative — tunable in <code>pricing.py</code>.
        </div>
      </div>
      <div class="card">
        <h3>By tab</h3>
        <div id="kpi-by-tab">No activity yet.</div>
      </div>
      <div class="card">
        <h3>Recent events</h3>
        <div id="kpi-events" class="feed" style="max-height:none;">No events yet.</div>
      </div>
    </section>

  </main>

  <!-- ── Right rail: cost ticker ─────────────────────────────────────── -->
  <aside class="rail">
    <div class="savings">
      <div class="label">Session savings</div>
      <div class="amt" id="rail-save">$0.00</div>
      <div style="font-size:11px; color:var(--muted); margin-top:4px;" id="rail-save-pct">0% vs cloud-only</div>
    </div>

    <h2>Live cost</h2>
    <div class="row"><span class="k">Hybrid actual</span><span class="big local" id="rail-actual" style="font-size:18px;">$0.00</span></div>
    <div class="row"><span class="k">Cloud-only equiv.</span><span class="big cloud" id="rail-cloud" style="font-size:18px;">$0.00</span></div>
    <div class="row"><span class="k">Events</span><span id="rail-events">0</span></div>

    <h2 style="margin-top:18px;">Hypothesis</h2>
    <div class="row"><span class="k">Cloud-only / project</span><span>$<span id="hyp-cloud">1.00</span></span></div>
    <div class="row"><span class="k">Hybrid / project</span><span>$<span id="hyp-hybrid">0.20</span></span></div>

    <h2 style="margin-top:18px;">Sustainability</h2>
    <div class="row"><span class="k">Energy actual</span><span><span id="rail-wh">0</span> Wh</span></div>
    <div class="row"><span class="k">CO₂e avoided</span><span class="local" id="rail-co2">0 g</span></div>
    <div class="row"><span class="k">≈ car km not driven</span><span id="rail-km">0.00</span></div>
    <div class="row"><span class="k">≈ phone charges saved</span><span id="rail-phones">0.0</span></div>

    <h2 style="margin-top:18px;">Event feed</h2>
    <div class="feed" id="rail-feed"><div style="color:var(--muted)">Waiting for activity…</div></div>
  </aside>

</div>

<script>
// ─────────────────────────────────────────────────────────────────────
// Tab routing
// ─────────────────────────────────────────────────────────────────────
document.querySelectorAll('.nav-item').forEach(el => {
  el.addEventListener('click', () => {
    const t = el.dataset.tab;
    document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n === el));
    document.querySelectorAll('.tab').forEach(s => s.classList.toggle('active', s.dataset.tab === t));
  });
});

// ─────────────────────────────────────────────────────────────────────
// Silicon pill
// ─────────────────────────────────────────────────────────────────────
async function refreshStatus() {
  try {
    const r = await fetch('/status'); const j = await r.json();
    const f = j.foundry;
    const pill = document.getElementById('silicon-pill');
    pill.className = 'pill ok';
    pill.innerHTML = `<span class="dot"></span><span>${f.chip_label}</span>`;
    document.getElementById('hyp-cloud').textContent = j.pricing.hypothesis_cloud_only_usd.toFixed(2);
    document.getElementById('hyp-hybrid').textContent = j.pricing.hypothesis_hybrid_usd.toFixed(2);
  } catch (e) {}
}
refreshStatus();

// ─────────────────────────────────────────────────────────────────────
// Cost ticker (SSE)
// ─────────────────────────────────────────────────────────────────────
function fmtUsd(n) { return '$' + (n || 0).toFixed(n < 1 ? 4 : 2); }
function applySummary(s) {
  document.getElementById('rail-actual').textContent = fmtUsd(s.actual_usd);
  document.getElementById('rail-cloud').textContent  = fmtUsd(s.cloud_only_usd);
  document.getElementById('rail-save').textContent   = fmtUsd(s.savings_usd);
  document.getElementById('rail-save-pct').textContent = (s.savings_pct || 0).toFixed(1) + '% vs cloud-only';
  document.getElementById('rail-events').textContent = s.events || 0;
  document.getElementById('kpi-cloud').textContent = fmtUsd(s.cloud_only_usd);
  document.getElementById('kpi-local').textContent = fmtUsd(s.actual_usd);
  document.getElementById('kpi-save').textContent  = (s.savings_pct || 0).toFixed(0) + '%';

  // Sustainability — right rail + dashboard
  var sus = s.sustainability || {};
  function fmtWh(wh) { wh = wh || 0; return wh < 1 ? (wh*1000).toFixed(0) + ' mWh' : wh.toFixed(2) + ' Wh'; }
  function fmtCo2(g) { g = g || 0; return g < 1 ? (g*1000).toFixed(0) + ' mg' : g < 1000 ? g.toFixed(1) + ' g' : (g/1000).toFixed(2) + ' kg'; }
  document.getElementById('rail-wh').textContent     = (sus.actual_wh || 0).toFixed(2);
  document.getElementById('rail-co2').textContent    = fmtCo2(sus.co2_g_saved);
  document.getElementById('rail-km').textContent     = (sus.car_km_saved || 0).toFixed(3);
  document.getElementById('rail-phones').textContent = (sus.phone_charges_saved || 0).toFixed(2);
  if (document.getElementById('sus-cloud-wh')) {
    document.getElementById('sus-cloud-wh').textContent = fmtWh(sus.cloud_only_wh);
    document.getElementById('sus-local-wh').textContent = fmtWh(sus.actual_wh);
    document.getElementById('sus-co2').textContent      = fmtCo2(sus.co2_g_saved);
    document.getElementById('sus-water').textContent    = ((sus.water_l_saved || 0) * 1000).toFixed(2);
    document.getElementById('sus-km').textContent       = (sus.car_km_saved || 0).toFixed(3);
    document.getElementById('sus-phones').textContent   = (sus.phone_charges_saved || 0).toFixed(2);
    document.getElementById('sus-trees').textContent    = (sus.tree_years_saved || 0).toExponential ? (sus.tree_years_saved || 0).toFixed(5) : '0';
    // Fleet projection
    var devs = parseFloat(document.getElementById('sus-fleet').value) || 0;
    var proj = parseFloat(document.getElementById('sus-projects').value) || 0;
    if (devs > 0 && proj > 0 && (sus.co2_g_saved || 0) > 0) {
      var mult = devs * proj;
      var fleetCo2_g = sus.co2_g_saved * mult;
      var fleetUsd = (s.savings_usd || 0) * mult;
      var fleetKm  = (sus.car_km_saved || 0) * mult;
      var fleetTrees = (sus.tree_years_saved || 0) * mult;
      document.getElementById('sus-fleet-out').innerHTML =
        '<b>' + devs.toLocaleString() + ' devs × ' + proj + ' projects/yr</b> = ' +
        '<span style="color:var(--ok)">' + fmtUsd(fleetUsd) + '</span> saved · ' +
        '<span style="color:var(--ok)">' + fmtCo2(fleetCo2_g) + '</span> CO₂e · ' +
        '≈ ' + fleetKm.toFixed(0) + ' car km · ' +
        '≈ ' + fleetTrees.toFixed(1) + ' tree-years';
    } else {
      document.getElementById('sus-fleet-out').textContent = 'Run a pipeline to see the fleet-scale projection.';
    }
  }

  // by tab
  const byTab = s.by_tab || {};
  const keys = Object.keys(byTab);
  if (!keys.length) {
    document.getElementById('kpi-by-tab').textContent = 'No activity yet.';
  } else {
    document.getElementById('kpi-by-tab').innerHTML = keys.map(k =>
      `<div class="row"><span class="k">${k}</span>
        <span>${byTab[k].count} calls · ${fmtUsd(byTab[k].usd)} actual · ${fmtUsd(byTab[k].cloud_equiv_usd)} cloud-equiv</span></div>`
    ).join('');
  }
}
function appendEvent(ev) {
  const feed = document.getElementById('rail-feed');
  if (feed.firstChild && feed.firstChild.style && feed.firstChild.style.color === 'var(--muted)') feed.innerHTML = '';
  const row = document.createElement('div'); row.className = 'ev';
  row.innerHTML = `<span class="r ${ev.route}">${ev.route === 'cloud' ? '☁' : '🖥'} ${ev.route.toUpperCase()}</span>
    <span><b>${ev.tab}</b> · ${ev.stage}<br><span style="color:var(--muted)">${ev.model} · ${ev.device}</span></span>
    <span style="text-align:right">${fmtUsd(ev.usd)}<br><span style="color:var(--muted)">${ev.input_tokens + ev.output_tokens} tok</span></span>`;
  feed.insertBefore(row, feed.firstChild);
  // Dashboard recent feed
  const dash = document.getElementById('kpi-events');
  if (dash.textContent === 'No events yet.') dash.innerHTML = '';
  const drow = row.cloneNode(true); dash.insertBefore(drow, dash.firstChild);
}
async function loadCostSnapshot() {
  try {
    const r = await fetch('/cost/snapshot'); const j = await r.json();
    applySummary(j.summary || {});
  } catch (e) {}
}
loadCostSnapshot();
// Re-render when fleet sliders change
['sus-fleet','sus-projects'].forEach(id => {
  var el = document.getElementById(id);
  if (el) el.addEventListener('input', loadCostSnapshot);
});
const sse = new EventSource('/cost/stream');
sse.addEventListener('hello', e => { try { applySummary(JSON.parse(e.data)); } catch(_){} });
sse.onmessage = e => {
  try {
    const ev = JSON.parse(e.data);
    appendEvent(ev);
    loadCostSnapshot();
  } catch(_){}
};

// ─────────────────────────────────────────────────────────────────────
// Tab 1: Code-Gen
// ─────────────────────────────────────────────────────────────────────
let currentSpecId = 'term_deposit_api';
let generatedFiles = {};

async function loadSpecs() {
  const r = await fetch('/codegen/specs'); const j = await r.json();
  const s = (j.specs || [])[0];
  if (!s) return;
  currentSpecId = s.id;
  document.getElementById('spec-summary').innerHTML =
    `<b>${s.name}</b> — <span style="color:var(--muted)">${s.summary}</span>`;
}
loadSpecs();

function setStage(name, status, costText='') {
  document.querySelectorAll('.stage').forEach(s => {
    if (s.dataset.stage !== name) return;
    s.classList.remove('active', 'done');
    if (status === 'active') s.classList.add('active');
    if (status === 'done') s.classList.add('done');
    s.querySelector('.status').textContent = status + (costText ? ' · ' + costText : '');
  });
}
function resetStages() {
  document.querySelectorAll('.stage').forEach(s => {
    s.classList.remove('active','done');
    s.querySelector('.status').textContent = 'idle';
  });
  document.getElementById('file-list').innerHTML = '<div class="f" style="color:var(--muted)">Generating…</div>';
  document.getElementById('file-view').textContent = '// running…';
  document.getElementById('dl-link').style.display = 'none';
}

function renderFiles(files) {
  generatedFiles = files;
  const names = Object.keys(files);
  const list = document.getElementById('file-list');
  list.innerHTML = '';
  names.forEach((n, i) => {
    const d = document.createElement('div'); d.className = 'f' + (i === 0 ? ' sel' : ''); d.textContent = n;
    d.onclick = () => {
      document.querySelectorAll('#file-list .f').forEach(x => x.classList.remove('sel'));
      d.classList.add('sel');
      document.getElementById('file-view').textContent = files[n];
    };
    list.appendChild(d);
  });
  if (names.length) document.getElementById('file-view').textContent = files[names[0]];
}

async function runPipeline(mode) {
  resetStages();
  ['btn-run-hybrid','btn-run-cloud'].forEach(id => document.getElementById(id).disabled = true);
  try {
    const r = await fetch('/codegen/run', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({spec_id: currentSpecId, mode})});
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
    while (true) {
      const {value, done} = await reader.read(); if (done) break;
      buf += dec.decode(value, {stream:true});
      let idx;
      while ((idx = buf.indexOf('\n\n')) !== -1) {
        const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
        const m = chunk.match(/^data: (.+)$/m); if (!m) continue;
        let upd; try { upd = JSON.parse(m[1]); } catch(_){ continue; }
        if (upd.event === 'started') {
          // mark next stage
        } else if (upd.event === 'stage') {
          // mark previous stages done, current done (we receive on completion)
          setStage(upd.stage, 'done', upd.cost ? '$'+(upd.cost.usd).toFixed(4) : '');
        } else if (upd.event === 'complete') {
          if (upd.files) renderFiles(upd.files);
          const dl = document.getElementById('dl-link');
          dl.style.display = 'inline-block';
          dl.href = '/codegen/download/' + currentSpecId;
        }
      }
    }
  } finally {
    ['btn-run-hybrid','btn-run-cloud'].forEach(id => document.getElementById(id).disabled = false);
  }
}

document.getElementById('btn-run-hybrid').onclick = () => runPipeline('hybrid');
document.getElementById('btn-run-cloud').onclick  = () => runPipeline('cloud_only');
document.getElementById('btn-reset').onclick = async () => {
  await fetch('/cost/reset', {method:'POST'});
  document.getElementById('rail-feed').innerHTML = '<div style="color:var(--muted)">Waiting for activity…</div>';
  document.getElementById('kpi-events').textContent = 'No events yet.';
  loadCostSnapshot();
  resetStages();
  document.getElementById('file-list').innerHTML = '<div class="f" style="color:var(--muted)">Run the pipeline to see files…</div>';
  document.getElementById('file-view').textContent = '// select a file';
};

// ─────────────────────────────────────────────────────────────────────
// Tab 2: Assistant
// ─────────────────────────────────────────────────────────────────────
function addMsg(text, who) {
  const c = document.getElementById('chat');
  const d = document.createElement('div'); d.className = 'msg ' + who; d.textContent = text;
  c.appendChild(d); c.scrollTop = c.scrollHeight;
  return d;
}
async function chatSend() {
  const inp = document.getElementById('chat-input');
  const q = inp.value.trim(); if (!q) return;
  addMsg(q, 'user'); inp.value = '';
  const thinking = addMsg('…', 'bot');
  try {
    const r = await fetch('/assistant/ask', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({question: q})});
    const j = await r.json();
    thinking.textContent = j.answer || j.error || '(no response)';
  } catch (e) { thinking.textContent = 'Error: ' + e; }
}
document.getElementById('chat-send').onclick = chatSend;
document.getElementById('chat-input').addEventListener('keydown', e => { if (e.key === 'Enter') chatSend(); });
document.querySelectorAll('a.ex').forEach(a => a.onclick = e => {
  e.preventDefault();
  document.getElementById('chat-input').value = a.textContent;
  chatSend();
});

// ─────────────────────────────────────────────────────────────────────
// Tab 3: Pre-Qual
// ─────────────────────────────────────────────────────────────────────
const PQ_SAMPLE = "I earn about $135k a year, my partner earns $90k. We've saved $130k deposit and we're looking at a $920k house in Subiaco. We have one car loan with about $18k left and one child.";
document.getElementById('pq-sample').onclick = () => { document.getElementById('pq-narrative').value = PQ_SAMPLE; };
document.getElementById('pq-extract').onclick = async () => {
  const narr = document.getElementById('pq-narrative').value.trim();
  if (!narr) return;
  document.getElementById('pq-fields').textContent = 'Extracting…';
  document.getElementById('pq-decision').innerHTML = '';
  try {
    const r = await fetch('/prequal/extract', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({narrative: narr})});
    const j = await r.json();
    const f = j.fields || {};
    const rows = Object.entries(f).filter(([k]) => !k.startsWith('_'))
      .map(([k,v]) => `<div class="row"><span class="k">${k}</span><span>${v === null ? '—' : v}</span></div>`).join('');
    const d = (f._derived || {});
    const derived = (d.lvr_pct !== undefined)
      ? `<div class="row"><span class="k">LVR (derived)</span><span>${d.lvr_pct ?? '—'}%</span></div>
         <div class="row"><span class="k">Debt-to-income</span><span>${d.debt_to_income ?? '—'}×</span></div>` : '';
    document.getElementById('pq-fields').innerHTML = rows + derived;
    if (j.decision === 'needs_human') {
      document.getElementById('pq-decision').innerHTML =
        `<div style="padding:12px; background:rgba(230,0,35,0.08); border:1px solid rgba(230,0,35,0.3); border-radius:8px;">
          <b style="color:var(--zava-red);">↗ Escalate to Zava Bank banker</b><br>
          <span style="color:var(--muted); font-size:12px;">${j.reason}. Hybrid pattern from the consumer side: device handled the easy part, the complex case goes to a person.</span>
         </div>`;
    } else {
      document.getElementById('pq-decision').innerHTML =
        `<div style="padding:12px; background:rgba(46,160,67,0.08); border:1px solid rgba(46,160,67,0.3); border-radius:8px;">
          <b style="color:var(--ok);">✓ Indicative eligible</b><br>
          <span style="color:var(--muted); font-size:12px;">Pre-qual signals look healthy. Final assessment still requires verified documents.</span>
         </div>`;
    }
  } catch (e) { document.getElementById('pq-fields').textContent = 'Error: ' + e; }
};

// ─────────────────────────────────────────────────────────────────────
// Tab 4: Insights
// ─────────────────────────────────────────────────────────────────────
async function runInsights(csvText) {
  document.getElementById('in-cats').textContent = 'Analyzing…';
  document.getElementById('in-bullets').innerHTML = '<li style="color:var(--muted)">…</li>';
  try {
    const r = await fetch('/insights/analyze', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({csv: csvText})});
    const j = await r.json();
    const cats = j.categories || []; const total = cats.reduce((s,c) => s + Math.abs(c.spend_aud||0), 0) || 1;
    document.getElementById('in-cats').innerHTML = cats.map(c => {
      const pct = (Math.abs(c.spend_aud||0)/total*100).toFixed(1);
      return `<div class="cat-bar"><div>${c.name}</div>
        <div class="bar"><div class="fill" style="width:${pct}%"></div></div>
        <div class="amt">$${Math.abs(c.spend_aud||0).toFixed(0)}</div></div>`;
    }).join('') || '(no categories)';
    document.getElementById('in-bullets').innerHTML =
      (j.insights || []).map(b => `<li>${b}</li>`).join('') || '<li style="color:var(--muted)">No insights.</li>';
  } catch (e) { document.getElementById('in-cats').textContent = 'Error: ' + e; }
}
document.getElementById('in-demo').onclick = async () => {
  const r = await fetch('/insights/demo_csv'); const t = await r.text(); runInsights(t);
};
document.getElementById('in-file').onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  const t = await f.text(); runInsights(t);
};

// ─────────────────────────────────────────────────────────────────────
// Tab 5: Doc Intel
// ─────────────────────────────────────────────────────────────────────
const DI_SAMPLE = `ZAVA BANK PAYSLIP
Employee: Sarah Mitchell
Employer: Acme Pty Ltd ABN 12 345 678 901
Pay period: 15 Apr 2026 - 28 Apr 2026
Gross pay:      $5,615.38
Tax withheld:   -$1,348.20
Super (11.5%):  $645.77
Net pay:        $4,267.18
Paid to: BSB 306-007  Acct ****4421`;
document.getElementById('di-sample').onclick = () => { document.getElementById('di-text').value = DI_SAMPLE; };
document.getElementById('di-extract').onclick = async () => {
  const t = document.getElementById('di-text').value.trim(); if (!t) return;
  document.getElementById('di-fields').textContent = 'Extracting…';
  try {
    const r = await fetch('/docintel/extract', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({ocr_text: t})});
    const j = await r.json();
    document.getElementById('di-fields').textContent = JSON.stringify(j.fields || j, null, 2);
  } catch (e) { document.getElementById('di-fields').textContent = 'Error: ' + e; }
};

// Presenter hotkey: Shift+R resets ticker
document.addEventListener('keydown', e => {
  if (e.shiftKey && e.key === 'R') document.getElementById('btn-reset').click();
});
</script>
</body>
</html>
"""


@app.get("/")
def index():
    return Response(INDEX_HTML, mimetype="text/html")


if __name__ == "__main__":
    print("Zava Bank On-Device + Hybrid AI Showcase", flush=True)
    print(f"  silicon: {foundry_client.SILICON}  ({foundry_client.CHIP_LABEL})", flush=True)
    print(f"  coder role: {foundry_client.CODER_ALIAS}", flush=True)
    print(f"  small role: {foundry_client.SMALL_ALIAS}", flush=True)
    print("  → http://127.0.0.1:5000", flush=True)
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
