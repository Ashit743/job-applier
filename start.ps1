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

$fetchBackend = if ($env:FETCH_BACKEND) { $env:FETCH_BACKEND.Trim().ToLower() } else { "python" }
$goFetcherUrl = if ($env:GO_FETCHER_URL) { $env:GO_FETCHER_URL.Trim() } else { "http://127.0.0.1:8090" }
$kafkaBrokers = if ($env:KAFKA_BROKERS) { $env:KAFKA_BROKERS.Trim() } else { "127.0.0.1:19092" }
$kafkaGroupId = if ($env:KAFKA_GROUP_ID) { $env:KAFKA_GROUP_ID.Trim() } else { "fetcher-go-workers" }
$kafkaPyGroupId = if ($env:KAFKA_PY_GROUP_ID) { $env:KAFKA_PY_GROUP_ID.Trim() } else { "python-core-ingestor" }
$fetcherDir = Join-Path $root "services\fetcher-go"
$fetcherBin = if ($isUnix) { Join-Path $fetcherDir "bin/fetcher" } else { Join-Path $fetcherDir "bin\fetcher.exe" }

if ($fetchBackend -notin @("python", "go_http", "go_kafka")) {
    throw "Invalid FETCH_BACKEND='$fetchBackend'. Expected: python, go_http, or go_kafka."
}

if ($fetchBackend -in @("go_http", "go_kafka")) {
    if (-not (Test-Path $fetcherBin)) {
        throw "FETCH_BACKEND=$fetchBackend requires Go binary at $fetcherBin. Build it via: cd services\fetcher-go; go build -o bin\fetcher.exe .\cmd\fetcher"
    }
    if ($fetchBackend -eq "go_kafka") {
        $firstBroker = ($kafkaBrokers -split ",")[0].Trim()
        $parts = $firstBroker -split ":"
        $bHost = $parts[0]
        $bPort = if ($parts.Length -ge 2) { [int]$parts[1] } else { 19092 }
        $tcpOk = $false
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $ar = $client.BeginConnect($bHost, $bPort, $null, $null)
            if ($ar.AsyncWaitHandle.WaitOne(2000, $false) -and $client.Connected) {
                $client.EndConnect($ar)
                $tcpOk = $true
            }
            $client.Close()
        } catch {
            $tcpOk = $false
        }
        if (-not $tcpOk) {
            throw "FETCH_BACKEND=go_kafka requires Redpanda/Kafka reachable at $firstBroker. Start it via: docker compose --profile events up -d"
        }
    }

    Write-Host "0/3 Starting Go Fetcher Worker ($fetchBackend) on $goFetcherUrl ..." -ForegroundColor Cyan
    $prevFetchBackend = $env:FETCH_BACKEND
    $prevKafkaBrokers = $env:KAFKA_BROKERS
    $prevKafkaGroup = $env:KAFKA_GROUP_ID
    try {
        $env:FETCH_BACKEND = $fetchBackend
        if ($fetchBackend -eq "go_kafka") {
            $env:KAFKA_BROKERS = $kafkaBrokers
            $env:KAFKA_GROUP_ID = $kafkaGroupId
        } else {
            Remove-Item Env:KAFKA_BROKERS -ErrorAction SilentlyContinue
        }
        if ($isUnix) {
            $goLog = Join-Path $root ".fetcher.log"
            $goProc = Start-Process -FilePath $fetcherBin -WorkingDirectory $fetcherDir -RedirectStandardOutput $goLog -RedirectStandardError $goLog -PassThru
        } else {
            # Pass env vars via inherited process environment block (no fragile string quoting).
            $goProc = Start-Process -FilePath $fetcherBin -WorkingDirectory $fetcherDir -PassThru
        }
        $goProc.Id | Set-Content (Join-Path $root ".fetcher.pid")
    } finally {
        $env:FETCH_BACKEND = $prevFetchBackend
        $env:KAFKA_BROKERS = $prevKafkaBrokers
        $env:KAFKA_GROUP_ID = $prevKafkaGroup
    }

    $goReady = $false
    for ($i = 0; $i -lt 15; $i++) {
        try {
            $gh = Invoke-RestMethod -Uri "$goFetcherUrl/healthz" -TimeoutSec 2
            if ($gh.status -eq "ok") {
                $goReady = $true
                break
            }
        } catch {
            # keep waiting
        }
        Start-Sleep -Seconds 1
    }
    if (-not $goReady) {
        throw "Go Fetcher Worker did not respond on $goFetcherUrl/healthz within 15 seconds."
    }
    Write-Host "    Go Fetcher is UP!" -ForegroundColor Green
}

Write-Host "1/3 Starting FastAPI backend (FETCH_BACKEND=$fetchBackend) on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
# Disable uvicorn --reload in go_kafka mode so watcher restarts cannot spawn duplicate Kafka consumers.
$uvicornArgs = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000")
if ($fetchBackend -ne "go_kafka") {
    $uvicornArgs += "--reload"
}
$prevBeFetch = $env:FETCH_BACKEND
$prevBeGoUrl = $env:GO_FETCHER_URL
$prevBeKafka = $env:KAFKA_BROKERS
$prevBePyGroup = $env:KAFKA_PY_GROUP_ID
try {
    $env:FETCH_BACKEND = $fetchBackend
    $env:GO_FETCHER_URL = $goFetcherUrl
    if ($fetchBackend -eq "go_kafka") {
        $env:KAFKA_BROKERS = $kafkaBrokers
        $env:KAFKA_PY_GROUP_ID = $kafkaPyGroupId
    } else {
        Remove-Item Env:KAFKA_BROKERS -ErrorAction SilentlyContinue
    }
    if ($isUnix) {
        $beLog = Join-Path $root ".backend.log"
        $feLog = Join-Path $root ".frontend.log"
        $beProc = Start-Process -FilePath $venvPython -ArgumentList $uvicornArgs -WorkingDirectory $backendDir -RedirectStandardOutput $beLog -RedirectStandardError $beLog -PassThru
    } else {
        $beProc = Start-Process -FilePath $venvPython -ArgumentList $uvicornArgs -WorkingDirectory $backendDir -PassThru
    }
    $beProc.Id | Set-Content (Join-Path $root ".backend.pid")
} finally {
    $env:FETCH_BACKEND = $prevBeFetch
    $env:GO_FETCHER_URL = $prevBeGoUrl
    $env:KAFKA_BROKERS = $prevBeKafka
    $env:KAFKA_PY_GROUP_ID = $prevBePyGroup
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
} else {
    $feProc = Start-Process -FilePath $npmCmd -ArgumentList @("run", "dev") -WorkingDirectory $frontendDir -PassThru
}
$feProc.Id | Set-Content (Join-Path $root ".frontend.pid")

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
Write-Host "RoleSignal is running! Use ./stop.sh (macOS/Linux) or .\stop.ps1 (Windows) to stop." -ForegroundColor Yellow
