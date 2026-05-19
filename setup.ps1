# setup.ps1 — Zava Bank On-Device + Hybrid AI Showcase
# Idempotent first-time setup: venv, deps, Foundry Local check, model pre-pull.

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    Write-Host "[1/4] Creating .venv (if missing)..." -ForegroundColor Cyan
    if (-not (Test-Path ".venv")) {
        python -m venv .venv
    }
    & .\.venv\Scripts\python.exe -m pip install --upgrade pip

    Write-Host "[2/4] Installing requirements..." -ForegroundColor Cyan
    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt

    Write-Host "[3/4] Checking Foundry Local..." -ForegroundColor Cyan
    $foundry = Get-Command foundry -ErrorAction SilentlyContinue
    if ($null -eq $foundry) {
        Write-Warning "Foundry Local not on PATH. Install with: winget install Microsoft.FoundryLocal"
    } else {
        Write-Host "  found: $($foundry.Source)" -ForegroundColor Green
    }

    Write-Host "[4/4] Pre-pulling models (this can take a while)..." -ForegroundColor Cyan
    $cpu = (Get-CimInstance Win32_Processor).Name
    $small = if ($cpu -match "Qualcomm|Snapdragon") { "qwen2.5-7b" } else { "phi-4-mini" }
    Write-Host "  silicon detected: $cpu"
    Write-Host "  small SLM alias:  $small"
    Write-Host "  coder SLM alias:  qwen2.5-coder-7b"

    if ($null -ne $foundry) {
        try { & foundry model run qwen2.5-coder-7b --no-interactive } catch { Write-Warning "coder pre-pull failed: $_" }
        try { & foundry model run $small --no-interactive } catch { Write-Warning "small pre-pull failed: $_" }
    }

    Write-Host "`nSetup complete. Launch with:  .\run.bat" -ForegroundColor Green
}
finally {
    Pop-Location
}
