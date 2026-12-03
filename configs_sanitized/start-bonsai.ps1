# Ternary Bonsai 2.5 27B (PQ2_0 + Vision + MTP + Dynamic Uncensored LoRA Standby)
# Unified startup script for RTX 5070 Ti (16GB sm_120).
param(
  [ValidateSet('Q4', 'Q8', 'DFlash2')]
  [string]$KvMode = 'Q8',
  [int]$Port = 8080,
  [int]$BridgePort = 8081,
  [int]$GatewayPort = 8079,
  [switch]$VisionOnCpu,
  [switch]$NoVision,
  [switch]$NoBridge,
  [switch]$NoGateway,
  [switch]$NoUncensoredLora,
  [string]$ModelPath = '',
  [int]$Concurrency = 0,
  [int]$MaxContext = 0,
  [string]$KvDtype = '',
  [string]$Spec = '',
  [int]$DraftTokens = 0,
  # Pinned host RAM for parked conversations (Task Manager shows it as shared GPU memory; it can
  # never be paged out). Owner's choice 2026-11-15: auto = take what is free when the model loads
  # but leave 6 GiB of RAM free, capped at 12 GiB (with the GPU pool, enough for four 192K
  # conversations at ~3.3 GiB each). A number (e.g. 8192) still sets a fixed size.
  [string]$HostCacheMiB = 'auto',
  [int]$HostCacheReserveMiB = 6144,
  [int]$HostCacheMaxMiB = 12288,
  [int]$HeadroomMiB = 1024,
  [int]$ThinkingBudget = 32768,
  [int]$SleepIdleSeconds = 300,
  # Idle this long: unload the model entirely, releasing the pinned host cache (up to 12 GiB RAM) too;
  # the next request loads it again (about 8 s).
  # Owner 2026-11-30: unload after 15 minutes without a call (was 1200 = 20 min).
  [int]$UnloadIdleSeconds = 900,
  [switch]$Background,
  [string[]]$Extra = @()
)
$ErrorActionPreference = 'Stop'
$root = 'C:\llm\ninfer-bonsai'
$exe = Get-ChildItem "$root\bin" -Recurse -Filter 'ninfer-serve.exe' | Select-Object -First 1 -ExpandProperty FullName
if (-not $exe) { throw "ninfer-serve.exe not found under $root\bin" }

if (-not $ModelPath) {
  $candidate1 = "$root\models\Ternary-Bonsai-2.5-27B-PQ2_0-ninfer-v3.ninfer"
  if (Test-Path $candidate1) { $ModelPath = $candidate1 }
  else {
    $ModelPath = Get-ChildItem "$root\models" -Filter '*.ninfer' | Select-Object -First 1 -ExpandProperty FullName
  }
}
if (-not (Test-Path $ModelPath)) { throw "Model file not found: $ModelPath" }

$loadLora = (-not $NoUncensoredLora)
$loraPath = "$root\models\Ternary-Bonsai-2.5-27B-Uncensored-LoRA.gguf"
if ($loadLora -and -not (Test-Path $loraPath)) { $loadLora = $false }

New-Item -ItemType Directory -Force "$root\logs" | Out-Null

# Resolve mode presets (can be overridden by explicit parameters)
$kvCap = 'auto'
switch ($KvMode.ToUpper()) {
  'Q4' {
    if (-not $KvDtype) { $KvDtype = 'rk4v4' }
    # auto sized the pool to 247,552 tokens on 11-15 (more than 196,608) and keeps 1 GiB free
    # for DemoRemote; an explicit 196608 left no guaranteed headroom.
    $kvCap = 'auto'
    if ($MaxContext -le 0) { $MaxContext = 196608 }
    if ($Concurrency -le 0) { $Concurrency = 4 }
    if (-not $Spec) { $Spec = 'mtp' }
    if ($DraftTokens -le 0) { $DraftTokens = 3 }
  }
  'Q8' {
    if (-not $KvDtype) { $KvDtype = 'rk8v4' }
    $kvCap = 'auto'
    if ($MaxContext -le 0) { $MaxContext = 180224 }
    if ($Concurrency -le 0) { $Concurrency = 4 }
    if (-not $Spec) { $Spec = 'mtp' }
    if ($DraftTokens -le 0) { $DraftTokens = 3 }
  }
  'DFLASH2' {
    Write-Host "[Note] Bonsai 2.5 has no DFlash2 adapter; falling back to MTP." -ForegroundColor Yellow
    if (-not $KvDtype) { $KvDtype = 'rk4v4' }
    $kvCap = 'auto'
    if ($MaxContext -le 0) { $MaxContext = 196608 }
    if ($Concurrency -le 0) { $Concurrency = 2 }
    if (-not $Spec) { $Spec = 'mtp' }
    if ($DraftTokens -le 0) { $DraftTokens = 3 }
  }
}

