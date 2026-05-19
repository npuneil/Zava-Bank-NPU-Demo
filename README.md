# Zava Bank — On-Device + Hybrid AI Showcase 🏦

A showcase application demonstrating **on-device + hybrid AI for retail
banking**, running on a **Copilot+ PC NPU + iGPU** via **Microsoft Foundry
Local**. Two linked stories on a single device — one for developers, one for
mainstream customers — both built on local SLMs, with **Azure** used as the
*control plane* (planning, orchestration, review) rather than the workhorse.
No customer data leaves the device.

Optimized for **Intel Core Ultra (AI Boost NPU + iGPU)** with **Qwen 2.5
Coder 7B** on GPU and **Phi-4-mini** on NPU. **Snapdragon X / QNN** runtime
is auto-detected (falls back to **Qwen 2.5 7B** as the small SLM).

Built around a single thesis: **the work that actually has to be on the
frontier should be on the frontier; everything else belongs on the device.**
The demo tells that story through a live cost ticker that compares hybrid
versus cloud-only spend in real time as you walk the tabs.

## On-Device AI Prototypes & Sample Code

### Overview

This repository contains prototypes, demos, and sample code that illustrate
patterns for building on-device AI solutions. The content is provided for
educational and demonstration purposes only to help developers explore ideas
and implementation approaches.

This repository does not contain Microsoft products and is not a supported or
production-ready offering.

### Prototype & Sample Code Disclosure

- All code and demos are experimental prototypes or samples.
- They may be incomplete, change without notice, or be removed at any time.
- The contents are provided "as-is," without warranties or guarantees of any
  kind.

### No Product, Performance, or Business Claims

- This repository makes no claims about performance, accuracy, productivity,
  efficiency, cost savings, reliability, or security.
- Any example outputs, screenshots, logs, **cost figures, savings
  percentages, or token-spend projections** are illustrative only and should
  not be interpreted as typical or expected results. The "$1 vs $0.20 per
  project" cost narrative is a working hypothesis for discussion, computed
  against tunable constants in `pricing.py`, not a benchmark.

### AI Output Variability

- AI and machine-learning outputs may be non-deterministic, incomplete, or
  incorrect.
- Example outputs shown here are not guaranteed and may vary across runs,
  devices, or environments.

### Responsible AI Considerations

- These samples are intended to demonstrate technical patterns, not validated
  AI systems.
- Developers are responsible for evaluating fairness, reliability, privacy,
  accessibility, and safety before using similar approaches in real
  applications.
- Do not deploy AI solutions based on this code without appropriate testing,
  human oversight, and safeguards.

### No Professional Advice

This demo includes modules that resemble customer service, loan
pre-qualification, transaction categorization, personal-finance coaching, and
KYC-style document extraction workflows. **Nothing produced by this
application constitutes financial, lending, credit, tax, legal, compliance,
or KYC/AML advice.** It is illustrative output from a small language model
running on a developer's laptop. Real banking operations remain bound by
applicable laws and regulations (including but not limited to ASIC, APRA,
AUSTRAC, Privacy Act 1988, NCCP, Banking Code of Practice, AML/CTF, PCI-DSS,
and equivalent regulations in any other jurisdiction). Operators must apply
human review, appropriate authority to act, and discipline-specific
safeguards before any use that touches real customers, real accounts, real
applications, or real transactions.

### Data & Fictitious Content

- **Zava Bank is a fictitious bank used purely for illustration.** Any
  customer names, account numbers, BSBs, transactions, product codes, rates,
  fees, narratives, or scenarios used in this demo are fictitious.
- Product rates and fees shown in the bundled demo data are placeholders,
  not a real rate sheet from any bank.
- Do not use real customer PII, account numbers, payslips, statements,
  identity documents, or other personal or confidential financial data
  without proper authorization and protections.

### Third-Party Components

- The repository references third-party libraries and tools (including
  Foundry Local, OpenVINO, ONNX Runtime, Qwen 2.5 Coder, Phi-4-mini, Flask,
  the OpenAI Python SDK, and others).
- Use of those components is subject to their respective licenses and terms.

### No Endorsement / No Affiliation

This is an independent reference demo. Use of any vendor, regulator, or
product name (including but not limited to Microsoft, Azure, Azure OpenAI,
Intel, Qualcomm, Foundry Local, OpenVINO, ONNX Runtime, Qwen, Phi-4-mini,
ASIC, APRA, AUSTRAC) is for descriptive context only and does not imply
affiliation, sponsorship, or endorsement by any of those organizations.
"Zava Bank" is a fictitious brand used for illustration; any resemblance to
a real bank, brand, or institution is coincidental.

### No Support

The repository owner does not provide support, SLAs, or warranties for the
contents of this repository.

### Summary

By using this repository, you acknowledge that it contains illustrative
prototypes and sample code only, not supported or production-ready software,
and that any use of it in a real banking, financial-services, commercial, or
operational setting is solely at your own risk and subject to your own
legal, regulatory, prudential, and operational duties.

