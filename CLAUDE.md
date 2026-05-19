# CLAUDE.md — Project Guidelines

## Overview

Zava Bank On-Device + Hybrid AI Showcase. Sibling project to `surface-npu-demo` — not a fork.
Same proven patterns (Flask single-file, Foundry Local, silicon auto-detect, cost ticker), built
fresh around two stories:

1. **Hybrid Code-Gen Studio** — Azure frontier as control plane (mocked); local SLMs on **both
   the GPU and NPU** do the heavy lifting (GPU = bigger code model for scaffold/code, NPU = smaller
   model for tests/docs). Cost narrative: ~$1/project cloud-only vs ~$0.20/project hybrid.
2. **End-user inference at the edge** — Customer Assistant, Pre-Qual Helper, Money Insights,
   Document Intelligence. All on-device.

## Architecture

```
Browser  →  Flask app.py (localhost:5000)  →  cost_log (SSE)  →  Browser ticker
                  ├──→ mock_azure.py            (planner + reviewer; deterministic + delayed)
                  ├──→ foundry_client.get('coder')   →  Qwen2.5-Coder-7B on GPU
                  └──→ foundry_client.get('small')   →  Phi-4-Mini (Intel) / Qwen2.5-7B (ARM)
```

Every model call records a `cost_log.Event` carrying input/output tokens, route (cloud/local), and
duration. SSE on `/cost/stream` fans those to the right-rail ticker and the Cost Dashboard tab.

## Key files

| File | Purpose |
|------|---------|
| `app.py` | Flask app + inline HTML/CSS/JS (single-file UI) |
| `foundry_client.py` | Silicon detect, per-role lazy Foundry handles (GPU preferred for coder) |
| `mock_azure.py` | Simulated Azure frontier (`plan`, `review`, `cloud_only_generate`) |
| `pricing.py` | USD per-1K-token constants + helpers; one place to tune the narrative |
| `cost_log.py` | In-memory ring buffer of events + SSE subscribe/snapshot/summary |
| `codegen/pipeline.py` | Orchestrates `plan→scaffold→code→tests→docs`; also `run_cloud_only` |
| `codegen/prompts.py` | Per-stage system + user prompt templates |
| `codegen/specs/term_deposit_api.json` | Demo spec |
| `codegen/specs/term_deposit_api.plan.json` | Canned plan so the demo is rehearsable |
| `demo_data/products/zava_products.json` | Product knowledge for Customer Assistant |
| `demo_data/transactions_demo.csv` | Sample Zava Bank transactions for Money Insights |

## Running

```powershell
python app.py
```

Prereqs: Foundry Local installed, Python 3.10+, `pip install -r requirements.txt`.

## Conventions

* **All model calls go through `foundry_client.chat(role, ...)` or `mock_azure.*`.** Both record
  to `cost_log` — never call the OpenAI client directly from a route, or the ticker will lie.
* **JSON-only responses from SLMs** are parsed with `pipeline._safe_parse_json` which tolerates
  ```json fences and partial output. Reuse it for any new SLM endpoint.
* **Graceful degradation:** every endpoint must handle `foundry_client.get(role).available == False`
  with a deterministic stub response, so the demo never dead-ends on a missing runtime.
* **Single-spec hero demo.** The Code-Gen Studio is intentionally scripted to one bundled spec —
  trying to make it open-ended weakens the cost story. To add a spec, drop a new JSON in
  `codegen/specs/` and (optionally) a matching `.plan.json`.

## Branding

Zava Bank palette (yellow `#FFCC00`, black `#000000`, red accent `#E60023`) + Zava Bank navy `#0A1F44` +
yellow `#FFD200`. Placeholder logos only — not the official trademarked marks.

## Demo notes

* Open with **Cost Dashboard** (empty state), set up the $1 vs $0.20 hypothesis.
* Hero is **Hybrid Code-Gen Studio** — run hybrid first, then `Replay as cloud-only` for the contrast.
* Presenter hotkey **Shift+R** resets the cost ticker.

## Open items

* Final code-SLM pick depends on what Foundry catalog has on the target SKU; Qwen2.5-Coder-7B is
  the assumption.
* Optional: tiny *real* Azure OpenAI call path behind a feature flag for "live" demos.
* Optional: fleet-view tab multiplying the savings across an imagined Zava Bank dev workstation rollout.
