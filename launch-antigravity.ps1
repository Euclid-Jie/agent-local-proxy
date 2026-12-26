# Launches Antigravity IDE with process-scoped loopback proxy only.
# Proxy lifecycle is managed exclusively by PyLot; this launcher never spawns naive.exe on its own.
# Chromium UI/webviews honor --proxy-server; the Go language_server.exe child inherits
# HTTP_PROXY/HTTPS_PROXY from this process (verified: dist/languageServer.js spawns it
# with { ...process.env, ...loginShellEnv }). Loopback stays direct (no <-loopback>):
# the UI talks to the local language server on 127.0.0.1:<port>.
$ErrorActionPreference = 'Stop'

$proxyHost = '127.0.0.1'
$proxyPort = 10811
$proxyUrl  = "http://${proxyHost}:${proxyPort}"
$appExe    = Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'

function Test-LoopbackPort {
    param([string]$HostAddr, [int]$Port, [int]$TimeoutMs = 200)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostAddr, $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false) -and $client.Connected) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Stop-AntigravityProcesses {
    # Kill every process whose image lives in the Antigravity install dir
    # (Antigravity.exe main/renderers, language_server.exe, desktop helpers).
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -and ($_.ExecutablePath -match '\\Programs\\antigravity\\')
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

# 1. Verify the PyLot-managed proxy hub is listening on 127.0.0.1:10811
if (-not (Test-LoopbackPort -HostAddr $proxyHost -Port $proxyPort)) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        "本地 Antigravity 代理（127.0.0.1:10811）尚未运行。`n`n请先在 PyLot「服务」中启动 agent-local-proxy，再重新打开 Antigravity (Proxy)。",
        "Antigravity (Proxy)",
        [System.Windows.MessageBoxButton]::OK,
        [System.Windows.MessageBoxImage]::Warning
    ) | Out-Null
    exit 1
}

# 2. Check if an unproxied Antigravity IDE instance is already running
$existing = Get-CimInstance Win32_Process -Filter "Name = 'Antigravity.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and ($_.CommandLine -notmatch '--type=|--import=|main\.mjs') }

if ($existing) {
    $hasProxy = $existing | Where-Object { $_.CommandLine -match '--proxy-server=http://127\.0\.0\.1:10811' }
    if (-not $hasProxy) {
        Add-Type -AssemblyName PresentationFramework
        $choice = [System.Windows.MessageBox]::Show(
            "检测到 Antigravity 已在后台以【直连模式】运行。`n`n点击「是」将关闭旧实例并用代理模式重启；点击「否」取消。",
            "Antigravity (Proxy)",
            [System.Windows.MessageBoxButton]::YesNo,
            [System.Windows.MessageBoxImage]::Question
        )
        if ($choice -ne [System.Windows.MessageBoxResult]::Yes) {
            exit 0
        }
        Stop-AntigravityProcesses
        Start-Sleep -Milliseconds 800
    }
} else {
    # No main process running: clear any stale orphan language_server/helpers from a direct session
    Stop-AntigravityProcesses
}

if (-not (Test-Path $appExe)) {
    throw "Antigravity executable not found at $appExe"
}

# 3. Inject proxy env ONLY into this launcher process
#    (inherited by Antigravity.exe and its Go language_server.exe child)
$env:HTTP_PROXY  = $proxyUrl
$env:HTTPS_PROXY = $proxyUrl
$env:NO_PROXY    = '127.0.0.1,localhost,::1'

Start-Process -FilePath $appExe -ArgumentList @("--proxy-server=$proxyUrl")
