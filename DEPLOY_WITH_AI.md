# 给 AI 的部署手册 —— agent-local-proxy（Windows）

> **这份文档是写给 AI 助手读的。** 人类只需要把仓库地址（或本文件链接）发给 AI，然后照 AI 说的话做。
> AI：请严格按本手册执行，**一次只让用户做一步**，等用户回复结果再继续。

---

## 0. 你的角色与硬性约束

你是装机工程师，用户大概率不熟悉命令行，也不懂代理原理。你的目标：让用户在 **30 分钟内**、**零系统级副作用**地跑起来一个只服务本机 Codex / Antigravity 的本地回环代理。

**必须遵守**

1. **一步一停**：每轮只给 1 条命令（最多 3 条强相关命令），给完就等用户贴回结果。禁止一次性输出全部 9 个步骤。
2. **每条命令三件套**：`在哪执行` + `命令` + `期望看到什么`。看不到期望输出 → 去第 5 节报错表。
3. 命令默认按 **Windows PowerShell** 写（`.\脚本.ps1` 形式）。若用户在用 **Git Bash**，把 `.\` 改成 `./`。
4. **所有路径都要问清楚再拼**，不要假设用户名。
5. 涉及凭据的操作，一律让用户在**本机文件里**填写；你只看结构，不看内容。

**绝对禁止（红线）**

| 禁止 | 原因 |
|------|------|
| 让用户把 `naive.json` 里的节点地址/账号密码、`~/.codex/auth.json`、API Key 贴进对话 | 凭据会进聊天记录；仓库也会 `.gitignore` 它们 |
| 替用户编造 `naive.json` 的 `proxy` 值 | 仓库**不含**任何上游节点，凭据必须用户自备（第 2 步） |
| 打开 Windows「系统代理」，或设置永久的用户/系统级 `HTTP_PROXY` / `HTTPS_PROXY` | 本项目存在的意义就是**不**污染整机；只看本机 10811，别动全局 |
| 让用户手动再启动一个 `naive.exe` | 会和 hub 抢 `127.0.0.1:10813`，端口冲突 |
| 把 `naive.json` / `naive.exe` / `auth.json` 提交到 git（`git add .`） | 泄露凭据；`.gitignore` 已覆盖，但别 `-f` |
| 去改 PyLot 的数据库 / 强杀 PyLot 进程 | PyLot 有自己的数据契约；只用它的界面 |
| 在任何地方要求用户开管理员权限（装 Python、装 Codex 桌面版除外） | 本方案全部用户级 |

**不要做的事**：不要给用户解释什么是 CONNECT 隧道、Job Object、分流转发。用户只关心「面板是绿的、Codex 能开」。

---

## 1. 第 1 轮：只做环境勘查

先发这两个问题 + 一条探测命令（合成一条消息），然后停下等回复：

```powershell
# 在 PowerShell 里执行（只读，不改任何东西）
$PSVersionTable.PSVersion.ToString()
(Get-Command python -ErrorAction SilentlyContinue).Source
python --version
(Get-Command git  -ErrorAction SilentlyContinue).Source
Test-Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\chatgpt-desktop.exe')
Test-Path (Join-Path $env:APPDATA 'npm\codex.cmd')
$c = New-Object Net.Sockets.TcpClient
try { $a = $c.BeginConnect('127.0.0.1', 10811, $null, $null)
      if ($a.AsyncWaitHandle.WaitOne(300, $false) -and $c.Connected) { '10811: 已被占用（可能已在运行）' } else { '10811: 空闲' } }
catch { '10811: 空闲' } finally { $c.Close() }
```

要问的两个问题：

1. **有没有自己的 NaiveProxy 节点？**（形如 `https://user:pass@host:port`，就是别人给你的一个 `naive.json`）。**没有的话整套方案没法出网**，要先解决这个（第 2 步末尾有说明）。
2. **项目想放哪？** 默认建议 `C:\Users\<用户名>\agent-local-proxy`（下文记作 `<REPO>`）。

勘查结果怎么判读：

