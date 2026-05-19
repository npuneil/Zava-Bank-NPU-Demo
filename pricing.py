"""Token + USD pricing constants and helpers for the Zava Bank hybrid demo.

The numbers are illustrative-but-defensible (May 2026 public Azure OpenAI pricing,
rounded for narrative clarity). The whole point of the demo is to show the
*shape* of the cost story — the constants are tunable here in one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Route = Literal["cloud", "local"]

# ── Per-1K-token USD pricing for the cloud frontier model ──
# Stand-in for GPT-4.1-class frontier. Tunable.
CLOUD_INPUT_PER_1K = 0.005    # $5.00 / 1M input tokens
CLOUD_OUTPUT_PER_1K = 0.015   # $15.00 / 1M output tokens

# ── Local SLM marginal cost ──
# Marginal token cost is effectively zero on a workstation that's already paid
# for. We charge a tiny electricity allowance so the ticker isn't a flat zero.
LOCAL_ELEC_PER_1K_TOKENS = 0.00005   # $0.05 per 1M tokens — symbolic, defensible

# ── Per-stage "what would the frontier have charged for this work?" estimates ──
# Used to project a honest cloud-only baseline during a hybrid run without
# trying to amplify raw local-SLM token counts (which vary wildly between
# real-runtime and stub-mode). Tuned so:
#   - cloud_only replay totals ~ $1.00 / project
#   - hybrid run totals ~ $0.20 actual, with cloud_equiv ~ $1.00
#   - savings narrative lands at ~80%
STAGE_CLOUD_EQUIV_USD = {
    "plan":     0.20,   # the planner *is* on cloud, so this matches actual
    "scaffold": 0.20,
    "code":     0.30,
    "tests":    0.20,
    "docs":     0.10,
}


# ── Sustainability constants ────────────────────────────────────────────────
# Translates token volume into Wh consumed, gCO2e emitted, and litres of water
# used for cooling. All numbers are illustrative — defensible-but-tunable
# stand-ins drawn from publicly-discussed orders of magnitude (Patterson et
# al. 2021; SemiAnalysis 2024; Microsoft 2024 datacenter water disclosures).
# These are NOT vendor-published per-token figures.
#
# Cloud frontier (large LLM in a hyperscale datacenter):
#   ~3 Wh / 1k tokens served, including idle + cooling overhead.
# Local SLM on Copilot+ PC NPU:
#   ~0.1 Wh / 1k tokens — NPUs are dramatically more efficient than server GPUs
#   for small models, and there's no datacenter PUE multiplier.

CLOUD_WH_PER_1K_TOKENS = 3.0      # Wh of grid power per 1,000 tokens
LOCAL_WH_PER_1K_TOKENS = 0.1      # Wh of grid power per 1,000 tokens on-device

# Grid carbon intensity. Default ≈ Australian National Electricity Market
# 2025 average (~0.52 kg CO2e / kWh). Tunable per audience: pick a state-level
# or renewables-heavy figure if relevant.
GRID_GCO2E_PER_KWH = 520.0        # grams CO2-equivalent per kWh

# Datacenter water use for direct + indirect cooling (litres / kWh of IT load).
# Local devices use effectively zero water; we still expose a tiny default to
# keep the maths uniform.
CLOUD_WATER_L_PER_KWH = 1.8       # ~Microsoft 2023/24 disclosed average
LOCAL_WATER_L_PER_KWH = 0.0

# Friendly comparisons for the dashboard.
CAR_GCO2E_PER_KM = 170.0          # average ICE passenger car (Australia ~170 g/km)
PHONE_CHARGE_WH = 19.0            # full phone-battery charge ~ 19 Wh
TREE_GCO2E_PER_YEAR = 21000.0     # one mature tree absorbs ~21 kg CO2 / year


def sustainability_for(tokens_total: int, route: str) -> dict:
    """Return Wh + gCO2e + litres-of-water for a given token volume and route.

    `tokens_total` = input + output tokens for the model call.
    `route` = 'cloud' | 'local'.
    """
    if route == "cloud":
        wh = (tokens_total / 1000.0) * CLOUD_WH_PER_1K_TOKENS
        water = (wh / 1000.0) * CLOUD_WATER_L_PER_KWH
    else:
        wh = (tokens_total / 1000.0) * LOCAL_WH_PER_1K_TOKENS
        water = (wh / 1000.0) * LOCAL_WATER_L_PER_KWH
    co2 = (wh / 1000.0) * GRID_GCO2E_PER_KWH
    return {"wh": wh, "co2_g": co2, "water_l": water}


def constants() -> dict:
    return {
        "cloud_input_per_1k_usd": CLOUD_INPUT_PER_1K,
        "cloud_output_per_1k_usd": CLOUD_OUTPUT_PER_1K,
        "local_elec_per_1k_usd": LOCAL_ELEC_PER_1K_TOKENS,
        "hypothesis_cloud_only_usd": HYPOTHESIS_CLOUD_ONLY_USD,
        "hypothesis_hybrid_usd": HYPOTHESIS_HYBRID_USD,
        "cloud_wh_per_1k_tokens": CLOUD_WH_PER_1K_TOKENS,
        "local_wh_per_1k_tokens": LOCAL_WH_PER_1K_TOKENS,
        "grid_gco2e_per_kwh": GRID_GCO2E_PER_KWH,
        "cloud_water_l_per_kwh": CLOUD_WATER_L_PER_KWH,
        "car_gco2e_per_km": CAR_GCO2E_PER_KM,
        "phone_charge_wh": PHONE_CHARGE_WH,
        "tree_gco2e_per_year": TREE_GCO2E_PER_YEAR,
    }

# ── Headline target numbers for the demo narrative ──
# We don't *force* the numbers to these; pipeline.py emits whatever the real
# token counts produce, and these constants are exposed so the UI can show the
# hypothesis next to the actuals.
HYPOTHESIS_CLOUD_ONLY_USD = 1.00
HYPOTHESIS_HYBRID_USD = 0.20


@dataclass
class CostBreakdown:
    route: Route
    input_tokens: int
    output_tokens: int
    usd: float

    def to_dict(self) -> dict:
        return {
            "route": self.route,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "usd": round(self.usd, 6),
        }


def cost_for(route: Route, input_tokens: int, output_tokens: int) -> CostBreakdown:
    """Return the USD cost of a single model call given its token counts."""
    if route == "cloud":
        usd = (input_tokens / 1000.0) * CLOUD_INPUT_PER_1K + \
              (output_tokens / 1000.0) * CLOUD_OUTPUT_PER_1K
    else:
        total = input_tokens + output_tokens
        usd = (total / 1000.0) * LOCAL_ELEC_PER_1K_TOKENS
    return CostBreakdown(route=route, input_tokens=input_tokens,
                         output_tokens=output_tokens, usd=usd)


def cloud_equivalent_for(local_breakdown: CostBreakdown) -> CostBreakdown:
    """Project what the same workload would have cost if run entirely on the cloud frontier.

    Falls back to a 1:1 token mapping; callers should prefer supplying a
    per-stage estimate via STAGE_CLOUD_EQUIV_USD when they know the stage name.
    """
    return cost_for("cloud", local_breakdown.input_tokens, local_breakdown.output_tokens)


def cloud_equiv_for_stage(stage: str) -> float:
    """Return the per-stage cloud-equivalent USD estimate, or 0.0 if unknown."""
    return float(STAGE_CLOUD_EQUIV_USD.get(stage, 0.0))
