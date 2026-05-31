$ErrorActionPreference = 'Stop'

$CometExe = if ($env:COMET_EXE) { $env:COMET_EXE } else { Join-Path $env:LOCALAPPDATA 'Perplexity\Comet\Application\comet.exe' }
$UserData = if ($env:COMET_USER_DATA_DIR) { $env:COMET_USER_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'Perplexity\Comet\User Data' }
$Port = if ($env:COMET_CDP_PORT) { [int]$env:COMET_CDP_PORT } else { 9222 }

if (-not (Test-Path $CometExe)) {
  throw "Comet executable not found: $CometExe"
}
if (-not (Test-Path $UserData)) {
  throw "Comet user data directory not found: $UserData"
}

$running = Get-CimInstance Win32_Process -Filter "name = 'comet.exe'" -ErrorAction SilentlyContinue
if ($running) {
  Write-Host "Comet is already running. Remote debugging flags only take effect on browser startup."
  Write-Host "Close Comet completely, then run this script again."
  Write-Host "Tip: use task manager or: Stop-Process -Name comet -Force"
  exit 2
}

$args = @(
  "--remote-debugging-address=127.0.0.1",
  "--remote-debugging-port=$Port",
  "--remote-allow-origins=*",
  "--user-data-dir=$UserData"
)

Start-Process -FilePath $CometExe -ArgumentList $args
Start-Sleep -Seconds 2

try {
  $version = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/version" -TimeoutSec 5
  Write-Host "Comet CDP ready: http://127.0.0.1:$Port"
  Write-Host "Browser: $($version.Browser)"
  Write-Host "WebSocket: $($version.webSocketDebuggerUrl)"
} catch {
  Write-Host "Comet launched, but CDP endpoint did not answer yet: http://127.0.0.1:$Port/json/version"
  Write-Host $_.Exception.Message
  exit 1
}