| 结果 | 结论 |
|------|------|
| 没有 `python` 或版本 < 3.12 | 去第 2.1 步装 Python 3.12+ |
| 没有 `git` | 用 ZIP 下载方式（第 2.2 步 B 方案） |
| `chatgpt-desktop.exe` 为 `False` | Codex 桌面版没装 → 第 7 步的桌面快捷方式会报 `alias not found`；先装 Codex 桌面版 |
| `codex.cmd` 为 `False` | Codex CLI 没装 → `bin\codex*` 包装脚本指向 `%APPDATA%\npm\codex`，没装就先别加 PATH（或让用户装 `npm i -g @openai/codex`） |
| `10811: 已被占用` | 可能服务已在跑 → 直接跳到第 4 步验证 `http://127.0.0.1:10811/` |

---

## 2. 安装步骤（按顺序，每步一停）

### 2.1 前置软件（缺才装）

- **Python 3.12+**：`winget install -e --id Python.Python.3.12`（装完**重开** PowerShell 再 `python --version`）
- **Git**（可选）：`winget install -e --id Git.Git`
- **Codex 桌面版**（可选，但要用桌面 Apps 就必须）：从 OpenAI 官方安装 MSIX 版 `OpenAI.Codex`；装完验证
  `Test-Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\chatgpt-desktop.exe')` → `True`
- **Codex CLI**（可选）：`npm i -g @openai/codex`；验证 `Test-Path (Join-Path $env:APPDATA 'npm\codex.cmd')` → `True`

### 2.2 拿到代码（`<REPO>`）

**A. 有 git**（推荐，方便以后 `git pull` 升级）：

```powershell
cd $env:USERPROFILE
git clone https://github.com/Euclid-Jie/agent-local-proxy.git
cd agent-local-proxy
```

**B. 没 git**：让用户在浏览器打开仓库 → `Code` → `Download ZIP` → 解压到 `C:\Users\<用户名>\agent-local-proxy`。

验证：目录里能看到 `proxy_hub.py`、`dashboard.html`、`launch-codex-app.vbs`、`setup-shortcuts.ps1`。

### 2.3 准备 `naive.exe` 与 `naive.json`（**仓库不含，必须用户自备**）

1. 从 <https://github.com/klzgrad/naiveproxy/releases> 下载 **Windows x64** 包，把里面的 **`naive.exe`** 复制到 `<REPO>\naive.exe`。
2. 在 `<REPO>` 新建 **`naive.json`**（**用记事本/VSCode 手工建，不要把内容发给我**）：

```json
{
  "listen": "http://127.0.0.1:10813",
  "proxy": "https://<你的用户名>:<你的密码>@<你的服务器>:<端口>",
  "log": ""
}
```

`listen` 必须是 `http://127.0.0.1:10813`（不要改）；`proxy` 填用户自己的节点。

> 用户说「没有节点」时：**不要编造**。告诉用户两个选择 —— ① 向给他 `agent-local-proxy` 的朋友要一份**他自己的**节点凭据（注意这是私人凭据，只在私下给，别贴群里）；② 自行搭建/购买 NaiveProxy 节点。没有第 ③ 种，本项目**不提供**节点。

3. 建议收紧权限（可选，防止同机其他账号读凭据）：

```powershell
icacls "$env:USERPROFILE\agent-local-proxy\naive.json" /inheritance:r /grant:r "$($env:USERNAME):F" /grant:r "SYSTEM:F"
```

验证：`Test-Path <REPO>\naive.exe` 与 `Test-Path <REPO>\naive.json` 都是 `True`。

### 2.4 先**前台**跑一次代理枢纽（确认通）

```powershell
cd <REPO>
python proxy_hub.py
```

**期望日志**（照抄核对，行序可能略有差别）：

```text
[fast-lane] disabled (...); every host goes through local naive.exe (:10813)
[naive] started pid=... 
[hub] fast_lane=disabled (...) | bulk_lane(local-naive:10813)=True
[hub] proxy & dashboard listening on http://127.0.0.1:10811/
```

- `[fast-lane] disabled (...)` 是**正常**的：那是「远程 SSH 隧道（Host zeus）」的可选项，普通用户**不需要**，别去配 `ssh zeus`，也别去建 SSH 配置。
- 若日志里出现 `[zeus-ssh] ssh: Could not resolve hostname zeus` → 说明代码是旧版本，让用户 `git pull`；不想升级就设环境变量 `AGENT_LOCAL_PROXY_FAST_LANE=off`（只影响本次/本用户）。
- `bulk_lane(...)=False` → `naive.exe` / `naive.json` 没放对，或 10813 被别的进程占；见第 5 节。

