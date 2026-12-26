<div align="center">

# agent-local-proxy

**面向本地 AI Agent 的零依赖分流回环代理与实时状态看板（Windows）**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B%20(Zero%20Deps)-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows)](https://github.com/Euclid-Jie/agent-local-proxy)

**简体中文** | [English](README_EN.md)

</div>

---

**agent-local-proxy**（原 `codex-local-proxy`）让本机的 AI 编程代理（当前已内置 **Codex CLI** 与 **Codex Desktop App** 包装器）通过本地回环代理出网，**不开启 Windows 系统代理、不设置全局环境变量、不污染其他软件或 Agent 执行的子进程命令**，并附带 `http://127.0.0.1:10811/` 同端口实时状态看板。

服务的启动 / 停止 / 重启 / 实时日志推荐由 [**PyLot**](https://github.com/Euclid-Jie/PyLot)「服务」统一托管。

## 架构设计

```text
                                                        ┌── 核心 API (chatgpt.com / openai.com) ──► 127.0.0.1:10812 (可选远程 SSH 隧道，低延迟)
AI Agent CLI / Desktop App ──HTTPS_PROXY──► 127.0.0.1:10811 (proxy_hub.py)
                                                        └── 大文件 CDN (oaistatic / github 等) ───► 127.0.0.1:10813 (本机 naive.exe，不占低延迟带宽)
浏览器查看状态 ─────────────GET /──────────► 127.0.0.1:10811 (同端口看板)
```

### 核心特性

- **纯 Python 3.12 标准库，零第三方依赖**（`proxy_hub.py`）：
  - **Windows Job Object 进程树托管**（`KILL_ON_JOB_CLOSE`）：在同一 Job Object 内统一管理远程 SSH 隧道（`127.0.0.1:10812`）与本机 `naive.exe`（`127.0.0.1:10813`），停止或重启时干净释放，不留僵尸进程。
  - **智能分流 + 自动故障回退**：核心低延迟 API 域名（`chatgpt.com`、`*.chatgpt.com`、`openai.com`、`*.openai.com`）优先走高质量隧道出口，大文件 CDN（如 runtime 更新包）自动分流至本机 `naive.exe`；任一通道异常时自动回退另一通道。
  - **同端口代理 + 进程级识别看板**（`127.0.0.1:10811`）：基于 Win32 TCP 表与进程父子链（带 PID 缓存与 `TCP_NODELAY`），自动识别每条连接来自 **CLI**、**Desktop App** 还是其他进程。
  - **持续自检与无消耗探针**：定期核查系统代理关闭状态、全局环境变量隔离、`config.toml` 子进程代理剥离、跨机 `auth.json` 防撞指纹（不读明文），并支持一键探针检测 `auth.openai.com` 连通性（不消耗模型额度）。

---

## 目录结构

| 文件 | 说明 |
|------|------|
| `proxy_hub.py` | 主入口（推荐由 PyLot「服务」托管），管理上游通道 + 分流转发 + 本地看板 |
| `dashboard.html` | 本地状态看板页面（访问 `http://127.0.0.1:10811/`） |
| `naive.exe` | NaiveProxy Windows 客户端（不入库，需自行下载放入本目录） |
| `naive.json` | 本机 NaiveProxy 节点配置（含凭据，不入库，建议设置仅当前用户与 SYSTEM 可读的 ACL） |
| `bin/codex.ps1`, `bin/codex.cmd`, `bin/codex` | CLI 代理包装（置于用户 `PATH` 前位），仅对当次进程注入代理变量，不泄漏到外层终端 |
| `launch-codex-app.vbs` / `launch-codex-app.ps1` | Desktop App 代理启动器，带 `--proxy-server` 与进程级环境变量拉起应用 |
| `codex.ico` | 桌面快捷方式图标（不受 MSIX 应用升级路径变化影响） |

---

## 快速开始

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

### 2. 启动代理服务（推荐通过 PyLot 托管）

进入 [**PyLot**](https://github.com/Euclid-Jie/PyLot) → **服务** → 新增服务（也可直接运行 `python proxy_hub.py`）：

| 字段 | 推荐配置 |
|------|----------|
| 名称 | `agent-local-proxy` |
| 启动命令 | `python proxy_hub.py`（或使用 Python 3.12 绝对路径） |
| 工作目录 | 本地 `agent-local-proxy` 路径 |
| 端口 | `10811`（协议选 `http`） |
| 跟随 PyLot 启动 | 建议开启 |

启动后在浏览器打开 **`http://127.0.0.1:10811/`** 即可查看：
1. 上游通道与链路健康状态；
2. 本地 CLI 与 Desktop App 的实时代理连接统计；
3. 系统代理 / 环境变量 / 子进程防串代理 / 多机账号隔离四项自检状态。

> 若代理服务未启动，包装脚本与启动器会直接给出明确提示，不会绕过管理器私自拉起隐蔽后台进程。

### 3. 日常使用

- **CLI**：将 `bin/` 加入用户 `PATH` 首位后，在任意新开的 PowerShell / CMD / Git Bash 中直接运行 `codex ...` 即可自动走回环代理。
- **Desktop App**：通过指向 `launch-codex-app.vbs` 的快捷方式启动；若检测到后台已有直连旧实例，会弹窗询问是否一键切换至代理模式。
- **防止子进程串代理**：在 `~/.codex/config.toml` 中配置 `[shell_environment_policy] exclude`，确保 Agent 调起的 bash / PowerShell / Python / 内网数据库等子进程一律直连。

---

## 多机部署时的账号隔离提醒

若同时在远程主机（如开发服务器）与本机运行 Codex，请务必在本机独立执行 `codex login --device-auth` 生成独立的 `~/.codex/auth.json`，**不要**直接拷贝远程主机的 `auth.json` 共用。双端共享同一条 `refresh_token` 链在刷新时会互相踢掉（`refresh_token_reused`）。本地看板内置指纹核对以辅助防撞。

---

## License

[MIT](LICENSE) © 2026 WeiJie Ou
