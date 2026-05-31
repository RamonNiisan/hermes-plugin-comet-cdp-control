param(
  [string]$ListenAddress = "127.0.0.1",
  [int]$ListenPort = 9223,
  [string]$TargetAddress = "127.0.0.1",
  [int]$TargetPort = 9222
)

$ErrorActionPreference = 'Stop'
$logDir = Join-Path $env:USERPROFILE ".hermes"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir "comet-cdp-wsl-proxy.log"
function Log($m) { "$(Get-Date -Format o) $m" | Out-File -FilePath $log -Append -Encoding utf8 }

$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($ListenAddress), $ListenPort)
$listener.Server.SetSocketOption([System.Net.Sockets.SocketOptionLevel]::Socket, [System.Net.Sockets.SocketOptionName]::ReuseAddress, $true)
$listener.Start()
Log "listening $ListenAddress`:$ListenPort -> $TargetAddress`:$TargetPort"

while ($true) {
  $client = $listener.AcceptTcpClient()
  [System.Threading.Tasks.Task]::Run([Action]{
    $upstream = $null
    try {
      $upstream = [System.Net.Sockets.TcpClient]::new()
      $upstream.Connect($TargetAddress, $TargetPort)
      $cs = $client.GetStream()
      $us = $upstream.GetStream()
      $t1 = $cs.CopyToAsync($us)
      $t2 = $us.CopyToAsync($cs)
      [System.Threading.Tasks.Task]::WaitAny(@($t1, $t2)) | Out-Null
    } catch {
      Log "connection error: $($_.Exception.Message)"
    } finally {
      try { if ($upstream) { $upstream.Close() } } catch {}
      try { $client.Close() } catch {}
    }
  }) | Out-Null
}