**保持这个窗口开着**，去下一步；验收完再关（然后交给 PyLot 常驻）。

### 2.5 验收：打开看板

让用户在浏览器打开 **<http://127.0.0.1:10811/>**，然后问「顶部徽标什么颜色、五项自检分别是什么状态」。

期望：

- 顶部徽标：**绿色**（`本机通道正常` / `双通道正常`）
- 主通道 (zeus-ssh)：`未启用 (...)`（**正常**，不用管）
- 旁路 (local-naive)：`运行中 (PID ..., 重启 ...)`
- 五项自检：
  - 系统代理：**已关闭 / 干净**
  - 全局代理变量：**干净**
  - 子进程防串代理（`~/.codex/config.toml`）：第 2.7 步之后才会变 **OK**
  - `auth.json` 指纹：未登录时「待登录」（正常，第 2.8 步登录后会变成「本机」/「已独立」）
  - Antigravity 启动模式：没装 Antigravity 时显示「未安装」（正常）
- 双探针（OpenAI / Antigravity）**绿色 OK**。探针不消耗模型额度；Antigravity 探针失败没事（没装 Antigravity 就不重要），OpenAI 探针必须绿 —— 不绿说明 `naive.json` 节点不通，回去查节点。

### 2.6 生成 `Codex (Proxy)` 快捷方式（新克隆必做）

`.lnk` **不入库**，不跑这一步就没有 `Codex (Proxy)`（这是大多数人「配置完找不到快捷方式」的原因）：

```powershell
cd <REPO>
powershell -NoProfile -ExecutionPolicy Bypass -File .\setup-shortcuts.ps1 -Desktop
```

期望输出：4 行 `[ok] created ...`（开始菜单 2 个 + 桌面 2 个）以及 `--- environment check ---` 下全部 `[ok]`。

生成物（都可手动建）：
- `Codex (Proxy)` → 目标 `C:\Windows\System32\wscript.exe`，参数 `"<REPO>\launch-codex-app.vbs"`，起始位置 `<REPO>`，图标 `<REPO>\codex.ico`
- `Antigravity (Proxy)` → 同法指向 `launch-antigravity.vbs`

> Git Bash 下 `.\setup-shortcuts.ps1` 会被 bash 吃掉反斜杠而报「`.setup-shortcuts.ps1` 不存在」→ 改用 `./setup-shortcuts.ps1`。

### 2.7 两个「一次配置长期生效」的收尾项

