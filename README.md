<div align="center">

# agent-local-proxy

**面向本地 AI Agent（Codex + Google Antigravity IDE）的零依赖分流回环代理与实时状态看板（Windows）**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B%20(Zero%20Deps)-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows)](https://github.com/Euclid-Jie/agent-local-proxy)

**简体中文** | [English](README_EN.md)

</div>

---

**agent-local-proxy**（原 `codex-local-proxy`）让本机的 **Codex CLI**、**Codex Desktop App** 与 **Google Antigravity IDE** 通过本地回环代理出网，**不开启 Windows 系统代理、不设置全局环境变量、不污染其他软件**，并附带 `http://127.0.0.1:10811/` 同端口实时状态看板。

服务的启动 / 停止 / 重启 / 实时日志推荐由 [**PyLot**](https://github.com/Euclid-Jie/PyLot)「服务」统一托管。

> 本仓库由 `codex-local-proxy` 改名并扩展而来：一个 hub 同时服务 Codex 与 Antigravity，共用同一个本地 `naive.exe` 和同一个看板。

## 架构设计

```text
                                         ┌── OpenAI 核心 API (chatgpt.com / openai.com) ──► 127.0.0.1:10812 (可选远程 SSH 隧道，低延迟)
Codex CLI / Codex Desktop App ──proxy──► 127.0.0.1:10811 (proxy_hub.py)
Antigravity IDE ───────────────proxy──► 127.0.0.1:10811
                                         └── 其它全部流量 (含 Antigravity/Google API、CDN、更新包)
                                                ──► 127.0.0.1:10813 (本机 naive.exe，不占低延迟带宽)
浏览器查看状态 ─────────────GET /──────► 127.0.0.1:10811 (同端口看板)
```

### 核心特性

- **纯 Python 3.12 标准库，零第三方依赖**（`proxy_hub.py`）：
  - **Windows Job Object 进程树托管**（`KILL_ON_JOB_CLOSE`）：在同一 Job Object 内统一管理远程 SSH 隧道（`127.0.0.1:10812`）与本机 `naive.exe`（`127.0.0.1:10813`），停止或重启时干净释放，不留僵尸进程。
  - **OpenAI 核心域名优先走低延迟隧道**：`chatgpt.com`、`*.chatgpt.com`、`openai.com`、`*.openai.com` 优先走高质量隧道出口，大文件 CDN 走本机 `naive.exe`，互不阻塞；任一通道异常时自动回退另一通道。
  - **Antigravity / Google 流量 local-first**：默认直接走本机 `naive.exe`（`10813`），不额外占用远程低延迟隧道带宽；本机通道异常时由远程隧道自动兜底。
  - **同端口代理 + 进程级识别看板**（`127.0.0.1:10811`）：基于 Win32 TCP 表与进程父子链（带 PID 缓存与 `TCP_NODELAY`），自动识别每条连接来自 **Codex CLI**、**Codex Desktop App**、**Antigravity IDE**（`Antigravity.exe` / `language_server.exe` / desktop helper）、**Antigravity CLI (`agy`)** 还是其他进程。
  - **持续自检与无消耗双探针**：定期核查系统代理关闭状态、全局环境变量隔离、`config.toml` 子进程代理剥离、跨机 `auth.json` 防撞指纹（不读明文）以及 Codex / Antigravity 启动模式，并支持一键双探针测上游连通（`auth.openai.com` 与 `daily-cloudcode-pa.googleapis.com`，不消耗模型额度）。

---

## 目录结构

| 文件 | 说明 |
|------|------|
| `proxy_hub.py` | 主入口（推荐由 PyLot「服务」托管），管理 `naive.exe` + SSH 隧道 + 分流转发 + 本地看板 |
| `dashboard.html` | 本地状态看板页面（访问 `http://127.0.0.1:10811/`） |
| `naive.exe` | NaiveProxy Windows 客户端（不入库，需自行下载放入本目录） |
| `naive.json` | 本机 NaiveProxy 节点配置，监听 `http://127.0.0.1:10813`（含凭据，不入库，建议设置仅当前用户与 SYSTEM 可读的 ACL） |
| `bin/codex.ps1`, `bin/codex.cmd`, `bin/codex` | Codex CLI 代理包装（置于用户 `PATH` 首位），仅对当次进程注入代理变量，不泄漏到外层终端 |
| `launch-codex-app.vbs` / `launch-codex-app.ps1` | Codex Desktop App 代理启动器，带 `--proxy-server` 与进程级环境变量拉起应用（快捷方式 `Codex (Proxy).lnk` 指向这里） |
| `launch-antigravity.vbs` / `launch-antigravity.ps1` | Antigravity IDE 代理启动器：检查 `10811`、若检测到直连旧实例则询问重启，再带 `--proxy-server=http://127.0.0.1:10811` 与进程级 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY` 拉起 `Antigravity.exe`（快捷方式 `Antigravity (Proxy).lnk` 指向这里） |
| `codex.ico` | 快捷方式图标（不受 MSIX 应用升级路径变化影响） |
| `setup-shortcuts.ps1` | 生成 `Codex (Proxy)` / `Antigravity (Proxy)` 快捷方式 + 环境自检（`.lnk` 不入库，克隆后跑一次） |
| `DEPLOY_WITH_AI.md` | 给 AI 助手读的部署手册：把仓库地址丢给 AI，由它一步步带用户装完 |

---

## Antigravity 接入说明

- 本机路径：`%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe`。
- 代理注入分两层（由 `launch-antigravity.ps1` 一次性完成）：
  - **Electron / Chromium**（界面、内嵌 webview、更新器）→ 命令行 `--proxy-server=http://127.0.0.1:10811`；
  - **Go 后端 `resources\bin\language_server.exe`** → 继承 `Antigravity.exe` 的进程环境变量 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY`。
  - 不加 `<-loopback>`：界面需要直连 `127.0.0.1:<port>` 的本地 language server。
- 涉及域名：`daily-cloudcode-pa.googleapis.com`、`cloudcode-pa.googleapis.com`、`generativelanguage.googleapis.com`、`aicode.googleapis.com`、`jetski-webchannel.googleapis.com`、`www.googleapis.com`、`accounts.google.com`、`play.googleapis.com`、`www.gstatic.com`、`storage.googleapis.com`、自动更新与 `antigravity.google` —— 全部走本机 `naive.exe`（`10813`）。
- **子进程环境注意点**：注入给 language server 的代理环境变量也可能被其拉起的子进程继承；若发现 Agent 执行的本地数据库或内网脚本走了代理，需在对应执行环境做代理变量清理。
- **Antigravity CLI (`agy`)**：hub 已预留 `antigravity_cli` 归类与看板卡片，后续本机安装 `agy.exe` 后可直接补 `bin/agy*` 包装。
- **账号说明**：Google OAuth 的 `refresh_token` 不像 Codex 那样一次性轮换，多机共用同一账号不会互踢（共享配额）；若 OAuth 登录跳转至系统浏览器，浏览器不走 `10811`。

---

## 快速开始

> **不想自己按步骤配置？** 把仓库地址 + [`DEPLOY_WITH_AI.md`](DEPLOY_WITH_AI.md) 一起发给你用的 AI，它会按这份面向 AI 的部署手册一步步引导你（含环境勘查、报错处置、验收清单）。

### 1. 准备上游代理客户端与配置（不入库）

本仓库仅包含代理枢纽与看板代码，**不包含** NaiveProxy 二进制与任何节点凭据，请自行准备：

1. 下载 [NaiveProxy](https://github.com/klzgrad/naiveproxy) Windows 客户端 `naive.exe`，放到项目根目录。
2. 在项目根目录创建 `naive.json`（请勿提交到 Git）：

```json
{
  "listen": "http://127.0.0.1:10813",
  "proxy": "https://<user>:<pass>@<server-host>:<port>",
  "log": ""
}
```

> 若仅使用本机 `naive.exe` 单通道（未配置可选的远程 SSH 隧道），`proxy_hub.py` 会在隧道不可用时自动回退到本机通道正常运行。
>
> 快速通道（`127.0.0.1:10812`，通过 SSH 本地转发把 OpenAI 核心域名送到**另一台**机器上的代理）是**完全可选**的：默认关闭，全部流量走本机 `naive.exe`。自己有第二台代理机时才需要：在 ssh config 里配好对应的 Host，然后设环境变量 `AGENT_LOCAL_PROXY_FAST_SSH_HOST=<ssh 主机别名>`（远端端口默认 10811，可用 `AGENT_LOCAL_PROXY_FAST_SSH_REMOTE_PORT` 改；`AGENT_LOCAL_PROXY_FAST_LANE=off` 可强制关掉）。未配置时启动日志只有一行 `[fast-lane] disabled (...)`，看板顶栏显示「未启用 (原因)」。

### 2. 启动代理服务（推荐通过 PyLot 托管）

进入 [**PyLot**](https://github.com/Euclid-Jie/PyLot) → **服务** → 新增 / 编辑服务（也可直接运行 `python proxy_hub.py`）：

| 字段 | 推荐配置 |
|------|----------|
| 名称 | `agent-local-proxy` |
| 启动命令 | `python proxy_hub.py`（或使用 Python 3.12 绝对路径） |
| 工作目录 | 本地 `agent-local-proxy` 路径 |
| 端口 | `10811`（协议选 `http`） |
| 跟随 PyLot 启动 | 建议开启 |

启动后在浏览器打开 **`http://127.0.0.1:10811/`** 即可实时确认：
1. NaiveProxy 与上游链路健康状态（含 OpenAI / Antigravity 双探针）；
2. **Codex CLI / Codex Desktop App / Antigravity IDE / agy CLI** 是否均已通过代理连入；
3. 系统代理 / 全局变量 / 子进程防串代理 / 多机账号隔离 / Antigravity 启动模式五项自检状态。

> 若代理服务未启动，包装脚本与启动器会直接给出明确提示，不会绕过管理器私自拉起隐蔽后台进程。

### 3. 生成代理快捷方式（新克隆必做）

快捷方式 `.lnk` **不入库**，克隆后需要自己生成一次，否则开始菜单/桌面找不到 **`Codex (Proxy)`**：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1          # 开始菜单
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1 -Desktop # 同时放桌面
```

脚本会创建 `Codex (Proxy)`（→ `wscript.exe launch-codex-app.vbs`，图标 `codex.ico`）和 `Antigravity (Proxy)`（→ `wscript.exe launch-antigravity.vbs`），并顺带自检：Codex Desktop App 是否安装、`bin/` 是否在用户 `PATH` 首位、有无全局代理变量、`10811` 是否在监听、`naive.exe` / `naive.json` 是否就位。加 `-DryRun` 只看不改。

> 也可以手建：快捷方式 → 目标 `C:\Windows\System32\wscript.exe`，参数 `"<仓库路径>\launch-codex-app.vbs"`，起始位置 = 仓库根目录，图标 `<仓库路径>\codex.ico`。

### 4. 日常使用

- **Codex CLI**：将 `bin/` 加入用户 `PATH` 首位后，在任意新开的 PowerShell / CMD / Git Bash 中直接敲 `codex ...` 即可。
- **Codex Desktop App**：通过 **`Codex (Proxy)`** 快捷方式打开；若检测到后台已有直连旧实例，会弹窗询问是否一键切到代理模式。
- **Antigravity IDE**：通过 **`Antigravity (Proxy)`** 快捷方式打开；若检测到已有直连模式的 `Antigravity.exe`，会弹窗询问是否关闭并以代理模式重启。
- **防子进程串代理**：在 `~/.codex/config.toml` 配置 `[shell_environment_policy] exclude`，确保 Codex 调起的 bash / PowerShell / Python / 内网数据库等子进程一律直连。

### 5. 排错

| 现象 | 处理 |
|------|------|
| 开始菜单 / 桌面没有 `Codex (Proxy)` | `.lnk` 不入库，跑一次 `setup-shortcuts.ps1`（见上面第 3 步） |
| PyLot 日志出现 `[fast-lane] disabled (...)` | 正常。可选快速通道未配置（需要第二台代理机才用），全部流量走本机 naive | 什么都不做 |
| （旧版）日志每 3 秒刷 `ssh: Could not resolve hostname ...` | 旧代码写死了 ssh 别名 | `git pull` 更新后重启服务，或临时设 `AGENT_LOCAL_PROXY_FAST_LANE=off` |
| 双击 `Codex (Proxy)` 弹「10811 未运行」 | 先在 PyLot 启动 `agent-local-proxy` 服务，再看 `http://127.0.0.1:10811/` |
| 启动器报 `alias not found ... chatgpt-desktop.exe` | 未安装 MSIX 版 Codex Desktop App（`OpenAI.Codex`） |
| 终端敲 `codex` 没走代理 | `bin/` 未在用户 `PATH` 首位，或当前终端是设置前就开的（重开一个） |

---

## 多机部署时的 Codex 账号隔离提醒

若同时在远程主机与本机运行 Codex，请务必在本机独立执行 `codex login --device-auth` 生成独立的 `~/.codex/auth.json`，**不要**直接拷贝远程主机的 `auth.json` 共用。双端共享同一条 `refresh_token` 链在刷新时会互相踢掉（`refresh_token_reused`）。本地看板内置指纹核对以辅助防撞。

---

## License

[MIT](LICENSE) © 2026 WeiJie Ou
