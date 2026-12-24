# Launches Codex Desktop App (OpenAI.Codex MSIX) with process-scoped loopback proxy only.
# Proxy lifecycle is managed exclusively by PyLot; this launcher never spawns naive.exe on its own.
$ErrorActionPreference = 'Stop'

$proxyHost = '127.0.0.1'
$proxyPort = 10811
$proxyUrl  = "http://${proxyHost}:${proxyPort}"
$appAlias  = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\chatgpt-desktop.exe'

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

# 1. Verify PyLot-managed NaiveProxy is listening on 127.0.0.1:10811
if (-not (Test-LoopbackPort -HostAddr $proxyHost -Port $proxyPort)) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        "本地 Codex 代理（127.0.0.1:10811）尚未运行。`n`n请先在 PyLot「服务」中启动 codex-local-proxy，再重新打开 Codex (Proxy)。",
        "Codex (Proxy)",
        [System.Windows.MessageBoxButton]::OK,
        [System.Windows.MessageBoxImage]::Warning
    ) | Out-Null
    exit 1
}

# 2. Check if an unproxied Codex Desktop App instance is already running, or stale orphan app-server-daemon
$existing = Get-CimInstance Win32_Process -Filter "Name = 'ChatGPT.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and ($_.CommandLine -notmatch '--type=') }

if ($existing) {
    $hasProxy = $existing | Where-Object { $_.CommandLine -match '--proxy-server=http://127\.0\.0\.1:10811' }
    if (-not $hasProxy) {
        Add-Type -AssemblyName PresentationFramework
        $choice = [System.Windows.MessageBox]::Show(
            "检测到 Codex Desktop App 已在后台以【直连模式】运行。`n`n点击「是」将关闭旧实例并用代理模式重启；点击「否」取消。",
            "Codex (Proxy)",
            [System.Windows.MessageBoxButton]::YesNo,
            [System.Windows.MessageBoxImage]::Question
        )
        if ($choice -ne [System.Windows.MessageBoxResult]::Yes) {
            exit 0
        }
        Get-Process -Name 'ChatGPT' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Get-CimInstance Win32_Process -Filter "Name = 'codex.exe'" -ErrorAction SilentlyContinue | Where-Object {
            $_.ExecutablePath -and ($_.ExecutablePath -match 'app-server-daemon')
        } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 800
    }
} else {
    # No ChatGPT.exe running: clear any stale orphan app-server-daemon left from an earlier direct session
    Get-CimInstance Win32_Process -Filter "Name = 'codex.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -and ($_.ExecutablePath -match 'app-server-daemon')
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path $appAlias)) {
    throw "Codex Desktop App alias not found at $appAlias"
}

# 3. Inject proxy env ONLY into this launcher process (inherited by Codex Desktop App & its embedded codex backend)
$env:HTTP_PROXY  = $proxyUrl
$env:HTTPS_PROXY = $proxyUrl
$env:NO_PROXY    = '127.0.0.1,localhost,::1'

Start-Process -FilePath $appAlias -ArgumentList @(
    "--proxy-server=$proxyUrl",
    '--proxy-bypass-list=<-loopback>;*.gvt1.com;update.googleapis.com;safebrowsing.googleapis.com;clients2.googleusercontent.com',
    '--disable-component-update'
)
