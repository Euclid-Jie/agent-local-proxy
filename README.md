# codex-local-proxy

只让本机（`dev`）的 **Codex CLI** 与 **Codex Desktop App** 通过本地回环 NaiveProxy 出网，**不开启 Windows 系统代理、不设置全局环境变量、不污染其他软件或 Codex 执行的子进程命令**，并附带 `http://127.0.0.1:10811/` 本地状态看板。

服务的启动 / 停止 / 重启 / 实时日志全部由 **PyLot「服务」** 托管。

## 架构

```text
                                                      ┌── 核心 API (chatgpt.com / openai.com) ──► 127.0.0.1:10812 (ssh → zeus codex-naive, ~0.9s)
Codex CLI / Desktop App ──HTTPS_PROXY──► 127.0.0.1:10811 (proxy_hub.py)
                                                      └── 大文件 CDN (oaistatic / github 等) ───► 127.0.0.1:10813 (local naive.exe, 不占 zeus 带宽)
浏览器查看状态 ───────────GET /────────► 127.0.0.1:10811 (同端口看板)
```

- `proxy_hub.py`（纯 Python 3.12 标准库，零第三方依赖）：
  - 在同一个 Windows Job Object（`KILL_ON_JOB_CLOSE`）内托管双通道：`zeus` SSH 隧道（`127.0.0.1:10812`）与本机 `naive.exe`（`127.0.0.1:10813`），PyLot 停止或重启时同步干净释放，不留僵尸进程。
  - 核心低延迟域名（`chatgpt.com`、`*.chatgpt.com`、`openai.com`、`*.openai.com`）走 `zeus` 高质量机房出口（~0.9s），大文件 CDN（如 446MB runtime 更新包）自动分流走本机 `naive.exe`，互不阻塞、也不挤占 `zeus` 3 Mbps 带宽；任一通道异常时自动回退另一通道。
  - 在 `127.0.0.1:10811` 同时提供透明代理转发（带 PID 缓存与 `TCP_NODELAY`）与本地看板：通过 Win32 TCP 表 + 进程父子链自动识别每条连接来自 **Codex CLI**、**Codex Desktop App** 还是 **其他进程**。
  - 定期自检系统代理、全局环境变量、`config.toml` 子进程代理剥离、`auth.json` 与 `zeus` 防撞指纹（不读明文），并支持一键探针测 `auth.openai.com` 连通性（不消耗模型额度）。

## 目录结构

| 文件 | 说明 |
|---|---|
| `proxy_hub.py` | 主入口（由 PyLot「服务」托管），管理 `naive.exe` + 代理转发 + 本地看板 |
| `dashboard.html` | 本地看板页面（访问 `http://127.0.0.1:10811/`） |
| `naive.exe` | NaiveProxy Windows 客户端（不进 git，自行下载放入本目录） |
| `naive.json` | 代理节点配置，监听 `http://127.0.0.1:10812`（ACL 仅当前用户 + SYSTEM，不进 git；节点配置私下发送，格式见下） |
| `bin/codex.ps1`, `bin/codex.cmd`, `bin/codex` | CLI 代理包装（已置于用户 `PATH` 第一位），仅对当次 `codex` 进程注入代理环境变量，不泄漏到外层终端 |
| `launch-codex-app.vbs` / `launch-codex-app.ps1` | Desktop App 代理启动器，带 `--proxy-server` 与进程级环境变量拉起 `chatgpt-desktop.exe`（桌面 / 开始菜单快捷方式 `Codex (Proxy).lnk` 指向这里） |
| `codex.ico` | 从 `OpenAI.Codex` 提取的图标，MSIX 版本升级不受影响 |

## 在 PyLot「服务」中配置

进入 PyLot → **服务** → 新增服务：

| 字段 | 值 |
|---|---|
| 名称 | `codex-local-proxy`（可自定义） |
| 启动命令 | `python proxy_hub.py`（若需绝对路径：`C:\Program Files\Python\Python312\python.exe proxy_hub.py`） |
| 工作目录 | `W:\WorkSpace\codex-local-proxy` |
| 端口 | `10811`（协议选 `http`） |
| 跟随 PyLot 启动 | 建议开启 |

服务启动后，在浏览器打开 **`http://127.0.0.1:10811/`**（或在 PyLot 服务卡片直接点端口链接）即可实时确认：
1. NaiveProxy 与上游链路是否正常；
2. **dev Codex CLI** 与 **dev Codex Desktop App** 是否均已通过代理连入；
3. 系统代理 / 全局变量 / 子进程防串代理 / 与 `zeus` 账号隔离四项自检状态。

> 若 PyLot 服务未启动，运行 `codex` 或打开 `Codex (Proxy)` 快捷方式都会明确提示去 PyLot 启动，不会绕开 PyLot 私自拉起后台进程。

## 使用方式

- **Codex CLI**：在任意新开的 PowerShell / CMD / Git Bash 中直接敲 `codex ...` 即可。
- **Codex Desktop App**：通过桌面或开始菜单的 **`Codex (Proxy)`** 快捷方式打开（可固定到任务栏）。若检测到后台已有直连模式旧实例，会弹窗询问是否一键重启切到代理模式。
- **防子进程串代理**：`~/.codex/config.toml` 已配置 `[shell_environment_policy] exclude`，Codex 调起的 bash / PowerShell / Python / IDP / MySQL 等命令一律直连。

## 自行准备 naive.exe / naive.json（不进本仓库）

仓库只包含代码与看板，**不含** NaiveProxy 二进制和代理节点配置，请私下获取：

1. `naive.exe`：NaiveProxy Windows 客户端，放到本目录。
2. `naive.json`：代理节点配置（含凭据，请勿提交），放在本目录，格式示例（占位符请替换为私发的真实值）：

```json
{
  "listen": "http://127.0.0.1:10813",
  "proxy": "https://<user>:<pass>@<server-host>:<port>",
  "log": ""
}
```

> 若只使用本机 `naive.exe` 通道（不配置 `ssh zeus`），`proxy_hub.py` 会在 `zeus` SSH 隧道不可用时自动回退到本机通道。

## 与 zeus 账号隔离

`~/.codex/auth.json` 必须通过本机独立执行 `codex login --device-auth` 生成，**不要**与 `zeus:/var/lib/codex-proxy/auth.json` 共用同一份复制文件，也不要在本机执行 `deploy.py --import-auth` 推回 `zeus`，否则双端共享同一条 `refresh_token` 链刷新时会互相踢掉（`refresh_token_reused`）。看板会自动核对指纹是否已与 `zeus` 解绑。