---

## Two stories · six tabs

| # | Story | Tab | What it does on the device |
|---|---|---|---|
| 1 | **Developer · hybrid** | **Hybrid Code-Gen Studio** (hero) | Five-stage pipeline. Azure frontier model (mocked) produces the build plan; **GPU + NPU together** generate the project on-device — GPU runs the larger code SLM for *scaffold* and *code* stages, NPU runs the smaller SLM for *tests* and *docs* stages. Outputs a real, downloadable Flask project (Zava Bank Term Deposit Calculator API). |
| 2 | **Developer · hybrid** | **"Replay as cloud-only" toggle** | Same spec, all stages routed to the frontier. Cost ticker climbs from ~$0.20 to ~$1.00 so the comparison tells itself. |
| 3 | **Mainstream user · on-device** | **Customer Assistant** | Plain-English Q&A over a Zava Bank product knowledge base (offset accounts, savings bonus conditions, term-deposit early-break, home-loan basics). Zero tokens to cloud. |
| 4 | **Mainstream user · on-device** | **Pre-Qualification Helper** | Free-text narrative ("we earn $135k, deposit $130k, looking at a $920k house") → structured fields, derived LVR and debt-to-income, with a *consumer-side* hybrid escalation card when the case is complex. |
| 5 | **Mainstream user · on-device** | **Money Insights** | Drop a transactions CSV (or use the bundled demo file) → on-device categorization + a 3-bullet "what changed this month" summary. |
| 6 | **Mainstream user · on-device** | **Document Intelligence** | KYC-style extraction from a payslip or statement OCR text → structured JSON (name, employer, net pay, BSB, account last-4, confidence). |
| — | **Cross-cutting** | **Cost Dashboard** + live ticker | Cumulative session view: **Cloud-only projection**, **Hybrid actual**, **Savings %**, per-tab breakdown, and a streaming event feed of every model call. Presenter hotkey **Shift+R** resets the ticker between rehearsals. |

The cost ticker is wired through Server-Sent Events from a central
`cost_log.py`, so every model call from every tab updates the right rail in
real time — there is no fudging.

## Quick start (Windows, Intel NPU + iGPU)

```powershell
# 1. Install Foundry Local + the on-device models (one-time)
winget install Microsoft.FoundryLocal
foundry model run qwen2.5-coder-7b          # GPU workhorse for scaffold + code
foundry model run phi-4-mini                # NPU workhorse for tests + docs + consumer tabs

# 2. Set up the Python venv
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 3. Launch (defaults to port 5000)
.\.venv\Scripts\python.exe app.py
# → http://localhost:5000
```

Or run the helpers:

```powershell
.\setup.ps1     # idempotent: venv + deps + Foundry check + model pre-pull
.\run.bat       # launch helper that uses .venv if present
```

The app auto-detects silicon at startup (Intel Core Ultra vs Snapdragon X)
via WMI CPU-name lookup, and picks the right small-SLM alias (`phi-4-mini`
on Intel; `qwen2.5-7b` on Snapdragon, which has a known NPU crash on
Phi-3.5).

## Keeping the SLMs warm

The on-device SLMs idle out of NPU memory after a while. Run the warmup
heartbeat alongside the app and the first click of any tab will be fast even
after a long demo gap:

```powershell
.\warmup.ps1                       # 10-minute heartbeat, default URL
.\warmup.ps1 -IntervalSeconds 300  # 5-minute heartbeat
.\warmup.ps1 -Once                 # one-shot check, then exit
```

The script calls the `/warmup` endpoint on the Flask app, which idempotently
re-resolves both model handles, asks Foundry Local to (re-)load each one,
and returns a status JSON.

## Prerequisites

- **Windows 11 Copilot+ PC** with an NPU (Intel Core Ultra or Snapdragon X)
- **An iGPU or discrete GPU** for the code-gen story (Qwen 2.5 Coder 7B runs
  on GPU via Foundry Local). Without a GPU the consumer tabs still work; the
  code-gen tab gracefully falls back to a deterministic stubbed project so
  the UI still narrates end-to-end.
- **Python 3.10+**
- **Foundry Local** installed (`winget install Microsoft.FoundryLocal`)

## Architecture

```
Browser  ──HTTP──>  Flask app.py (localhost:5000)
   │                    │
   │  SSE              ├──> mock_azure.py            (planner + reviewer — deterministic + delayed)
   │  /cost/stream     ├──> foundry_client.get('coder')   →  Qwen 2.5 Coder 7B  on GPU
   │                   ├──> foundry_client.get('small')   →  Phi-4-mini (Intel) / Qwen 2.5 7B (ARM)  on NPU
   │                   └──> cost_log.py              (in-memory ring buffer + SSE fan-out)
   ▼
right-rail cost ticker  +  Cost Dashboard tab
```