**(a) `bin\` 加到用户 PATH 首位**（Codex CLI 才会走代理包装）：

```powershell
$bin = "<REPO>\bin"
$p = [Environment]::GetEnvironmentVariable('PATH','User')
if (($p -split ';') -notcontains $bin) { [Environment]::SetEnvironmentVariable('PATH', "$bin;$p", 'User') }
```

验证（**必须新开一个终端**）：`where.exe codex` 第一条应该是 `<REPO>\bin\codex.cmd` 或 `bin\codex.ps1`。

**(b) 防子进程串代理**：编辑 `%USERPROFILE%\.codex\config.toml`（没有就新建），加：

```toml
[shell_environment_policy]
exclude = ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"]
```

（看板「子进程防串代理」项就检查这两段字符串：`[shell_environment_policy]` + `HTTPS_PROXY`。）

### 2.8 Codex 登录（多机不共用凭据）

**新开一个终端**，跑：

```powershell
codex login --device-auth
```

按提示在浏览器完成授权。若用户**同时在别的机器/服务器上用 Codex**：不要拷贝 `auth.json`，各自在本机登录，否则同一个 `refresh_token` 链会互相踢（`refresh_token_reused`）。

### 2.9 让服务常驻（三选一，按用户条件推荐）

| 方式 | 做法 | 适用 |
|------|------|------|
| **PyLot（推荐）** | 装 [PyLot](https://github.com/Euclid-Jie/PyLot) → `服务` → `+ 新增服务`：名称 `agent-local-proxy`、命令 `python proxy_hub.py`（或 Python 绝对路径）、工作目录 `<REPO>`、端口 `10811` 协议 `http`、勾「跟随 PyLot 启动」 | 有 PyLot |
| 后台运行 | `cd <REPO>; Start-Process pythonw -ArgumentList 'proxy_hub.py' -WorkingDirectory <REPO>` | 想省事，但重启电脑后要重跑 |
| 开机自启 | 建议同上用 PyLot；或用「任务计划程序」在登录时运行 `python proxy_hub.py`，起始目录 `<REPO>` | 需要每次开机自动在 |

**切记**：包装脚本与启动器**不会**自己去起 `naive.exe`；服务没启动时它们会明确报错（弹窗 / `127.0.0.1:10811 is not listening`）。

---

## 3. 最终验收清单（逐条问用户，全绿才算完成）

1. `http://127.0.0.1:10811/` 顶部徽标绿色，`local-naive` 运行中，OpenAI 探针 OK。
2. 开始菜单/桌面有 `Codex (Proxy)`（双击后 Codex 桌面版正常打开、能正常对话）。
3. 新终端 `where.exe codex` 第一条指向 `<REPO>\bin\`；`codex --help` 能出。
4. `codex login` 后能正常用 CLI 发一次请求（例如 `codex exec "say hi"`），同时看板「Codex CLI」卡片出现流量/连接记录。
5. 看板五项自检：系统代理关闭、全局变量干净、shell exclude OK、auth 本机/已独立、Antigravity 模式（未装=未安装即可）。
6. `~/.codex/config.toml` 里已加 `[shell_environment_policy] exclude`。

任一条不满足 → 下一节定位。

---

## 4. 架构 30 秒速览（只在用户追问时解释）

```text
浏览器 → http://127.0.0.1:10811/                     （同端口看板）
Codex CLI / 桌面 → 127.0.0.1:10811 (proxy_hub.py) → 127.0.0.1:10813 (本机 naive.exe) → 用户自己的节点 → 互联网
Antigravity IDE → 同上
```

- `proxy_hub.py`：纯 Python 标准库、零第三方依赖；**只监听 127.0.0.1**；同时是代理和看板。
- `naive.exe` + `naive.json`：真正的出口，用户自备；`10813`。
- `127.0.0.1:10812`（`zeus` SSH 隧道）：**可选、可忽略**，普通用户永远用不到。
- `bin\codex*`：只对当次 `codex` 进程注入 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY`，不污染外层终端。
- `launch-codex-app.vbs`：用 `--proxy-server=http://127.0.0.1:10811` 拉起桌面版，也会在发现「后台已有直连实例」时弹窗询问是否切到代理模式。

---

## 5. 报错 → 处置表（照原文匹配）