$a = @(
  $ModelPath,
  '--host', '127.0.0.1',
  '--port', "$Port",
  '--model-id', 'bonsai2.5-27b',
  '--max-context', "$MaxContext",
  '--kv-dtype', $KvDtype,
  '--kv-capacity', $kvCap,
  '--gdn-state-fp16',
  '--max-concurrency', "$Concurrency",
  '--kv-lease-growth',
  '--concurrent-prefill',
  '--host-cache-mib', "$HostCacheMiB",
  '--model-suspend',
  '--sleep-idle-seconds', "$SleepIdleSeconds",
  '--unload-idle-seconds', "$UnloadIdleSeconds",
  '--reasoning-loop', 'conclude',
  '--default-thinking-budget', "$ThinkingBudget",
  '--request-log-jsonl', "$root\logs\requests.jsonl",
  '--request-log-max-mib', '64'
)
if ($kvCap -eq 'auto') {
  $a += @('--kv-headroom-mib', "$HeadroomMiB")
}
if ($HostCacheMiB -eq 'auto') {
  $a += @('--host-cache-reserve-mib', "$HostCacheReserveMiB", '--host-cache-max-mib', "$HostCacheMaxMiB")
}
if ($Spec -and $Spec -ne 'none') {
  # Note: in ninfer-serve 2026-11-13.2+, n-gram chain drafting (--ngram-draft-tokens 15) is automatically enabled when --spec is active
  $a += @('--spec', $Spec, '--draft-tokens', "$DraftTokens")
  if ($Spec -eq 'mtp') { $a += '--lm-head-draft' }
}
if (-not $NoVision) {
  if ($VisionOnCpu) {
    $a += @('--vision-cpu', '--vision-max-merged', '1280')
  } else {
    $a += @('--vision', '--vision-residency', 'overlay', '--vision-max-merged', '1280')
  }
}
if ($loadLora) {
  $a += @('--lora', $loraPath, '--lora-init-without-apply')
}
$a += $Extra

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'

# Start responses_bridge.py on 127.0.0.1:$BridgePort unless disabled or already listening
$bridgeScript = "$root\proxy\responses_bridge.py"
if (-not $NoBridge -and (Test-Path $bridgeScript)) {
  $bridgeListening = $false
  try {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $iar = $tcp.BeginConnect('127.0.0.1', $BridgePort, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(250, $false) -and $tcp.Connected) {
      $bridgeListening = $true
    }
    $tcp.Close()
  } catch {}

  if (-not $bridgeListening) {
    $bridgeArgs = @($bridgeScript, '--host', '127.0.0.1', '--port', "$BridgePort", '--upstream', "http://127.0.0.1:$Port")
    $bp = Start-Process 'python' -ArgumentList $bridgeArgs -WorkingDirectory "$root\proxy" -WindowStyle Hidden -PassThru `
          -RedirectStandardOutput "$root\logs\bridge-$stamp.out.log" -RedirectStandardError "$root\logs\bridge-$stamp.err.log"
    Write-Host "[Bridge] Started responses_bridge.py (PID $($bp.Id)) on http://127.0.0.1:$BridgePort -> http://127.0.0.1:$Port" -ForegroundColor Cyan
  } else {
    Write-Host "[Bridge] responses_bridge.py already listening on http://127.0.0.1:$BridgePort" -ForegroundColor DarkCyan
  }
}

# Start M6 Fusion & Dynamic LoRA Gateway on 127.0.0.1:$GatewayPort unless disabled or already listening
$gatewayScript = "$root\proxy\m6_fusion_gateway.py"
if (-not $NoGateway -and (Test-Path $gatewayScript)) {
  $gwListening = $false
  try {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $iar = $tcp.BeginConnect('127.0.0.1', $GatewayPort, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(250, $false) -and $tcp.Connected) {
      $gwListening = $true
    }
    $tcp.Close()
  } catch {}

  if (-not $gwListening) {
    $gwArgs = @($gatewayScript, '--host', '127.0.0.1', '--port', "$GatewayPort", '--upstream', "http://127.0.0.1:$Port", '--default-lora-scale', '1.0')
    $gp = Start-Process 'python' -ArgumentList $gwArgs -WorkingDirectory "$root\proxy" -WindowStyle Hidden -PassThru `
          -RedirectStandardOutput "$root\logs\m6-gateway-$stamp.out.log" -RedirectStandardError "$root\logs\m6-gateway-$stamp.err.log"
    Write-Host "[M6-Gateway] Started m6_fusion_gateway.py (PID $($gp.Id)) on http://127.0.0.1:$GatewayPort -> http://127.0.0.1:$Port (default LoRA=1.0, subagent overridable)" -ForegroundColor Magenta
  } else {
    Write-Host "[M6-Gateway] m6_fusion_gateway.py already listening on http://127.0.0.1:$GatewayPort" -ForegroundColor DarkMagenta
  }
}

Write-Host "[NInfer] Mode=$KvMode | Spec=$Spec (K=$DraftTokens) | KV=$KvDtype ($kvCap) | MaxContext=$MaxContext | Lanes=$Concurrency" -ForegroundColor Green
"ninfer-serve $($a -join ' ')"
if ($Background) {
  $p = Start-Process $exe -ArgumentList ($a | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) `
        -WorkingDirectory (Split-Path $exe) -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$root\logs\server-$stamp.out.log" -RedirectStandardError "$root\logs\server-$stamp.err.log"
  "started PID $($p.Id); logs in $root\logs\server-$stamp.*.log"
} else {
  & $exe @a
}