| Module | Purpose |
|---|---|
| `app.py` | Flask app + inline HTML/CSS/JS for all six tabs |
| `foundry_client.py` | Silicon detect; lazy per-role Foundry handles; GPU preferred for `coder`, NPU preferred for `small` |
| `mock_azure.py` | Deterministic mock of the Azure frontier — `plan`, `review`, `cloud_only_generate` |
| `pricing.py` | USD per-1K-token constants + per-stage cloud-equivalent estimates. **One place to tune the narrative.** |
| `cost_log.py` | In-memory event log + `/cost/stream` SSE + `/cost/snapshot` summary |
| `codegen/pipeline.py` | Orchestrates Spec → Plan → Scaffold → Code → Tests → Docs; also `run_cloud_only` for the replay button |
| `codegen/prompts.py` | Per-stage system + user prompt templates |
| `codegen/specs/term_deposit_api.json` | The bundled banking-flavoured spec |
| `codegen/specs/term_deposit_api.plan.json` | Canned plan so the demo is rehearsable end-to-end |
| `demo_data/products/zava_products.json` | Product knowledge for the Customer Assistant |
| `demo_data/transactions_demo.csv` | Sample transactions for the Money Insights tab |

The Azure frontier is **mocked**, not called. To wire a real Azure OpenAI
endpoint, swap `mock_azure.plan` for an SDK call and keep the same return
shape (`{plan, usage, model, latency_ms}`); no other module needs to change.

## What's mocked, what's real

| Surface | Real | Mocked |
|---|---|---|
| Azure frontier (planner + reviewer) | — | `mock_azure.py` with deterministic plans + simulated network latency |
| Local code SLM (GPU) | `qwen2.5-coder-7b` via Foundry Local | Deterministic stub project if Foundry unavailable |
| Local small SLM (NPU) | `phi-4-mini` (Intel) / `qwen2.5-7b` (Snapdragon) via Foundry Local | Deterministic stub responses if Foundry unavailable |
| Token + duration numbers | Real, emitted by the runtime | — |
| USD pricing | Tunable constants in `pricing.py` (representative public Azure OpenAI rates) | — |

Every consumer endpoint degrades gracefully when Foundry isn't reachable, so
the UI always narrates end-to-end — useful for storyboarding the demo on a
machine without GPU, NPU, or Foundry installed.

## Demo experience (suggested order)

1. **Open with the Cost Dashboard tab** to set up the headline: "the working
   hypothesis is ~$1 / project cloud-only vs ~$0.20 / project hybrid — let's
   test that, live."
2. **Switch to Hybrid Code-Gen Studio** (default tab). Hit **▶ Run hybrid
   pipeline**. Narrate the five stages as they light up: *Spec → Plan* is
   the only cloud call (Azure frontier as control plane); *Scaffold → Code*
   run on **GPU**; *Tests → Docs* run on **NPU**. Right rail climbs to
   ~$0.20 with ~80% savings.
3. **Hit ☁ Replay as cloud-only.** Same spec, all stages on the frontier.
   Ticker jumps to ~$1.00. Savings number tells the story without you having
   to.
4. **Click ⬇ Download project zip** and open `app.py`, `tests/test_app.py`,
   `README.md` to show it's a real project, not a slide.
5. **Walk the four consumer tabs.** Customer Assistant ("What's an offset
   account?"); Pre-Qual Helper (paste the sample narrative → form +
   escalation card); Money Insights (analyze demo CSV → three bullets);
   Document Intelligence (sample payslip → structured fields).
6. **Return to the Cost Dashboard.** By-tab breakdown now shows every
   interaction with its actual vs cloud-equivalent cost.

Presenter hotkey: **Shift+R** resets the cost ticker between runs.

## Tuning the cost narrative

`pricing.py` is the single source of truth:

- `CLOUD_INPUT_PER_1K` / `CLOUD_OUTPUT_PER_1K` — frontier model USD pricing.
- `LOCAL_ELEC_PER_1K_TOKENS` — symbolic local-electricity allowance so the
  ticker isn't a flat zero.
- `STAGE_CLOUD_EQUIV_USD` — per-stage "what would the frontier have charged
  for this work?" estimate. This is what lets the hybrid run project a
  realistic cloud-only baseline regardless of how many tokens the local SLM
  happens to emit.

The token counts on the mocked Azure calls live in `mock_azure.py` (planner
and `cloud_only_generate`). Adjust both files together to retell the story
with different unit economics.

## Notes

- **Default port is 5000.** Change it by editing the last line of `app.py`.
- **Single-spec hero demo.** The code-gen tab is intentionally scripted to
  one bundled spec — opening it up to arbitrary specs weakens the cost
  comparison. To add a spec, drop a new JSON in `codegen/specs/` (and
  optionally a matching `<id>.plan.json` for a deterministic plan).
- **NPU is single-request** on most current devices. The pipeline serializes
  stages naturally, so this is not a problem here.

## License

MIT. See the disclaimers above — this is a demonstration project; "Zava
Bank" is a fictitious brand, and any vendor or regulator naming is
illustrative only and implies no affiliation or endorsement.
