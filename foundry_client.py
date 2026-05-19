"""Thin Foundry Local client — bypasses the SDK (which changed shape in v1.0)
in favor of direct OpenAI-compatible HTTP. This is more stable across SDK
breaking changes and works fine for our needs.

Discovery:
  1. FOUNDRY_ENDPOINT env var (e.g. http://127.0.0.1:55217)
  2. `foundry service status` output (parses the URL it prints)
  3. Common default ports (5273, etc.) — last resort

Once an endpoint is found, we:
  - GET /v1/models to enumerate what's actually loaded/cached on this machine
  - Choose a concrete model ID for each role (coder, small) preferring GPU for
    coder and NPU for small. The alias preference list is in CODER_PREFERENCES
    and SMALL_PREFERENCES.
  - Optionally call POST /openai/load/<alias> to ensure the model is warm.

`get(role)` returns a ModelHandle with the chosen model_id + an OpenAI client.
`chat(role, ...)` is the standard wrapper.
`warmup()` (idempotent) hits both roles once so subsequent calls are fast.
`ensure_loaded(model_id)` re-issues the load request — used by the warmup
heartbeat script.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Optional

from openai import OpenAI


# ── Silicon detect ──────────────────────────────────────────────────────────
def detect_silicon() -> str:
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
            capture_output=True, text=True, timeout=5,
        )
        cpu = (result.stdout or "").strip().lower()
        if "qualcomm" in cpu or "snapdragon" in cpu:
            return "qualcomm"
        if "intel" in cpu:
            return "intel"
    except Exception:
        pass
    arch = platform.machine().lower()
    if arch in ("arm64", "aarch64"):
        return "arm64"
    return "intel"


SILICON = detect_silicon()
IS_ARM = SILICON in ("qualcomm", "arm64")

if SILICON == "qualcomm":
    CHIP_LABEL = "Snapdragon X (NPU + GPU)"
elif SILICON == "arm64":
    CHIP_LABEL = "ARM64 Copilot+ PC"
else:
    CHIP_LABEL = "Intel Core Ultra (NPU + GPU)"


# ── Role -> preferred model aliases, in order of preference ─────────────────
# Each entry is (alias, device_hint) where device_hint is informational.
# `alias` is what we POST to /openai/load/<alias> to ensure load.
# We then resolve the actual loaded model_id from /v1/models by substring match.
CODER_PREFERENCES = [
    ("qwen2.5-coder-1.5b", "GPU"),     # workhorse for scaffold/code
    ("qwen2.5-coder-0.5b", "NPU"),     # fallback if 1.5b not cached
    ("phi-4-mini", "GPU"),             # ultimate fallback
]

SMALL_PREFERENCES = [
    ("phi-4-mini", "NPU"),             # default for tests/docs + consumer tabs on Intel
] if not IS_ARM else [
    ("qwen2.5-7b", "NPU"),
    ("qwen2.5-1.5b", "NPU"),
    ("phi-4-mini", "GPU"),
]

# Visible labels (used by the UI / status)
CODER_ALIAS = CODER_PREFERENCES[0][0]
SMALL_ALIAS = SMALL_PREFERENCES[0][0]
CODER_LABEL = CODER_ALIAS
SMALL_LABEL = SMALL_ALIAS


# ── Endpoint discovery ──────────────────────────────────────────────────────
def _discover_endpoint() -> Optional[str]:
    env = os.environ.get("FOUNDRY_ENDPOINT")
    if env:
        return env.rstrip("/")
    # Parse `foundry service status` output for the URL.
    try:
        out = subprocess.run(
            ["foundry", "service", "status"],
            capture_output=True, text=True, timeout=8,
        ).stdout
        m = re.search(r"http://127\.0\.0\.1:\d+", out)
        if m:
            return m.group(0)
    except Exception:
        pass
    # Try `foundry service ps` too (different versions print differently).
    try:
        out = subprocess.run(
            ["foundry", "service", "ps"],
            capture_output=True, text=True, timeout=8,
        ).stdout
        m = re.search(r"http://127\.0\.0\.1:\d+", out)
        if m:
            return m.group(0)
    except Exception:
        pass
    return None


def _http_get_json(url: str, timeout: float = 5.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _http_post(url: str, body: Optional[dict] = None, timeout: float = 120.0) -> Optional[dict]:
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode("utf-8")
            try:
                return json.loads(txt)
            except Exception:
                return {"_raw": txt}
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"}


# ── Handle plumbing ─────────────────────────────────────────────────────────
@dataclass
class ModelHandle:
    alias: str
    model_id: str
    client: OpenAI
    device: str           # 'GPU' | 'NPU' | 'CPU' | 'stub'
    available: bool


_handles: dict[str, ModelHandle] = {}
_lock = threading.Lock()
_endpoint_cache: Optional[str] = None


def endpoint() -> Optional[str]:
    global _endpoint_cache
    if _endpoint_cache:
        # Verify it still works
        if _http_get_json(_endpoint_cache + "/v1/models", timeout=2) is not None:
            return _endpoint_cache
    _endpoint_cache = _discover_endpoint()
    return _endpoint_cache


def _list_models(ep: str) -> list[dict]:
    j = _http_get_json(ep + "/v1/models")
    if not j:
        return []
    return j.get("data", []) or []


def _resolve_model_id(ep: str, alias: str, prefer_device: str) -> Optional[tuple[str, str]]:
    """Pick the best loaded model id matching an alias prefix.

    Returns (model_id, device_label) or None.
    Prefers `prefer_device` (GPU/NPU) when multiple variants match.
    """
    models = _list_models(ep)
    norm_alias = alias.lower()
    matches = []
    for m in models:
        mid = m.get("id", "")
        if not mid:
            continue
        low = mid.lower()
        # 'phi-4-mini' should match 'phi-4-mini-instruct-...', not 'phi-4-mini-reasoning'
        if not low.startswith(norm_alias):
            continue
        if "-reasoning" in low and "reasoning" not in norm_alias:
            continue
        device = "NPU" if "openvino-npu" in low else "GPU" if ("openvino-gpu" in low or "generic-gpu" in low) else "CPU"
        matches.append((mid, device))
    if not matches:
        return None
    # Prefer requested device, then any
    matches.sort(key=lambda t: 0 if t[1] == prefer_device else 1)
    return matches[0]


def _ensure_loaded(ep: str, alias: str) -> bool:
    """POST /openai/load/<alias> to ensure the model is warm. Returns success bool."""
    resp = _http_post(f"{ep}/openai/load/{alias}", timeout=240)
    return bool(resp and "_error" not in resp)


def _init_role(role: str, preferences: list[tuple[str, str]]) -> ModelHandle:
    ep = endpoint()
    if not ep:
        return ModelHandle(alias=preferences[0][0], model_id=preferences[0][0],
                           client=OpenAI(base_url="http://127.0.0.1:5273/v1", api_key="not-needed"),
                           device="stub", available=False)
    for alias, prefer_dev in preferences:
        # If already loaded, use as-is. Otherwise request load and retry.
        resolved = _resolve_model_id(ep, alias, prefer_dev)
        if resolved is None:
            _ensure_loaded(ep, alias)
            # Wait briefly for load
            for _ in range(5):
                resolved = _resolve_model_id(ep, alias, prefer_dev)
                if resolved:
                    break
                time.sleep(2)
        if resolved:
            mid, dev = resolved
            client = OpenAI(base_url=f"{ep}/v1", api_key="not-needed")
            return ModelHandle(alias=alias, model_id=mid, client=client, device=dev, available=True)
    # All preferences failed
    return ModelHandle(alias=preferences[0][0], model_id=preferences[0][0],
                       client=OpenAI(base_url=f"{ep}/v1", api_key="not-needed"),
                       device="stub", available=False)


def get(role: str) -> ModelHandle:
    with _lock:
        h = _handles.get(role)
        if h is not None and h.available:
            return h
        if role == "coder":
            h = _init_role("coder", CODER_PREFERENCES)
        elif role == "small":
            h = _init_role("small", SMALL_PREFERENCES)
        else:
            raise ValueError(f"unknown role: {role}")
        _handles[role] = h
        print(f"  [{role}] alias={h.alias} model={h.model_id} device={h.device} available={h.available}", flush=True)
        return h


def warmup() -> dict:
    """Idempotent warmup of both roles. Returns a status dict."""
    # Force re-init of any stale handles.
    with _lock:
        _handles.clear()
    coder = get("coder")
    small = get("small")
    return {
        "endpoint": endpoint(),
        "coder": {"alias": coder.alias, "model_id": coder.model_id, "device": coder.device, "available": coder.available},
        "small": {"alias": small.alias, "model_id": small.model_id, "device": small.device, "available": small.available},
    }


def chat(role: str, **kwargs):
    """Convenience wrapper: ensures model param is set, with one reconnect retry
    if the foundry service has moved to a new port (it restarts on cache ops).
    """
    h = get(role)
    kwargs.setdefault("model", h.model_id)
    try:
        return h.client.chat.completions.create(**kwargs)
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        if any(s in msg for s in ("Connection", "Connect", "refused", "timed out")):
            with _lock:
                global _endpoint_cache
                _endpoint_cache = None
                _handles.pop(role, None)
            h2 = get(role)
            kwargs["model"] = h2.model_id
            return h2.client.chat.completions.create(**kwargs)
        raise


def status() -> dict:
    return {
        "silicon": SILICON,
        "chip_label": CHIP_LABEL,
        "endpoint": endpoint(),
        "roles": {
            role: {
                "alias": h.alias,
                "model_id": h.model_id,
                "device": h.device,
                "available": h.available,
            }
            for role, h in _handles.items()
        },
    }
