<div align="center">

# agent-local-proxy

**Zero-Dependency Split-Route Loopback Proxy & Live Dashboard for Local AI Agents on Windows**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B%20(Zero%20Deps)-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows)](https://github.com/Euclid-Jie/agent-local-proxy)

[简体中文](README.md) | **English**

</div>

---

**agent-local-proxy** (formerly `codex-local-proxy`) routes local AI coding agents (currently shipped with **Codex CLI** and **Codex Desktop App** wrappers) through a scoped loopback proxy on Windows—**without enabling Windows system proxy, without setting global environment variables, and without leaking proxy settings into child shell commands**. It also serves a live status dashboard on the same port (`http://127.0.0.1:10811/`).

Pairs cleanly with [**PyLot**](https://github.com/Euclid-Jie/PyLot) Services for one-click start/stop, restart, and live logs.

## Architecture

```text
                                                        ┌── Core APIs (chatgpt.com / openai.com) ─► 127.0.0.1:10812 (optional low-latency SSH tunnel)
AI Agent CLI / Desktop App ──HTTPS_PROXY──► 127.0.0.1:10811 (proxy_hub.py)
                                                        └── Heavy CDNs (oaistatic / github, etc.) ─► 127.0.0.1:10813 (local naive.exe)
Browser Dashboard ──────────GET /──────────► 127.0.0.1:10811 (same-port UI)
```

### Key Highlights

- **Pure Python 3.12 stdlib, zero third-party dependencies** (`proxy_hub.py`).
- **Clean Windows Job Object lifecycle** (`KILL_ON_JOB_CLOSE`): Supervises both the optional SSH tunnel (`127.0.0.1:10812`) and local `naive.exe` (`127.0.0.1:10813`) inside a single Job Object—no orphan processes on exit or restart.
- **Domain split-routing with automatic failover**: Low-latency API traffic takes the priority tunnel while large CDN downloads offload to local `naive.exe`; automatically fails over if either channel drops.
- **Process-aware live dashboard** (`127.0.0.1:10811`): Inspects the Win32 TCP table and process ancestry (with PID caching and `TCP_NODELAY`) to label every connection by client (**CLI**, **Desktop App**, or other).
- **Built-in isolation checks & non-billable probe**: Continuously verifies system proxy is off, global env vars are clean, child process env stripping is active, and multi-host auth token fingerprints do not collide.

---

## Repository Layout

| File | Purpose |
|------|---------|
| `proxy_hub.py` | Main daemon (dual-channel supervisor + split-route proxy + dashboard HTTP server) |
| `dashboard.html` | Live status UI served at `http://127.0.0.1:10811/` |
| `naive.exe` | Local NaiveProxy Windows binary *(bring your own, ignored by git)* |
| `naive.json` | Local NaiveProxy upstream config *(bring your own, ignored by git)* |
| `bin/codex.ps1`, `bin/codex.cmd`, `bin/codex` | Process-scoped CLI wrappers placed ahead of the real binary in `PATH` |
| `launch-codex-app.vbs` / `launch-codex-app.ps1` | Scoped Desktop App launcher passing `--proxy-server` and process-only env vars |
| `codex.ico` | Shortcut icon unaffected by MSIX package version updates |
| `setup-shortcuts.ps1` | Creates the `Codex (Proxy)` / `Antigravity (Proxy)` shortcuts + runs env checks (`.lnk` files are not tracked; run once per clone) |
| `DEPLOY_WITH_AI.md` | AI-facing deployment playbook (Chinese): hand the repo URL to your AI assistant and it walks you through the install |

---

## Quick Start

> **Prefer not to do it by hand?** Hand the repo URL plus [`DEPLOY_WITH_AI.md`](DEPLOY_WITH_AI.md) to your AI assistant — it is written for the AI to follow step by step (environment probe, error table, acceptance checklist).

### 1. Provide Local Upstream Binary & Config (Not Tracked in Git)

1. Place the Windows **`naive.exe`** binary from [NaiveProxy](https://github.com/klzgrad/naiveproxy) in the repository root.
2. Create **`naive.json`** in the repository root (keep file ACL restricted to your user + SYSTEM):

```json
{
  "listen": "http://127.0.0.1:10813",
  "proxy": "https://<user>:<pass>@<server-host>:<port>",
  "log": ""
}
```

> If you only run local `naive.exe` without an external SSH tunnel, `proxy_hub.py` automatically falls back to the local channel.
>
> The fast lane (`127.0.0.1:10812`, an SSH local-forward that sends core OpenAI hosts to a proxy on **another** machine) is **entirely optional** and off by default — all traffic goes through local `naive.exe`. If you do have a second proxy host: add its ssh config entry, then set `AGENT_LOCAL_PROXY_FAST_SSH_HOST=<ssh host alias>` (remote port defaults to 10811, override with `AGENT_LOCAL_PROXY_FAST_SSH_REMOTE_PORT`; `AGENT_LOCAL_PROXY_FAST_LANE=off` forces it off). When unconfigured the startup log shows a single `[fast-lane] disabled (...)` line and the dashboard header reads `未启用 (reason)`.

### 2. Run the Proxy Hub

Run directly with `python proxy_hub.py`, or register it as a managed Service in [**PyLot**](https://github.com/Euclid-Jie/PyLot) on port `10811` (`http`).

Open **`http://127.0.0.1:10811/`** to monitor upstream health, per-client traffic, and isolation checks in real time.

### 3. Generate the Proxy Shortcuts (fresh clone)

The `.lnk` files are **not tracked in git**, so a fresh clone has no **`Codex (Proxy)`** shortcut in the Start Menu / Desktop:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1          # Start Menu
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1 -Desktop # Start Menu + Desktop
```

It creates `Codex (Proxy)` (→ `wscript.exe launch-codex-app.vbs`, icon `codex.ico`) and `Antigravity (Proxy)` (→ `wscript.exe launch-antigravity.vbs`), then checks the Codex Desktop App install, `bin/` being first on user `PATH`, global proxy env vars, port `10811`, and `naive.exe` / `naive.json`. Add `-DryRun` to preview.

> Manual equivalent: shortcut target `C:\Windows\System32\wscript.exe`, arguments `"<repo>\launch-codex-app.vbs"`, working dir = repo root, icon `<repo>\codex.ico`.

### 4. Launch Clients

- **CLI**: Prepend `bin/` to your user `PATH` and run `codex ...` from any PowerShell, CMD, or Git Bash window.
- **Desktop App**: Launch via a shortcut pointing to `launch-codex-app.vbs`.
- **Prevent child process proxy leaks**: Configure `[shell_environment_policy] exclude` in `~/.codex/config.toml` so subprocesses (bash, PowerShell, Python, local DB clients) stay direct.

### 5. Troubleshooting

| Symptom | Fix |
|---------|-----|
| No `Codex (Proxy)` in Start Menu / Desktop | `.lnk` files aren't tracked — run `setup-shortcuts.ps1` (step 3) |
| Log shows `[fast-lane] disabled (...)` | Normal — the optional second-machine lane is unconfigured; everything goes through local naive | Nothing to do |
| (older builds) `ssh: Could not resolve hostname ...` every 3s | Old code hardcoded an ssh alias | `git pull` and restart, or set `AGENT_LOCAL_PROXY_FAST_LANE=off` |
| `Codex (Proxy)` says `10811` is not running | Start the `agent-local-proxy` service in PyLot first, then check `http://127.0.0.1:10811/` |
| `alias not found ... chatgpt-desktop.exe` | Codex Desktop App (MSIX `OpenAI.Codex`) is not installed |
| `codex` in a terminal doesn't use the proxy | `bin/` isn't first in user `PATH`, or the terminal predates the PATH change (open a new one) |

---

## Multi-Host Auth Isolation Note

When using Codex on both a remote server and a local Windows machine, run `codex login --device-auth` independently on each machine rather than copying `~/.codex/auth.json`. Sharing the same `refresh_token` chain across hosts causes token revocation (`refresh_token_reused`).

## License

[MIT](LICENSE) © 2026 WeiJie Ou
