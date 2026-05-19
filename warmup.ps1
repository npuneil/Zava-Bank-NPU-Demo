# warmup.ps1 — Heartbeat that keeps the Zava Bank demo's local SLMs warm.
#
# Hits the Flask app's /warmup endpoint every $IntervalSeconds (default 600s,
# i.e. 10 minutes). If the app is down or models are cold, it tries to wake
# them. Designed to run alongside the demo (in a separate terminal) for as
# long as the demo session is active.
#
# Usage:
#   .\warmup.ps1                       # 10-minute heartbeat, default URL
#   .\warmup.ps1 -IntervalSeconds 300  # 5-minute heartbeat
#   .\warmup.ps1 -Once                 # one-shot check, then exit
#   .\warmup.ps1 -Url http://127.0.0.1:5000

[CmdletBinding()]
param(
    [string]$Url = "http://127.0.0.1:5000",
    [int]$IntervalSeconds = 600,
    [switch]$Once
)

$ErrorActionPreference = "Continue"

function Write-Status {
    param([string]$Level, [string]$Message)
    $stamp = Get-Date -Format "HH:mm:ss"
    $color = switch ($Level) {
        "ok"   { "Green" }
        "warm" { "Yellow" }
        "err"  { "Red" }
        default { "Gray" }
    }
    Write-Host "[$stamp] " -NoNewline -ForegroundColor DarkGray
    Write-Host ("{0,-4} " -f $Level.ToUpper()) -NoNewline -ForegroundColor $color
    Write-Host $Message
}

function Invoke-Warmup {
    param([string]$BaseUrl)

    # 1. Health probe
    try {
        $h = Invoke-RestMethod -Uri "$BaseUrl/health" -TimeoutSec 5
        if (-not $h.status -or $h.status -ne "ok") {
            Write-Status "err" "App responded but status != 'ok'"
            return $false
        }
    } catch {
        Write-Status "err" ("App unreachable at {0} ({1})" -f $BaseUrl, $_.Exception.Message)
        return $false
    }

    # 2. Trigger warmup (idempotent on the server side)
    try {
        $w = Invoke-RestMethod -Uri "$BaseUrl/warmup" -Method Post -TimeoutSec 300
        $coderOk = $w.coder.available
        $smallOk = $w.small.available
        $coderDev = if ($w.coder.device) { $w.coder.device } else { "?" }
        $smallDev = if ($w.small.device) { $w.small.device } else { "?" }
        $coderMid = if ($w.coder.model_id) { $w.coder.model_id } else { "?" }
        $smallMid = if ($w.small.model_id) { $w.small.model_id } else { "?" }

        if ($coderOk -and $smallOk) {
            Write-Status "ok" ("coder=$coderMid [$coderDev]  small=$smallMid [$smallDev]")
            return $true
        } else {
            Write-Status "warm" ("partial - coder.available=$coderOk small.available=$smallOk  endpoint=$($w.endpoint)")
            return $false
        }
    } catch {
        Write-Status "err" ("/warmup failed: {0}" -f $_.Exception.Message)
        return $false
    }
}

# Header
Write-Host ""
Write-Host "Zava Bank demo warmup heartbeat" -ForegroundColor Cyan
Write-Host "  url:      $Url"
Write-Host "  interval: $IntervalSeconds s"
Write-Host "  Ctrl+C to stop"
Write-Host ""

# First tick is immediate
$ok = Invoke-Warmup -BaseUrl $Url
if ($Once) { if ($ok) { exit 0 } else { exit 1 } }

while ($true) {
    Start-Sleep -Seconds $IntervalSeconds
    [void](Invoke-Warmup -BaseUrl $Url)
}