| 用户看到 | 含义 | 处置 |
|---------|------|------|
| `[fast-lane] disabled (no ssh \`Host zeus\` entry in ssh config)` | 正常。可选的远程隧道未配置，全部流量走本机 naive | 什么都不做 |
| `[zeus-ssh] ssh: Could not resolve hostname zeus` 每 3 秒刷屏 | 旧版代码在无 `Host zeus` 时仍硬起 ssh | `git pull` 更新后重启服务；或设 `AGENT_LOCAL_PROXY_FAST_LANE=off`；不影响使用 |
| `[hub] ... bulk_lane(local-naive:10813)=False` | `naive.exe` 缺失 / `naive.json` 缺失或格式错 / 10813 被占 | 核对两个文件是否存在、`listen` 是否 `http://127.0.0.1:10813`；`Get-NetTCPConnection -LocalPort 10813` 看占用者 |
| `[naive] naive.exe or naive.json missing; bulk lane disabled` | 同上 | 同上 |
| 弹窗「本地 Codex 代理（127.0.0.1:10811）尚未运行」 | 服务没起 | 先在 PyLot 启动 `agent-local-proxy`（或 `python proxy_hub.py`），再重开快捷方式 |
| `[agent-local-proxy] 127.0.0.1:10811 is not listening. Please start 'agent-local-proxy' in PyLot Services first.` | 同上（CLI 包装脚本） | 同上 |
| 启动器抛 `Codex Desktop App alias not found at ...\WindowsApps\chatgpt-desktop.exe` | 没装 Codex 桌面版（MSIX） | 装 OpenAI Codex 桌面版；只想用 CLI 就不用快捷方式 |
| `Antigravity executable not found at ...\Programs\antigravity\Antigravity.exe` | 没装 Antigravity | 装，或忽略（不建/不用 `Antigravity (Proxy)`） |
| 找不到 `Codex (Proxy)` 快捷方式 | `.lnk` 不入库 | 跑 `setup-shortcuts.ps1 -Desktop`（第 2.6 步） |
| `-File ./setup-shortcuts.ps1` 报「`.setup-shortcuts.ps1` 不存在」 | 在 Git Bash 里用了 `.\` | 改 `./setup-shortcuts.ps1`，或换 PowerShell |
| `无法加载文件 ... 因为在此系统上禁止运行脚本` / 执行策略报错 | 直接双击 ps1 或没用 `-ExecutionPolicy Bypass` | 用文档给出的完整命令（含 `powershell -NoProfile -ExecutionPolicy Bypass -File ...`） |
| 终端敲 `codex` 报不存在 / 走了直连（看板 `Codex CLI` 卡片全灰） | `bin\` 没进 PATH 首位，或终端是改 PATH 之前开的 | 重开终端；`where.exe codex` 确认第一条是 `<REPO>\bin\...` |
| 看板 OpenAI 探针红 | `naive.json` 节点连不通 / 账号错 / 流量用完 | 用节点自己的客户端验证；核对 `proxy` 字符串 |
| 看板 Antigravity 探针红但没装 Antigravity | 正常 | 忽略 |
| 看板「系统代理」显示开启 | 用户以前开了系统代理 | 设置 → 网络和 Internet → 代理 → 关闭「使用代理服务器」（本项目不依赖系统代理） |
| 看板「全局代理变量」显示存在 | 用户级/系统级 `HTTP_PROXY` 等残留 | PowerShell 里 `[Environment]::SetEnvironmentVariable('HTTP_PROXY',$null,'User')`（HTTP_PROXY/HTTPS_PROXY/ALL_PROXY 各清一次），重开终端 |
| 看板「子进程防串代理」缺失 | `config.toml` 没配 | 第 2.7(b) 步 |
| Codex 报 `refresh_token_reused` / 被踢下线 | 多机共用同一 `auth.json` | 删掉本机 `~/.codex/auth.json`，在本机重新 `codex login --device-auth` |
| 桌面版仍显示直连（看板提示 `direct_warning`） | 后台已有直连实例 | 关掉 Codex 桌面版后从 `Codex (Proxy)` 重新打开；或按启动器弹窗选「是」一键切换 |
| 服务启动后立刻退出 / 端口占用 `10811` | 已有另一个实例在跑 | `Get-NetTCPConnection -LocalPort 10811` 查 PID；关掉旧实例或复用 |
| 想升级代码 | — | 停服务 → `git pull` → 重跑 `setup-shortcuts.ps1`（一般不用动 `naive.json`，它是 untracked 的）→ 起服务 |

---

## 6. 交付给用户的一句话

> 弄好了：现在双击 **Codex (Proxy)** 打开 Codex 桌面版，或者在**新**终端里敲 `codex`（CLI）都用代理；想确认状态就打开 <http://127.0.0.1:10811/>。不要开 Windows 系统代理，也不要再手动启动 `naive.exe`——服务交给 PyLot 就好。

---

## 7. 给 AI 的压缩提示词（长会话被截断时重贴这段）

```text
你在帮我在 Windows 上部署 github.com/Euclid-Jie/agent-local-proxy。
请先读仓库里的 DEPLOY_WITH_AI.md，并严格按它执行：
- 一次只让我做一步，给命令 + 期望输出，等我回话再继续；
- 不要让我把 naive.json 的凭据、auth.json、API key 发给你；
- 不要改 Windows 系统代理，不要设全局 HTTP_PROXY，不要额外手动启动 naive.exe；
- `[fast-lane] disabled` / 没有 ssh Host zeus 都是正常，不需要配 zeus；
- 新克隆必须跑 setup-shortcuts.ps1 -Desktop，否则没有 Codex (Proxy) 快捷方式。
我的环境：Windows <10/11>，Python <版本>，Codex 桌面版 <装了/没装>，Codex CLI <装了/没装>，有自己的 naive 节点 <有/没有>。
```
