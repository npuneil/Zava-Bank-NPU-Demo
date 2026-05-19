"""In-memory cost/event log + SSE stream for the live cost ticker.

Every model call (real local SLM or mocked Azure) emits an Event. The web UI
subscribes to /cost/stream and renders the ticker + dashboard from these
events. Kept in-process and simple — this is a single-user demo.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import Optional

from pricing import (CostBreakdown, cost_for, cloud_equivalent_for, cloud_equiv_for_stage,
                     sustainability_for, CAR_GCO2E_PER_KM, PHONE_CHARGE_WH, TREE_GCO2E_PER_YEAR)


@dataclass
class Event:
    ts: float
    tab: str                # 'codegen' | 'assistant' | 'prequal' | 'insights' | 'docintel' | 'system'
    stage: str              # human-readable, e.g. 'plan', 'scaffold', 'code', 'tests', 'docs'
    route: str              # 'cloud' | 'local'
    model: str              # alias label, e.g. 'gpt-4.1 (mock)' or 'qwen2.5-coder-7b'
    device: str             # 'cloud' | 'GPU' | 'NPU' | 'CPU'
    input_tokens: int
    output_tokens: int
    usd: float
    cloud_equiv_usd: float  # what the same call would have cost cloud-only
    wh: float               # energy used (actual route)
    co2_g: float            # CO2e emitted (actual route)
    water_l: float          # litres of cooling water (actual route)
    cloud_equiv_wh: float
    cloud_equiv_co2_g: float
    cloud_equiv_water_l: float
    duration_ms: int
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


_LOCK = threading.Lock()
_EVENTS: deque[Event] = deque(maxlen=500)
_SUBSCRIBERS: list[queue.Queue] = []


def record(*, tab: str, stage: str, route: str, model: str, device: str,
           input_tokens: int, output_tokens: int, duration_ms: int,
           meta: Optional[dict] = None) -> Event:
    """Record a model call and fan it out to SSE subscribers. Returns the Event."""
    cb: CostBreakdown = cost_for(route, input_tokens, output_tokens)
    if route == "local":
        # Prefer per-stage estimate; fall back to 1:1 token mapping.
        stage_est = cloud_equiv_for_stage(stage)
        cloud_equiv = stage_est if stage_est > 0 else cloud_equivalent_for(cb).usd
    else:
        cloud_equiv = cb.usd  # cloud call: equivalent IS itself

    total_tok = input_tokens + output_tokens
    sus = sustainability_for(total_tok, route)
    sus_cloud = sustainability_for(total_tok, "cloud")

    ev = Event(
        ts=time.time(),
        tab=tab, stage=stage, route=route, model=model, device=device,
        input_tokens=input_tokens, output_tokens=output_tokens,
        usd=round(cb.usd, 6), cloud_equiv_usd=round(cloud_equiv, 6),
        wh=round(sus["wh"], 6),
        co2_g=round(sus["co2_g"], 6),
        water_l=round(sus["water_l"], 6),
        cloud_equiv_wh=round(sus_cloud["wh"], 6),
        cloud_equiv_co2_g=round(sus_cloud["co2_g"], 6),
        cloud_equiv_water_l=round(sus_cloud["water_l"], 6),
        duration_ms=duration_ms, meta=meta or {},
    )
    with _LOCK:
        _EVENTS.append(ev)
        dead = []
        for q in _SUBSCRIBERS:
            try:
                q.put_nowait(ev)
            except queue.Full:
                dead.append(q)
        for q in dead:
            try:
                _SUBSCRIBERS.remove(q)
            except ValueError:
                pass
    return ev


def reset() -> None:
    """Clear the event buffer (presenter-mode hotkey calls this)."""
    with _LOCK:
        _EVENTS.clear()


def snapshot() -> list[dict]:
    with _LOCK:
        return [ev.to_dict() for ev in _EVENTS]


def summary() -> dict:
    """Aggregate totals used by the dashboard and ticker headline."""
    actual_usd = 0.0
    cloud_only_usd = 0.0
    actual_wh = 0.0
    cloud_only_wh = 0.0
    actual_co2 = 0.0
    cloud_only_co2 = 0.0
    actual_water = 0.0
    cloud_only_water = 0.0
    by_route = {"cloud": 0, "local": 0}
    by_tab: dict[str, dict] = {}
    with _LOCK:
        events = list(_EVENTS)
    for ev in events:
        actual_usd += ev.usd
        cloud_only_usd += ev.cloud_equiv_usd
        actual_wh += ev.wh
        cloud_only_wh += ev.cloud_equiv_wh
        actual_co2 += ev.co2_g
        cloud_only_co2 += ev.cloud_equiv_co2_g
        actual_water += ev.water_l
        cloud_only_water += ev.cloud_equiv_water_l
        by_route[ev.route] = by_route.get(ev.route, 0) + 1
        bt = by_tab.setdefault(ev.tab, {"count": 0, "usd": 0.0, "cloud_equiv_usd": 0.0})
        bt["count"] += 1
        bt["usd"] += ev.usd
        bt["cloud_equiv_usd"] += ev.cloud_equiv_usd
    savings = cloud_only_usd - actual_usd
    savings_pct = (savings / cloud_only_usd * 100.0) if cloud_only_usd > 0 else 0.0

    # Sustainability deltas + friendly comparisons.
    wh_saved = max(0.0, cloud_only_wh - actual_wh)
    co2_saved = max(0.0, cloud_only_co2 - actual_co2)
    water_saved = max(0.0, cloud_only_water - actual_water)
    car_km_saved = (co2_saved / CAR_GCO2E_PER_KM) if CAR_GCO2E_PER_KM > 0 else 0.0
    phone_charges_saved = (wh_saved / PHONE_CHARGE_WH) if PHONE_CHARGE_WH > 0 else 0.0
    tree_years_saved = (co2_saved / TREE_GCO2E_PER_YEAR) if TREE_GCO2E_PER_YEAR > 0 else 0.0

    return {
        "events": len(events),
        "by_route": by_route,
        "by_tab": {k: {"count": v["count"],
                       "usd": round(v["usd"], 6),
                       "cloud_equiv_usd": round(v["cloud_equiv_usd"], 6)}
                   for k, v in by_tab.items()},
        "actual_usd": round(actual_usd, 6),
        "cloud_only_usd": round(cloud_only_usd, 6),
        "savings_usd": round(savings, 6),
        "savings_pct": round(savings_pct, 2),
        "sustainability": {
            "actual_wh": round(actual_wh, 4),
            "cloud_only_wh": round(cloud_only_wh, 4),
            "wh_saved": round(wh_saved, 4),
            "actual_co2_g": round(actual_co2, 4),
            "cloud_only_co2_g": round(cloud_only_co2, 4),
            "co2_g_saved": round(co2_saved, 4),
            "actual_water_l": round(actual_water, 6),
            "cloud_only_water_l": round(cloud_only_water, 6),
            "water_l_saved": round(water_saved, 6),
            "car_km_saved": round(car_km_saved, 3),
            "phone_charges_saved": round(phone_charges_saved, 2),
            "tree_years_saved": round(tree_years_saved, 6),
        },
    }


def subscribe() -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=200)
    with _LOCK:
        _SUBSCRIBERS.append(q)
    return q


def unsubscribe(q: queue.Queue) -> None:
    with _LOCK:
        try:
            _SUBSCRIBERS.remove(q)
        except ValueError:
            pass


def sse_format(ev: Event) -> str:
    return f"data: {json.dumps(ev.to_dict())}\n\n"
