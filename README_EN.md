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

---

## Quick Start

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

### 2. Run the Proxy Hub

Run directly with `python proxy_hub.py`, or register it as a managed Service in [**PyLot**](https://github.com/Euclid-Jie/PyLot) on port `10811` (`http`).

Open **`http://127.0.0.1:10811/`** to monitor upstream health, per-client traffic, and isolation checks in real time.

### 3. Launch Clients

- **CLI**: Prepend `bin/` to your user `PATH` and run `codex ...` from any PowerShell, CMD, or Git Bash window.
- **Desktop App**: Launch via a shortcut pointing to `launch-codex-app.vbs`.
- **Prevent child process proxy leaks**: Configure `[shell_environment_policy] exclude` in `~/.codex/config.toml` so subprocesses (bash, PowerShell, Python, local DB clients) stay direct.

---

## Multi-Host Auth Isolation Note

When using Codex on both a remote server and a local Windows machine, run `codex login --device-auth` independently on each machine rather than copying `~/.codex/auth.json`. Sharing the same `refresh_token` chain across hosts causes token revocation (`refresh_token_reused`).

## License

[MIT](LICENSE) © 2026 WeiJie Ou
