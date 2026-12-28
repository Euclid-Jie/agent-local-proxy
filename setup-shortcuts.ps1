<#
.SYNOPSIS
    Regenerates the "Codex (Proxy)" / "Antigravity (Proxy)" shortcuts and checks the
    local environment for agent-local-proxy.

.DESCRIPTION
    The repo only ships the launcher scripts (launch-codex-app.vbs / launch-antigravity.vbs);
    the .lnk files that point at them are NOT tracked in git, so a fresh clone has no
    "Codex (Proxy)" shortcut. Run this script once after cloning to recreate them.

    Creates (for the current user only, no admin needed):
      Codex (Proxy).lnk        -> wscript.exe "<repo>\launch-codex-app.vbs"      icon: <repo>\codex.ico
      Antigravity (Proxy).lnk  -> wscript.exe "<repo>\launch-antigravity.vbs"    icon: Antigravity.exe

.PARAMETER Desktop
    Also place copies on the user Desktop (default: Start Menu Programs only).

.PARAMETER DryRun
    Print what would be created / what is wrong, change nothing.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1
#>
[CmdletBinding()]
param(
    [switch]$Desktop,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$repoRoot   = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$startMenu  = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
$desktopDir = [Environment]::GetFolderPath('Desktop')
$wscript    = Join-Path $env:SystemRoot 'System32\wscript.exe'
$codexAlias = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\chatgpt-desktop.exe'
$antigravityExe = Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'

function New-ProxyShortcut {
    param(
        [Parameter(Mandatory)][string]$LnkPath,
        [Parameter(Mandatory)][string]$VbsPath,
        [Parameter(Mandatory)][string]$IconLocation
    )
    if ($DryRun) {
        Write-Host "[dry-run] would create: $LnkPath"
        Write-Host "          target : $wscript"
        Write-Host "          args   : `"$VbsPath`""
        Write-Host "          workdir: $repoRoot"
        Write-Host "          icon   : $IconLocation"
        return
    }
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($LnkPath)
    $lnk.TargetPath       = $wscript
    $lnk.Arguments        = "`"$VbsPath`""
    $lnk.WorkingDirectory = $repoRoot
    $lnk.IconLocation     = $IconLocation
    $lnk.Description      = [System.IO.Path]::GetFileNameWithoutExtension($LnkPath)
    $lnk.Save()
    Write-Host "[ok] created $LnkPath"
}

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

# ---------------------------------------------------------------- shortcuts
$targets = @($startMenu)
if ($Desktop) { $targets += $desktopDir }

$codexVbs = Join-Path $repoRoot 'launch-codex-app.vbs'
$codexIco = Join-Path $repoRoot 'codex.ico'
if (-not (Test-Path $codexVbs)) { Write-Warning "missing $codexVbs" }
foreach ($dir in $targets) {
    New-ProxyShortcut -LnkPath (Join-Path $dir 'Codex (Proxy).lnk') -VbsPath $codexVbs -IconLocation "$codexIco,0"
}

$agyVbs = Join-Path $repoRoot 'launch-antigravity.vbs'
$agyIco = if (Test-Path $antigravityExe) { "$antigravityExe,0" } else { "$codexIco,0" }
if (Test-Path $agyVbs) {
    foreach ($dir in $targets) {
        New-ProxyShortcut -LnkPath (Join-Path $dir 'Antigravity (Proxy).lnk') -VbsPath $agyVbs -IconLocation $agyIco
    }
}

# ---------------------------------------------------------------- environment checks
Write-Host ''
Write-Host '--- environment check ---'

if (Test-Path $codexAlias) {
    Write-Host "[ok] Codex Desktop App alias found: $codexAlias"
} else {
    Write-Warning "Codex Desktop App alias NOT found: $codexAlias -- install Codex Desktop App (OpenAI.Codex MSIX) first, launch-codex-app.ps1 will refuse to start without it."
}

$binDir = Join-Path $repoRoot 'bin'
$userPath = [Environment]::GetEnvironmentVariable('PATH', 'User')
$entries = @()
if ($userPath) { $entries = $userPath -split ';' | Where-Object { $_ } }
if ($entries -contains $binDir) {
    if ($entries[0] -eq $binDir) {
        Write-Host "[ok] bin/ already first in user PATH: $binDir"
    } else {
        Write-Warning "bin/ is in user PATH but NOT first, another 'codex' may win: $binDir"
    }
} else {
    Write-Warning "bin/ is NOT in user PATH -- Codex CLI wrapper will not be used. Add this to the FRONT of user PATH:"
    Write-Host "       $binDir"
    Write-Host '       or run:'
    Write-Host "       [Environment]::SetEnvironmentVariable('PATH', '$binDir;' + [Environment]::GetEnvironmentVariable('PATH','User'), 'User')"
}

$envNames = @('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY') | Where-Object {
    [Environment]::GetEnvironmentVariable($_, 'User') -or [Environment]::GetEnvironmentVariable($_, 'Machine')
}
if ($envNames) {
    Write-Warning "global proxy env vars are set ($($envNames -join ', ')) -- agent-local-proxy assumes none are set globally."
} else {
    Write-Host '[ok] no global HTTP(S)_PROXY env var'
}

if (Test-LoopbackPort -HostAddr '127.0.0.1' -Port 10811) {
    Write-Host '[ok] proxy hub is listening on 127.0.0.1:10811 (dashboard: http://127.0.0.1:10811/)'
} else {
    Write-Warning 'proxy hub is NOT listening on 127.0.0.1:10811 -- start it first (PyLot service or: python proxy_hub.py)'
}

if (Test-Path (Join-Path $repoRoot 'naive.exe')) {
    Write-Host '[ok] naive.exe present'
} else {
    Write-Warning "naive.exe missing at repo root -- download NaiveProxy Windows client into $repoRoot"
}
if (Test-Path (Join-Path $repoRoot 'naive.json')) {
    Write-Host '[ok] naive.json present'
} else {
    Write-Warning "naive.json missing at repo root -- create it (listen http://127.0.0.1:10813 + proxy upstream)"
}

Write-Host ''
Write-Host 'Done. Search "Codex (Proxy)" in the Start Menu (or on the Desktop with -Desktop).'
