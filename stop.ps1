$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

foreach ($pidFile in @(".backend.pid", ".frontend.pid")) {
    $path = Join-Path $root $pidFile
    if (Test-Path $path) {
        $procId = Get-Content $path -Raw
        if ($procId -match '^\d+$') {
            Stop-Process -Id ([int]$procId) -Force
        }
        Remove-Item $path -Force
    }
}

foreach ($port in @(8000, 5173)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen
    foreach ($c in $conns) {
        Stop-Process -Id $c.OwningProcess -Force
    }
}
Write-Host "Stopped Job Applier servers on ports 8000 and 5173." -ForegroundColor Green
