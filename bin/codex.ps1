# Proxy wrapper for Codex CLI (PowerShell).
# Scopes HTTP_PROXY/HTTPS_PROXY strictly to this codex invocation; parent shell stays clean.
# Proxy lifecycle (127.0.0.1:10811) is managed by PyLot; this wrapper never starts naive.exe.
$proxyHost = '127.0.0.1'
$proxyPort = 10811
$proxyUrl  = "http://${proxyHost}:${proxyPort}"
$realCodex = Join-Path $env:APPDATA 'npm\codex.ps1'

$isOfflineMeta = ($args.Count -eq 1) -and ($args[0] -in @('--version', '-V', '--help', '-h'))

if (-not $isOfflineMeta) {
    $portUp = $false
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $tcp.BeginConnect($proxyHost, $proxyPort, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(200, $false) -and $tcp.Connected) {
            $tcp.EndConnect($iar)
            $portUp = $true
        }
    } catch {} finally {
        $tcp.Close()
    }

    if (-not $portUp) {
        [Console]::Error.WriteLine("[agent-local-proxy] 127.0.0.1:10811 is not listening. Please start 'agent-local-proxy' in PyLot Services first.")
        exit 1
    }
}

$prevHttp  = $env:HTTP_PROXY
$prevHttps = $env:HTTPS_PROXY
$prevNo    = $env:NO_PROXY
$exitCode  = 0

try {
    $env:HTTP_PROXY  = $proxyUrl
    $env:HTTPS_PROXY = $proxyUrl
    $env:NO_PROXY    = '127.0.0.1,localhost,::1'
    & $realCodex @args
    $exitCode = $LASTEXITCODE
} finally {
    if ($null -eq $prevHttp)  { Remove-Item Env:HTTP_PROXY  -ErrorAction SilentlyContinue } else { $env:HTTP_PROXY  = $prevHttp }
    if ($null -eq $prevHttps) { Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue } else { $env:HTTPS_PROXY = $prevHttps }
    if ($null -eq $prevNo)    { Remove-Item Env:NO_PROXY    -ErrorAction SilentlyContinue } else { $env:NO_PROXY    = $prevNo }
}

exit $exitCode
