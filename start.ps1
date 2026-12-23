$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backendDir = Join-Path $root "backend"
$frontendDir = Join-Path $root "frontend"

# Detect OS so start.ps1 works both in Windows PowerShell 5.1 and pwsh on macOS/Linux
$runningOnMac = $false
$runningOnLinux = $false
if (Get-Variable -Name IsMacOS -ErrorAction SilentlyContinue) { $runningOnMac = [bool]$IsMacOS }
if (Get-Variable -Name IsLinux -ErrorAction SilentlyContinue) { $runningOnLinux = [bool]$IsLinux }
$isUnix = $runningOnMac -or $runningOnLinux

if ($isUnix) {
    $venvPython = Join-Path $backendDir ".venv/bin/python"
    $npmCmd = (Get-Command npm -ErrorAction SilentlyContinue).Source
    $sysPython = (Get-Command python3.12 -ErrorAction SilentlyContinue).Source
    if (-not $sysPython) { $sysPython = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
} else {
    $venvPython = Join-Path $backendDir ".venv\Scripts\python.exe"
    $pyFallback = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    $nodeDirFallback = "$env:LOCALAPPDATA\Programs\nodejs"
    if ((Test-Path $nodeDirFallback) -and ($env:PATH -notlike "*$nodeDirFallback*")) {
        $env:PATH = "$nodeDirFallback;$env:PATH"
    }
    $sysPython = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $sysPython -or $sysPython -like "*WindowsApps*") {
        if (Test-Path $pyFallback) { $sysPython = $pyFallback }
    }
    $npmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    if (-not $npmCmd -and (Test-Path (Join-Path $nodeDirFallback "npm.cmd"))) {
        $npmCmd = Join-Path $nodeDirFallback "npm.cmd"
    }
}

if (-not (Test-Path $venvPython)) {
    if (-not $sysPython) { throw "Python 3.12+ not found. Install Python and re-run start.ps1." }
    Write-Host "Creating Python virtual environment..." -ForegroundColor Cyan
    & $sysPython -m venv (Join-Path $backendDir ".venv")
    & $venvPython -m pip install -r (Join-Path $backendDir "requirements.txt")
}

if (-not $npmCmd) { throw "npm not found. Install Node.js 18+ and re-run start.ps1." }

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Cyan
    Push-Location $frontendDir
    & $npmCmd install
    Pop-Location
}

Write-Host "1/3 Starting FastAPI backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
if ($isUnix) {
    $beLog = Join-Path $root ".backend.log"
    $feLog = Join-Path $root ".frontend.log"
    $beProc = Start-Process -FilePath $venvPython -ArgumentList "-m","uvicorn","app.main:app","--reload","--host","127.0.0.1","--port","8000" -WorkingDirectory $backendDir -RedirectStandardOutput $beLog -RedirectStandardError $beLog -PassThru
    $beProc.Id | Set-Content (Join-Path $root ".backend.pid")
} else {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$backendDir'; & '$venvPython' -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
}

Write-Host "    Waiting for backend /api/health to be ready..." -ForegroundColor DarkGray
$backendReady = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health" -TimeoutSec 2
        if ($health.status -eq "ok") {
            $backendReady = $true
            break
        }
    } catch {
        # keep waiting
    }
    Start-Sleep -Seconds 1
}
if (-not $backendReady) {
    throw "Backend did not respond on http://127.0.0.1:8000/api/health within 30 seconds."
}
Write-Host "    Backend is UP!" -ForegroundColor Green

Write-Host "2/3 Starting Vite frontend on http://127.0.0.1:5173 ..." -ForegroundColor Cyan
if ($isUnix) {
    $feProc = Start-Process -FilePath $npmCmd -ArgumentList "run","dev" -WorkingDirectory $frontendDir -RedirectStandardOutput $feLog -RedirectStandardError $feLog -PassThru
    $feProc.Id | Set-Content (Join-Path $root ".frontend.pid")
} else {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$frontendDir'; if (Test-Path '$nodeDirFallback') { `$env:PATH = '$nodeDirFallback;' + `$env:PATH }; & '$npmCmd' run dev"
}

$frontendReady = $false
for ($i = 0; $i -lt 25; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:5173" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -eq 200) {
            $frontendReady = $true
            break
        }
    } catch {
        # keep waiting
    }
    Start-Sleep -Seconds 1
}

if ($frontendReady) {
    Write-Host "3/3 Opening http://127.0.0.1:5173 ..." -ForegroundColor Green
    if ($runningOnMac) {
        Start-Process "open" -ArgumentList "http://127.0.0.1:5173"
    } elseif ($runningOnLinux) {
        Start-Process "xdg-open" -ArgumentList "http://127.0.0.1:5173"
    } else {
        Start-Process "http://127.0.0.1:5173"
    }
} else {
    Write-Host "Frontend is still starting; open http://127.0.0.1:5173 once Vite prints Ready." -ForegroundColor Yellow
}
Write-Host "Job Applier is running! Use ./stop.sh (macOS/Linux) or .\stop.ps1 (Windows) to stop." -ForegroundColor Yellow
