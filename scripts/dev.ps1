<#
.SYNOPSIS
    Start the SignalIQ API (port 8000) and web app (port 3000) in two PowerShell windows.

.EXAMPLE
    .\scripts\dev.ps1
#>
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$apiDir = Join-Path $root "apps\api"
$webDir = Join-Path $root "apps\web"
$python = Join-Path $apiDir ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Error "API venv not found at $python. Run: cd apps\api; py -3.12 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
}
if (-not (Test-Path (Join-Path $webDir "node_modules"))) {
    Write-Error "Web dependencies not installed. Run: cd apps\web; npm install"
}

# Fail early if a port is taken (e.g. another dev server), instead of
# opening a window whose server immediately exits.
foreach ($port in 8000, 3000) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($listener) {
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)" -ErrorAction SilentlyContinue
        $detail = if ($owner -and $owner.CommandLine) { $owner.CommandLine } else { "pid $($listener.OwningProcess)" }
        Write-Error "Port $port is already in use by: $detail`nStop that process, then run this script again."
    }
}

$apiCommand = "`$Host.UI.RawUI.WindowTitle = 'SignalIQ API :8000'; Set-Location -LiteralPath '$apiDir'; & '$python' -m uvicorn app.main:app --reload --port 8000"
$webCommand = "`$Host.UI.RawUI.WindowTitle = 'SignalIQ Web :3000'; Set-Location -LiteralPath '$webDir'; npm run dev -- --port 3000"

Start-Process powershell.exe -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $apiCommand
Start-Process powershell.exe -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $webCommand

Write-Host "Started SignalIQ:"
Write-Host "  API  http://localhost:8000/health"
Write-Host "  Web  http://localhost:3000"
Write-Host "Close each window (or press Ctrl+C in it) to stop."
