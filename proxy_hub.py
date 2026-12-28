"""agent-local-proxy — Split-route loopback proxy hub + live localhost dashboard.

One PyLot-managed loopback hub for local coding agents (Codex CLI / Desktop App
and Google Antigravity IDE):
  - Fast lane  (127.0.0.1:10812): OPTIONAL low-latency lane, an SSH local-forward to a
    second proxy you already run elsewhere (e.g. `ssh -L 10812:127.0.0.1:10811 <host>`).
    Carries ONLY low-latency core OpenAI/ChatGPT API hosts (chatgpt.com, openai.com).
    Off by default: enabled only when you point it at your own ssh host alias with
    AGENT_LOCAL_PROXY_FAST_SSH_HOST (see detect_fast_lane).
  - Bulk lane  (127.0.0.1:10813): local `naive.exe naive.json`. Carries every
    other host: heavy static/CDN downloads (e.g. persistent.oaistatic.com 446MB
    runtime bundles, raw.githubusercontent.com), AND all Antigravity / Google
    traffic (daily-cloudcode-pa.googleapis.com, generativelanguage.googleapis.com,
    updates/CDN — deliberately local-first) AND serves as automatic failover if the
    optional fast lane is momentarily reconnecting.
  - Both child processes are bound to a single Windows Job Object with
    KILL_ON_JOB_CLOSE so stopping/restarting in PyLot tears down everything
    cleanly with zero orphan processes.
  - Public loopback listener (127.0.0.1:10811) serves BOTH:
      * HTTP/HTTPS proxy forwarding (CONNECT / absolute-URI) with cached Win32
        PID attribution (Codex CLI / Codex Desktop / Antigravity IDE / agy CLI /
        Probe / Other) and TCP_NODELAY.
      * Localhost dashboard UI & JSON API: http://127.0.0.1:10811/
"""

from __future__ import annotations

import asyncio
import collections
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import winreg
from dataclasses import dataclass, field
from datetime import datetime, timezone

BASE_DIR = pathlib.Path(__file__).resolve().parent
NAIVE_EXE = BASE_DIR / "naive.exe"
NAIVE_CFG = BASE_DIR / "naive.json"
DASHBOARD_HTML = BASE_DIR / "dashboard.html"

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 10811

# Fast lane: optional SSH local-forward to a second proxy host you already own.
# Inactive unless AGENT_LOCAL_PROXY_FAST_SSH_HOST names an ssh host alias that
# resolves on this machine; on a plain install we run bulk lane only.
FAST_SSH_HOST_ENV = "AGENT_LOCAL_PROXY_FAST_SSH_HOST"
FAST_SSH_REMOTE_PORT_ENV = "AGENT_LOCAL_PROXY_FAST_SSH_REMOTE_PORT"
FAST_LANE_ENV = "AGENT_LOCAL_PROXY_FAST_LANE"
FAST_UPSTREAM_HOST = "127.0.0.1"
FAST_UPSTREAM_PORT = 10812
FAST_REMOTE_PROXY_PORT = 10811

BULK_UPSTREAM_HOST = "127.0.0.1"
BULK_UPSTREAM_PORT = 10813

# The fast lane is OPTIONAL: a plain install only needs local naive.exe. It is
# auto-detected at startup from AGENT_LOCAL_PROXY_FAST_SSH_HOST plus ssh alias
# resolution, so installs without such a host never spawn an ssh loop.
FAST_LANE_ENV = "AGENT_LOCAL_PROXY_FAST_LANE"
FAST_LANE_ENABLED = False
FAST_LANE_REASON = "no SSH host configured"


def detect_fast_lane() -> tuple[bool, str]:
    """Decide whether the optional fast-lane SSH forward is usable on this machine."""
    mode = (os.environ.get(FAST_LANE_ENV) or "auto").strip().lower()
    if mode in ("0", "off", "false", "no", "disable", "disabled"):
        return False, f"disabled via {FAST_LANE_ENV}={mode}"
    forced = mode in ("1", "on", "true", "yes", "force", "forced")
    if not forced and mode not in ("", "auto", "detect"):
        return False, f"unrecognized {FAST_LANE_ENV}={mode!r} (use auto|on|off)"
    ssh_host = (os.environ.get(FAST_SSH_HOST_ENV) or "").strip()
    if not ssh_host:
        return False, f"no SSH host configured (set {FAST_SSH_HOST_ENV}=<ssh host alias of your second proxy>)"
    if shutil.which("ssh") is None:
        return False, "no ssh client in PATH"
    if forced:
        return True, f"forced via {FAST_LANE_ENV}={mode}"
    try:
        out = subprocess.run(
            ["ssh", "-G", ssh_host],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return False, f"ssh -G {ssh_host} failed: {exc}"
    if out.returncode != 0:
        return False, f"ssh -G {ssh_host} exited {out.returncode}"
    hostname = ""
    for line in out.stdout.splitlines():
        if line.lower().startswith("hostname "):
            hostname = line.split(" ", 1)[1].strip()
            break
    if not hostname or hostname.lower() in (ssh_host.lower(), ""):
        return False, f"no ssh `Host {ssh_host}` entry in ssh config"
    try:
        socket.gethostbyname(hostname)
    except OSError as exc:
        return False, f"ssh target {hostname!r} does not resolve ({exc})"
    return True, f"ssh host {ssh_host} -> {hostname}"


def configure_fast_lane() -> tuple[bool, str]:
    """Probe once at startup and publish the result on module globals + STATE."""
    global FAST_LANE_ENABLED, FAST_LANE_REASON
    enabled, reason = detect_fast_lane()
    FAST_LANE_ENABLED, FAST_LANE_REASON = enabled, reason
    with STATE.lock:
        STATE.fast_lane_enabled = enabled
        STATE.fast_lane_reason = reason
        if not enabled:
            STATE.fast_proc = None
            STATE.fast_running = False
            STATE.fast_last_error = None
    return enabled, reason

# Only small, latency-sensitive core API/auth hosts use the fast lane.
# Everything else — including ALL Antigravity/Google hosts (local-first by design),
# persistent.oaistatic.com 446MB runtime, gvt1, github — goes through local naive.exe.
FAST_LANE_SUFFIXES = (
    "chatgpt.com",
    "openai.com",
)

PROBE_URL = "https://auth.openai.com/.well-known/openid-configuration"
# Antigravity Cloud Code backend root: any HTTP status < 500 (normally 404)
# proves the proxy + TLS path works and spends zero model quota.
ANTIGRAVITY_PROBE_URL = "https://daily-cloudcode-pa.googleapis.com/"
CREDENTIAL_RE = re.compile(r"(https?|quic|socks5)://[^/\s@]+@", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Win32 helpers: Job Object + TCP PID lookup + Process image & parent lookup
# ---------------------------------------------------------------------------

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9
AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
ERROR_INSUFFICIENT_BUFFER = 122
LOOPBACK_DWORD = int.from_bytes(socket.inet_aton("127.0.0.1"), "little")


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwState", wt.DWORD),
        ("dwLocalAddr", wt.DWORD),
        ("dwLocalPort", wt.DWORD),
        ("dwRemoteAddr", wt.DWORD),
        ("dwRemotePort", wt.DWORD),
        ("dwOwningPid", wt.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
kernel32.CreateJobObjectW.restype = wt.HANDLE
kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
kernel32.SetInformationJobObject.restype = wt.BOOL
kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
kernel32.AssignProcessToJobObject.restype = wt.BOOL
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wt.BOOL
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wt.BOOL

iphlpapi.GetExtendedTcpTable.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wt.DWORD),
    wt.BOOL,
    wt.ULONG,
    ctypes.c_int,
    wt.ULONG,
]
iphlpapi.GetExtendedTcpTable.restype = wt.DWORD


def create_kill_on_close_job() -> int | None:
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        kernel32.CloseHandle(job)
        return None
    return job


def assign_proc_to_job(job: int | None, proc: subprocess.Popen) -> None:
    if not job:
        return
    handle = getattr(proc, "_handle", None)
    if handle:
        kernel32.AssignProcessToJobObject(job, int(handle))


def lookup_tcp_client_pid(peer_port: int, listen_port: int) -> int | None:
    """Return the PID owning 127.0.0.1:<peer_port> -> 127.0.0.1:<listen_port>."""
    size = wt.DWORD(0)
    ret = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    if ret != ERROR_INSUFFICIENT_BUFFER and ret != 0:
        return None
    buf = ctypes.create_string_buffer(size.value + 4096)
    size.value = len(buf)
    ret = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    if ret != 0:
        return None
    count = ctypes.c_uint32.from_buffer(buf, 0).value
    row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
    for i in range(count):
        offset = 4 + i * row_size
        if offset + row_size > len(buf):
            break
        row = MIB_TCPROW_OWNER_PID.from_buffer_copy(buf, offset)
        if row.dwLocalAddr != LOOPBACK_DWORD or row.dwRemoteAddr != LOOPBACK_DWORD:
            continue
        lport = socket.ntohs(row.dwLocalPort & 0xFFFF)
        rport = socket.ntohs(row.dwRemotePort & 0xFFFF)
        if lport == peer_port and rport == listen_port:
            return int(row.dwOwningPid)
    return None


def get_process_image_path(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf_len = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def snapshot_process_tree() -> dict[int, tuple[int, str]]:
    """Map pid -> (parent_pid, exe_name)."""
    result: dict[int, tuple[int, str]] = {}
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wt.HANDLE(-1).value or not snap:
        return result
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                result[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return result


_PID_CACHE: dict[int, tuple[float, tuple[str, str, str]]] = {}
_PID_CACHE_LOCK = threading.Lock()
_PID_CACHE_TTL = 60.0


def classify_pid(pid: int | None) -> tuple[str, str, str]:
    """Return (kind, exe_name, exe_path).

    kind in {'desktop_app', 'cli', 'antigravity_app', 'antigravity_cli', 'probe', 'other'}.
    """
    if not pid:
        return ("other", "unknown", "")
    if pid == os.getpid():
        return ("probe", "proxy_hub.py", str(BASE_DIR / "proxy_hub.py"))

    now = time.monotonic()
    with _PID_CACHE_LOCK:
        cached = _PID_CACHE.get(pid)
        if cached and (now - cached[0]) < _PID_CACHE_TTL:
            return cached[1]

    tree = snapshot_process_tree()
    exe_path = get_process_image_path(pid)
    exe_name = pathlib.Path(exe_path).name if exe_path else tree.get(pid, (0, f"pid:{pid}"))[1]

    cur = pid
    seen: set[int] = set()
    chain_paths: list[str] = []
    chain_names: list[str] = []
    for _ in range(6):
        if not cur or cur in seen:
            break
        seen.add(cur)
        p_path = get_process_image_path(cur)
        p_name = pathlib.Path(p_path).name if p_path else tree.get(cur, (0, ""))[1]
        if p_path:
            chain_paths.append(p_path.lower())
        if p_name:
            chain_names.append(p_name.lower())
        parent = tree.get(cur, (0, ""))[0]
        if parent == cur:
            break
        cur = parent

    joined_paths = " | ".join(chain_paths)
    joined_names = " | ".join(chain_names)

    if (
        "openai.codex" in joined_paths
        or "chatgpt.exe" in joined_names
        or "app-server-daemon" in joined_paths
        or "codex-runtimes" in joined_paths
        or "codex-windows-sandbox" in joined_names
        or "skydive.exe" in joined_names
    ):
        res = ("desktop_app", exe_name, exe_path)
    elif (
        "@openai\\codex" in joined_paths
        or "@openai/codex" in joined_paths
        or "codex.exe" in joined_names
        or exe_name.lower() in ("codex.exe", "codex")
        or (exe_name.lower() == "node.exe" and "codex" in joined_paths)
    ):
        res = ("cli", exe_name, exe_path)
    elif (
        exe_name.lower() in ("agy.exe", "agy")
        or "agy.exe" in joined_names
        or "\\.local\\bin\\agy" in joined_paths
        or "/.local/bin/agy" in joined_paths
    ):
        res = ("antigravity_cli", exe_name, exe_path)
    elif (
        "programs\\antigravity\\" in joined_paths
        or "antigravity.exe" in joined_names
        or "language_server.exe" in joined_names
        or "agy-desktop-helper.exe" in joined_names
        or "agy-desktop-rtc.exe" in joined_names
    ):
        # Antigravity IDE main process (Electron) + its Go language_server.exe
        # and desktop helpers; anything spawned underneath inherits the label.
        res = ("antigravity_app", exe_name, exe_path)
    else:
        res = ("other", exe_name, exe_path)

    with _PID_CACHE_LOCK:
        if len(_PID_CACHE) > 256:
            _PID_CACHE.clear()
        _PID_CACHE[pid] = (now, res)
    return res


def extract_host(target: str) -> str:
    host = target.strip()
    if "://" in host:
        host = host.split("://", 1)[1].split("/", 1)[0]
    if host.startswith("["):
        return host.split("]", 1)[0].lstrip("[").lower()
    return host.split(":", 1)[0].lower()


def should_use_fast_lane(target: str) -> bool:
    host = extract_host(target)
    return any(host == s or host.endswith("." + s) for s in FAST_LANE_SUFFIXES)


def set_tcp_nodelay(writer: asyncio.StreamWriter) -> None:
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Runtime state & telemetry
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class ClientStats:
    connections_total: int = 0
    active_connections: int = 0
    bytes_up: int = 0
    bytes_down: int = 0
    last_seen_at: str | None = None
    last_seen_epoch: float | None = None
    last_target: str | None = None
    last_pid: int | None = None
    last_process: str | None = None
    recent_targets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "connections_total": self.connections_total,
            "active_connections": self.active_connections,
            "bytes_up": self.bytes_up,
            "bytes_down": self.bytes_down,
            "last_seen_at": self.last_seen_at,
            "last_seen_epoch": self.last_seen_epoch,
            "last_target": self.last_target,
            "last_pid": self.last_pid,
            "last_process": self.last_process,
            "recent_targets": self.recent_targets[:6],
        }


class HubState:
    def __init__(self) -> None:
        self.started_at = now_iso()
        self.started_epoch = time.time()
        # Fast lane: optional SSH forward to a second proxy (off by default)
        self.fast_lane_enabled: bool = FAST_LANE_ENABLED
        self.fast_lane_reason: str = FAST_LANE_REASON
        self.fast_pid: int | None = None
        self.fast_running: bool = False
        self.fast_restarts: int = 0
        self.fast_last_error: str | None = None
        # Bulk lane: local naive.exe
        self.naive_pid: int | None = None
        self.naive_running: bool = False
        self.naive_restarts: int = 0
        self.naive_last_error: str | None = None
        self.upstream_host: str = ""

        self.clients: dict[str, ClientStats] = {
            "cli": ClientStats(),
            "desktop_app": ClientStats(),
            "antigravity_app": ClientStats(),
            "antigravity_cli": ClientStats(),
            "other": ClientStats(),
            "probe": ClientStats(),
        }
        self.connections: collections.deque[dict] = collections.deque(maxlen=40)
        self._conn_seq = 0
        self.last_probe: dict | None = None
        self.last_probe_antigravity: dict | None = None
        self.env_snapshot: dict = {}
        self.lock = threading.Lock()

    def record_conn_start(self, kind: str, pid: int | None, exe_name: str, target: str, method: str, route: str, fallback_reason: str | None = None) -> dict:
        with self.lock:
            self._conn_seq += 1
            st = self.clients.get(kind) or self.clients["other"]
            st.connections_total += 1
            st.active_connections += 1
            st.last_seen_at = now_iso()
            st.last_seen_epoch = time.time()
            st.last_target = target
            st.last_pid = pid
            st.last_process = exe_name
            if target and target not in st.recent_targets:
                st.recent_targets.insert(0, target)
                del st.recent_targets[6:]
            elif target in st.recent_targets:
                st.recent_targets.remove(target)
                st.recent_targets.insert(0, target)

            rec = {
                "id": self._conn_seq,
                "time": st.last_seen_at,
                "kind": kind,
                "route": route,
                "fallback_reason": fallback_reason,
                "pid": pid,
                "process": exe_name,
                "method": method,
                "target": target,
                "status": "active",
                "bytes_up": 0,
                "bytes_down": 0,
                "duration_ms": 0,
                "_start": time.monotonic(),
            }
            self.connections.appendleft(rec)
            return rec

    def record_conn_bytes(self, kind: str, rec: dict, up: int = 0, down: int = 0) -> None:
        with self.lock:
            st = self.clients.get(kind) or self.clients["other"]
            st.bytes_up += up
            st.bytes_down += down
            rec["bytes_up"] += up
            rec["bytes_down"] += down

    def record_conn_end(self, kind: str, rec: dict, status: str = "closed") -> None:
        with self.lock:
            st = self.clients.get(kind) or self.clients["other"]
            st.active_connections = max(0, st.active_connections - 1)
            rec["status"] = status
            rec["duration_ms"] = int((time.monotonic() - rec["_start"]) * 1000)


STATE = HubState()


# ---------------------------------------------------------------------------
# Host environment & process inspector
# ---------------------------------------------------------------------------


def _read_registry_value(root, subkey: str, name: str, default=None):
    try:
        with winreg.OpenKey(root, subkey) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return val
    except OSError:
        return default


def inspect_host_environment() -> dict:
    proxy_enable = _read_registry_value(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        "ProxyEnable",
        0,
    )
    proxy_server = _read_registry_value(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        "ProxyServer",
        "",
    )

    global_proxy_vars: list[str] = []
    for scope_name, root, subkey in [
        ("User", winreg.HKEY_CURRENT_USER, r"Environment"),
        ("Machine", winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]:
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            val = _read_registry_value(root, subkey, var, "")
            if val:
                global_proxy_vars.append(f"{scope_name}.{var}")

    user_path = str(_read_registry_value(winreg.HKEY_CURRENT_USER, r"Environment", "Path", "") or "")
    path_parts = [p.strip().rstrip("\\").lower() for p in user_path.split(";") if p.strip()]
    expected_bin = str((BASE_DIR / "bin")).rstrip("\\").lower()
    npm_dir = str((pathlib.Path(os.environ.get("APPDATA", "")) / "npm")).rstrip("\\").lower()
    bin_idx = path_parts.index(expected_bin) if expected_bin in path_parts else -1
    npm_idx = path_parts.index(npm_dir) if npm_dir in path_parts else -1
    path_ok = bin_idx >= 0 and (npm_idx == -1 or bin_idx < npm_idx)

    codex_dir = pathlib.Path(os.environ.get("USERPROFILE", "")) / ".codex"
    cfg_path = codex_dir / "config.toml"
    shell_exclude_ok = False
    if cfg_path.exists():
        try:
            cfg_txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
            shell_exclude_ok = "[shell_environment_policy]" in cfg_txt and "HTTPS_PROXY" in cfg_txt
        except OSError:
            pass

    auth_path = codex_dir / "auth.json"
    auth_info = {
        "exists": False,
        "last_refresh": None,
        "rt_sha8": None,
    }
    if auth_path.exists():
        try:
            raw = json.loads(auth_path.read_text(encoding="utf-8"))
            rt = str((raw.get("tokens") or {}).get("refresh_token") or "")
            sha8 = hashlib.sha256(rt.encode("utf-8")).hexdigest()[:8] if rt else None
            auth_info = {
                "exists": True,
                "last_refresh": raw.get("last_refresh"),
                "rt_sha8": sha8,
            }
        except Exception:
            auth_info["exists"] = True

    desktop_procs: list[dict] = []
    cli_procs: list[dict] = []
    tree = snapshot_process_tree()
    chatgpt_pids = [pid for pid, (_ppid, name) in tree.items() if name.lower() == "chatgpt.exe"]
    antigravity_exe_pids = [pid for pid, (_ppid, name) in tree.items() if name.lower() == "antigravity.exe"]
    antigravity_ls_pids: list[int] = []
    agy_cli_pids: list[int] = []
    for pid, (_ppid, name) in tree.items():
        lname = name.lower()
        if lname == "codex.exe":
            ep = get_process_image_path(pid)
            epl = ep.lower()
            if ep and "openai.codex" not in epl and "codex-runtimes" not in epl and "app-server-daemon" not in epl:
                cli_procs.append({"pid": pid, "path": ep})
        elif lname == "language_server.exe":
            ep = get_process_image_path(pid).lower()
            if "programs\\antigravity\\" in ep:
                antigravity_ls_pids.append(pid)
        elif lname in ("agy.exe", "agy"):
            agy_cli_pids.append(pid)

    if chatgpt_pids:
        try:
            ps_cmd = (
                "$res=@();"
                "Get-CimInstance Win32_Process -Filter \"Name='ChatGPT.exe'\" -EA SilentlyContinue | ForEach-Object {"
                "  $cl=[string]$_.CommandLine;"
                "  if($cl -and ($cl -notmatch '--type=')){"
                "    $res += @{pid=[int]$_.ProcessId; proxied=($cl -match '--proxy-server=http://127\\.0\\.0\\.1:10811')}"
                "  }"
                "};"
                "$res | ConvertTo-Json -Compress -Depth 3"
            )
            out = subprocess.check_output(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                text=True,
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            if out:
                parsed = json.loads(out)
                desktop_procs = parsed if isinstance(parsed, list) else [parsed]
        except Exception:
            desktop_procs = [{"pid": chatgpt_pids[0], "proxied": False}]

    if not desktop_procs:
        desktop_mode = "stopped"
    elif all(p.get("proxied") for p in desktop_procs):
        desktop_mode = "proxied"
    else:
        desktop_mode = "direct_warning"

    # Antigravity IDE (Antigravity.exe main process; child processes use --type=).
    antigravity_procs: list[dict] = []
    if antigravity_exe_pids:
        try:
            ag_ps_cmd = (
                "$res=@();"
                "Get-CimInstance Win32_Process -Filter \"Name='Antigravity.exe'\" -EA SilentlyContinue | ForEach-Object {"
                "  $cl=[string]$_.CommandLine;"
                "  if($cl -and ($cl -notmatch '--type=|--import=|main\\.mjs')){"
                "    $res += @{pid=[int]$_.ProcessId; proxied=($cl -match '--proxy-server=http://127\\.0\\.0\\.1:10811')}"
                "  }"
                "};"
                "$res | ConvertTo-Json -Compress -Depth 3"
            )
            out = subprocess.check_output(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ag_ps_cmd],
                text=True,
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            if out:
                parsed = json.loads(out)
                antigravity_procs = parsed if isinstance(parsed, list) else [parsed]
        except Exception:
            antigravity_procs = [{"pid": antigravity_exe_pids[0], "proxied": False}]

    if not antigravity_procs:
        antigravity_mode = "stopped"
    elif all(p.get("proxied") for p in antigravity_procs):
        antigravity_mode = "proxied"
    else:
        antigravity_mode = "direct_warning"

    antigravity_installed = (
        pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "antigravity" / "Antigravity.exe"
    ).exists()

    return {
        "checked_at": now_iso(),
        "wininet_proxy_enabled": bool(proxy_enable),
        "wininet_proxy_server": str(proxy_server or ""),
        "global_proxy_vars": global_proxy_vars,
        "path_wrapper_ok": path_ok,
        "shell_policy_exclude_ok": shell_exclude_ok,
        "auth": auth_info,
        "desktop_app_mode": desktop_mode,
        "desktop_app_pids": [p.get("pid") for p in desktop_procs],
        "cli_running_pids": [p.get("pid") for p in cli_procs],
        "antigravity_installed": antigravity_installed,
        "antigravity_app_mode": antigravity_mode,
        "antigravity_app_pids": [p.get("pid") for p in antigravity_procs],
        "antigravity_ls_pids": sorted(antigravity_ls_pids),
        "antigravity_cli_pids": sorted(agy_cli_pids),
    }


def run_upstream_probe() -> dict:
    """Actively probe auth.openai.com via 127.0.0.1:10811 (no model tokens spent)."""
    t0 = time.monotonic()
    res = {
        "checked_at": now_iso(),
        "url": PROBE_URL,
        "ok": False,
        "http_status": None,
        "latency_ms": None,
        "error": None,
    }
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(
                {
                    "http": f"http://{LISTEN_HOST}:{LISTEN_PORT}",
                    "https": f"http://{LISTEN_HOST}:{LISTEN_PORT}",
                }
            )
        )
        req = urllib.request.Request(PROBE_URL, headers={"User-Agent": "codex-local-proxy-probe/1.0"})
        with opener.open(req, timeout=12) as resp:
            resp.read(256)
            res["http_status"] = int(resp.status)
            res["ok"] = 200 <= resp.status < 400
    except Exception as exc:
        res["error"] = str(exc)
    res["latency_ms"] = int((time.monotonic() - t0) * 1000)
    with STATE.lock:
        STATE.last_probe = res
    return res


def run_antigravity_probe() -> dict:
    """Actively probe the Antigravity Cloud Code backend via 127.0.0.1:10811.

    The root normally answers 404; any HTTP status < 500 proves the proxy +
    TLS path is alive and spends no model quota / tokens.
    """
    t0 = time.monotonic()
    res = {
        "checked_at": now_iso(),
        "url": ANTIGRAVITY_PROBE_URL,
        "ok": False,
        "http_status": None,
        "latency_ms": None,
        "error": None,
    }
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(
                {
                    "http": f"http://{LISTEN_HOST}:{LISTEN_PORT}",
                    "https": f"http://{LISTEN_HOST}:{LISTEN_PORT}",
                }
            )
        )
        req = urllib.request.Request(ANTIGRAVITY_PROBE_URL, headers={"User-Agent": "agent-local-proxy-probe/1.0"})
        try:
            with opener.open(req, timeout=12) as resp:
                resp.read(256)
                res["http_status"] = int(resp.status)
                res["ok"] = 200 <= resp.status < 400
        except urllib.error.HTTPError as exc:
            res["http_status"] = int(exc.code)
            res["ok"] = exc.code < 500
    except Exception as exc:
        res["error"] = str(exc)
    res["latency_ms"] = int((time.monotonic() - t0) * 1000)
    with STATE.lock:
        STATE.last_probe_antigravity = res
    return res


def run_initial_probes() -> None:
    run_upstream_probe()
    run_antigravity_probe()


def env_inspector_loop(stop_evt: threading.Event) -> None:
    while not stop_evt.is_set():
        try:
            snap = inspect_host_environment()
            with STATE.lock:
                STATE.env_snapshot = snap
        except Exception as exc:
            print(f"[inspector] error: {exc}", flush=True)
        stop_evt.wait(4.0)


# ---------------------------------------------------------------------------
# Child managers (optional fast-lane SSH forward + local naive bulk-lane, shared Job Object)
# ---------------------------------------------------------------------------


def sanitize_log_line(line: str) -> str:
    return CREDENTIAL_RE.sub(r"\1://<redacted>@", line)


class UpstreamSupervisor:
    def __init__(self, stop_evt: threading.Event) -> None:
        self.stop_evt = stop_evt
        self.job = create_kill_on_close_job()
        self.fast_proc: subprocess.Popen | None = None
        self.naive_proc: subprocess.Popen | None = None

    def start(self) -> None:
        if NAIVE_CFG.exists():
            cfg = json.loads(NAIVE_CFG.read_text(encoding="utf-8"))
            proxy_url = str(cfg.get("proxy") or "")
            STATE.upstream_host = proxy_url.rsplit("@", 1)[-1] if "@" in proxy_url else proxy_url

        enabled, reason = configure_fast_lane()
        if enabled:
            print(f"[fast-lane] enabled: {reason}", flush=True)
            threading.Thread(target=self._supervise_fast_ssh, name="fast-lane-supervisor", daemon=True).start()
        else:
            print(f"[fast-lane] disabled: {reason}; every host goes through local naive.exe (:{BULK_UPSTREAM_PORT})", flush=True)
        if NAIVE_EXE.exists() and NAIVE_CFG.exists():
            threading.Thread(target=self._supervise_naive, name="naive-supervisor", daemon=True).start()
        else:
            print("[naive] naive.exe or naive.json missing; bulk lane disabled", flush=True)

    def _supervise_fast_ssh(self) -> None:
        ssh_host = (os.environ.get(FAST_SSH_HOST_ENV) or "").strip()
        remote_port = (os.environ.get(FAST_SSH_REMOTE_PORT_ENV) or str(FAST_REMOTE_PROXY_PORT)).strip() or str(FAST_REMOTE_PROXY_PORT)
        cmd = [
            "ssh",
            "-N",
            "-T",
            "-o", "BatchMode=yes",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            "-o", "ExitOnForwardFailure=yes",
            "-L", f"{FAST_UPSTREAM_HOST}:{FAST_UPSTREAM_PORT}:127.0.0.1:{remote_port}",
            ssh_host,
        ]
        backoff = 3.0
        while not self.stop_evt.is_set():
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(BASE_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                assign_proc_to_job(self.job, proc)
                self.fast_proc = proc
                launched_at = time.time()
                with STATE.lock:
                    STATE.fast_pid = proc.pid
                    STATE.fast_running = True
                    STATE.fast_last_error = None
                print(
                    f"[fast-lane] started pid={proc.pid} tunnel={FAST_UPSTREAM_HOST}:{FAST_UPSTREAM_PORT} -> {ssh_host}:127.0.0.1:{remote_port}",
                    flush=True,
                )
                if proc.stdout:
                    for raw_line in proc.stdout:
                        line = sanitize_log_line(raw_line.rstrip())
                        if line:
                            print(f"[fast-lane] {line}", flush=True)
                rc = proc.wait()
                with STATE.lock:
                    STATE.fast_running = False
                    STATE.fast_pid = None
                    if not self.stop_evt.is_set():
                        STATE.fast_restarts += 1
                        STATE.fast_last_error = f"exited with code {rc}"
                if not self.stop_evt.is_set():
                    if time.time() - launched_at > 60.0:
                        backoff = 3.0
                    print(f"[fast-lane] exited rc={rc}; reconnecting in {backoff:.0f}s...", flush=True)
                    self.stop_evt.wait(backoff)
                    backoff = min(backoff * 2, 30.0)
            except Exception as exc:
                with STATE.lock:
                    STATE.fast_running = False
                    STATE.fast_pid = None
                    STATE.fast_last_error = str(exc)
                print(f"[fast-lane] spawn error: {exc}; retrying in {backoff:.0f}s...", flush=True)
                self.stop_evt.wait(backoff)
                backoff = min(backoff * 2, 30.0)

    def _supervise_naive(self) -> None:
        while not self.stop_evt.is_set():
            try:
                proc = subprocess.Popen(
                    [str(NAIVE_EXE), str(NAIVE_CFG)],
                    cwd=str(BASE_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                assign_proc_to_job(self.job, proc)
                self.naive_proc = proc
                with STATE.lock:
                    STATE.naive_pid = proc.pid
                    STATE.naive_running = True
                    STATE.naive_last_error = None
                print(f"[naive] started pid={proc.pid} bulk_listen={BULK_UPSTREAM_HOST}:{BULK_UPSTREAM_PORT}", flush=True)
                if proc.stdout:
                    for raw_line in proc.stdout:
                        line = sanitize_log_line(raw_line.rstrip())
                        if line:
                            print(f"[naive] {line}", flush=True)
                rc = proc.wait()
                with STATE.lock:
                    STATE.naive_running = False
                    STATE.naive_pid = None
                    if not self.stop_evt.is_set():
                        STATE.naive_restarts += 1
                        STATE.naive_last_error = f"exited with code {rc}"
                if not self.stop_evt.is_set():
                    print(f"[naive] exited rc={rc}; restarting in 2s...", flush=True)
                    self.stop_evt.wait(2.0)
            except Exception as exc:
                with STATE.lock:
                    STATE.naive_running = False
                    STATE.naive_pid = None
                    STATE.naive_last_error = str(exc)
                print(f"[naive] spawn error: {exc}; retrying in 3s...", flush=True)
                self.stop_evt.wait(3.0)

    def stop(self) -> None:
        for proc in (self.fast_proc, self.naive_proc):
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        if self.job:
            kernel32.CloseHandle(self.job)
            self.job = None


# ---------------------------------------------------------------------------
# Async HTTP Proxy + Localhost Dashboard server on 127.0.0.1:10811
# ---------------------------------------------------------------------------


def build_status_payload() -> dict:
    with STATE.lock:
        conns = [{k: v for k, v in c.items() if not k.startswith("_")} for c in STATE.connections]
        return {
            "service": {
                "name": "agent-local-proxy",
                "started_at": STATE.started_at,
                "uptime_sec": int(time.time() - STATE.started_epoch),
                "hub_pid": os.getpid(),
                "listen": f"{LISTEN_HOST}:{LISTEN_PORT}",
                "fast_lane": (
                    f"{FAST_UPSTREAM_HOST}:{FAST_UPSTREAM_PORT} (ssh {os.environ.get(FAST_SSH_HOST_ENV, '').strip()} -> remote proxy)"
                    if FAST_LANE_ENABLED else FAST_LANE_REASON
                ),
                "bulk_lane": f"{BULK_UPSTREAM_HOST}:{BULK_UPSTREAM_PORT} (local naive.exe)",
                "upstream_node": STATE.upstream_host,
                "fast_lane_enabled": STATE.fast_lane_enabled,
                "fast_lane_reason": STATE.fast_lane_reason,
                "fast_running": STATE.fast_running,
                "fast_pid": STATE.fast_pid,
                "fast_restarts": STATE.fast_restarts,
                "fast_last_error": STATE.fast_last_error,
                "naive_running": STATE.naive_running,
                "naive_pid": STATE.naive_pid,
                "naive_restarts": STATE.naive_restarts,
                "naive_last_error": STATE.naive_last_error,
            },
            "probe": STATE.last_probe,
            "probe_antigravity": STATE.last_probe_antigravity,
            "clients": {k: v.to_dict() for k, v in STATE.clients.items()},
            "environment": STATE.env_snapshot,
            "connections": conns,
        }


def make_http_response(status: str, content_type: str, body: bytes) -> bytes:
    headers = (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Cache-Control: no-store\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode("ascii")
    return headers + body


async def handle_dashboard_request(method: str, path: str, writer: asyncio.StreamWriter) -> None:
    clean_path = path.split("?", 1)[0]
    if method == "GET" and clean_path in ("/", "/index.html"):
        try:
            body = DASHBOARD_HTML.read_bytes()
            writer.write(make_http_response("200 OK", "text/html; charset=utf-8", body))
        except OSError as exc:
            writer.write(make_http_response("500 Internal Server Error", "text/plain; charset=utf-8", str(exc).encode()))
    elif method == "GET" and clean_path == "/healthz":
        ok = STATE.fast_running or STATE.naive_running
        body = json.dumps(
            {"ok": ok, "fast_running": STATE.fast_running, "naive_running": STATE.naive_running, "time": now_iso()}
        ).encode("utf-8")
        writer.write(make_http_response("200 OK" if ok else "503 Service Unavailable", "application/json; charset=utf-8", body))
    elif method == "GET" and clean_path == "/api/status":
        body = json.dumps(build_status_payload(), ensure_ascii=False).encode("utf-8")
        writer.write(make_http_response("200 OK", "application/json; charset=utf-8", body))
    elif method == "POST" and clean_path == "/api/probe":
        openai_res, ag_res = await asyncio.gather(
            asyncio.to_thread(run_upstream_probe),
            asyncio.to_thread(run_antigravity_probe),
        )
        body = json.dumps({"openai": openai_res, "antigravity": ag_res}, ensure_ascii=False).encode("utf-8")
        writer.write(make_http_response("200 OK", "application/json; charset=utf-8", body))
    else:
        writer.write(make_http_response("404 Not Found", "application/json; charset=utf-8", b'{"error":"not_found"}'))
    await writer.drain()


async def pipe_stream(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    kind: str,
    rec: dict,
    direction: str,
) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
            if direction == "up":
                STATE.record_conn_bytes(kind, rec, up=len(chunk))
            else:
                STATE.record_conn_bytes(kind, rec, down=len(chunk))
    except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError, OSError):
        pass
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except Exception:
            pass


async def connect_reply(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, head: bytes) -> bytes:
    writer.write(head)
    await writer.drain()
    return await reader.readuntil(b"\r\n\r\n")


async def open_upstream_for_target(target: str, head: bytes) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, str, bytes, str | None]:
    prefer_fast = FAST_LANE_ENABLED and should_use_fast_lane(target)
    if prefer_fast:
        candidates = [
            ("fast", FAST_UPSTREAM_HOST, FAST_UPSTREAM_PORT),
            ("local-fallback", BULK_UPSTREAM_HOST, BULK_UPSTREAM_PORT),
        ]
    elif FAST_LANE_ENABLED:
        candidates = [
            ("local", BULK_UPSTREAM_HOST, BULK_UPSTREAM_PORT),
            ("fast-fallback", FAST_UPSTREAM_HOST, FAST_UPSTREAM_PORT),
        ]
    else:
        # No fast lane on this machine: single candidate, no connection attempt
        # (and no ECONNREFUSED latency) against a tunnel that will never exist.
        candidates = [("local", BULK_UPSTREAM_HOST, BULK_UPSTREAM_PORT)]

    last_err: Exception | None = None
    reason = None
    for route_name, host, port in candidates:
        w = None
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5.0)
            set_tcp_nodelay(w)
            reply = b""
            if head:
                reply = await asyncio.wait_for(connect_reply(r, w, head), timeout=10.0)
                status = re.match(rb"HTTP/1\.[01] (\d{3})\b", reply)
                if not status or status[1] in (b"502", b"503", b"504"):
                    reason = f"CONNECT {int(status[1])}" if status else "CONNECT 响应无效"
                    raise OSError("upstream CONNECT failed")
            return r, w, route_name, reply, reason
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
            if w is not None:
                w.close()
            if isinstance(exc, asyncio.TimeoutError):
                reason = "CONNECT 超时" if w is not None else "连接超时"
            elif isinstance(exc, asyncio.IncompleteReadError):
                reason = "CONNECT 提前断开"
            elif isinstance(exc, asyncio.LimitOverrunError):
                reason = "CONNECT 响应头过长"
            elif reason is None:
                reason = "CONNECT 失败" if w is not None else "代理连接失败"
            last_err = exc
    raise OSError("no upstream proxy available") from last_err


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    set_tcp_nodelay(writer)
    peer = writer.get_extra_info("peername")
    peer_port = peer[1] if isinstance(peer, tuple) and len(peer) >= 2 else 0
    up_writer: asyncio.StreamWriter | None = None
    rec: dict | None = None
    kind = "other"

    try:
        header_buf = b""
        while b"\r\n\r\n" not in header_buf:
            chunk = await asyncio.wait_for(reader.read(8192), timeout=30.0)
            if not chunk:
                return
            header_buf += chunk
            if len(header_buf) > 65536:
                writer.write(make_http_response("431 Request Header Fields Too Large", "text/plain", b"headers too large"))
                await writer.drain()
                return

        sep = header_buf.index(b"\r\n\r\n")
        head_bytes = header_buf[: sep + 4]
        rest_bytes = header_buf[sep + 4 :]

        first_line = head_bytes.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
        parts = first_line.split(" ")
        if len(parts) < 2:
            return
        method, target = parts[0].upper(), parts[1]

        if method != "CONNECT" and target.startswith("/"):
            await handle_dashboard_request(method, target, writer)
            return

        # Fast cached PID lookup (<0.5ms on cache hit) in parallel with upstream connect
        pid = await asyncio.to_thread(lookup_tcp_client_pid, peer_port, LISTEN_PORT)
        cls_task = asyncio.create_task(asyncio.to_thread(classify_pid, pid))
        up_task = asyncio.create_task(open_upstream_for_target(target, head_bytes if method == "CONNECT" else b""))
        (kind, exe_name, _exe_path), (up_reader, up_writer, route, reply, reason) = await asyncio.gather(cls_task, up_task)

        display_target = target
        if method != "CONNECT" and "://" in target:
            display_target = target.split("://", 1)[1].split("/", 1)[0]

        rec = STATE.record_conn_start(kind, pid, exe_name, display_target, method, route, reason)

        if reply:
            writer.write(reply)
            await writer.drain()
            STATE.record_conn_bytes(kind, rec, down=len(reply))
            if not reply.split()[1].startswith(b"2"):
                await asyncio.wait_for(pipe_stream(up_reader, writer, kind, rec, "down"), timeout=10.0)
                STATE.record_conn_end(kind, rec, "error")
                rec = None
                return
        else:
            up_writer.write(head_bytes)
        if rest_bytes:
            up_writer.write(rest_bytes)
        await up_writer.drain()
        STATE.record_conn_bytes(kind, rec, up=len(head_bytes) + len(rest_bytes))

        t_up = asyncio.create_task(pipe_stream(reader, up_writer, kind, rec, "up"))
        t_down = asyncio.create_task(pipe_stream(up_reader, writer, kind, rec, "down"))
        await asyncio.gather(t_up, t_down, return_exceptions=True)
        STATE.record_conn_end(kind, rec, "closed")
        rec = None
    except asyncio.TimeoutError:
        if rec is not None:
            STATE.record_conn_end(kind, rec, "timeout")
            rec = None
    except OSError:
        if rec is not None:
            STATE.record_conn_end(kind, rec, "error")
            rec = None
        try:
            writer.write(make_http_response("502 Bad Gateway", "text/plain", b"upstream proxy unavailable"))
            await writer.drain()
        except Exception:
            pass
    finally:
        if rec is not None:
            STATE.record_conn_end(kind, rec, "closed")
        if up_writer is not None:
            try:
                up_writer.close()
                await up_writer.wait_closed()
            except Exception:
                pass
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def wait_for_port(host: str, port: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r, w = await asyncio.open_connection(host, port)
            w.close()
            await w.wait_closed()
            return True
        except OSError:
            await asyncio.sleep(0.15)
    return False


async def main_async() -> None:
    stop_evt = threading.Event()
    sup = UpstreamSupervisor(stop_evt)
    sup.start()

    inspector = threading.Thread(target=env_inspector_loop, args=(stop_evt,), name="env-inspector", daemon=True)
    inspector.start()

    loop = asyncio.get_running_loop()
    async_stop = asyncio.Event()

    def _request_shutdown(*_args) -> None:
        stop_evt.set()
        loop.call_soon_threadsafe(async_stop.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _request_shutdown)
        except (ValueError, OSError):
            pass

    if FAST_LANE_ENABLED:
        fast_ok, bulk_ok = await asyncio.gather(
            wait_for_port(FAST_UPSTREAM_HOST, FAST_UPSTREAM_PORT, timeout_s=6.0),
            wait_for_port(BULK_UPSTREAM_HOST, BULK_UPSTREAM_PORT, timeout_s=4.0),
        )
        print(f"[hub] fast_lane(ssh:{FAST_UPSTREAM_PORT})={fast_ok} | bulk_lane(local-naive:{BULK_UPSTREAM_PORT})={bulk_ok}", flush=True)
    else:
        bulk_ok = await wait_for_port(BULK_UPSTREAM_HOST, BULK_UPSTREAM_PORT, timeout_s=4.0)
        print(f"[hub] fast_lane=disabled ({FAST_LANE_REASON}) | bulk_lane(local-naive:{BULK_UPSTREAM_PORT})={bulk_ok}", flush=True)

    server = await asyncio.start_server(handle_client, LISTEN_HOST, LISTEN_PORT)
    print(f"[hub] proxy & dashboard listening on http://{LISTEN_HOST}:{LISTEN_PORT}/", flush=True)

    threading.Thread(target=run_initial_probes, name="initial-probe", daemon=True).start()

    try:
        await async_stop.wait()
    finally:
        print("[hub] shutting down...", flush=True)
        stop_evt.set()
        server.close()
        await server.wait_closed()
        sup.stop()
        print("[hub] stopped cleanly.", flush=True)


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    # Terminal/PyLot sessions may have started before a setx-style env var was
    # written to HKCU\Environment; merge it in so a restart picks it up.
    for _var in (FAST_LANE_ENV, FAST_SSH_HOST_ENV, FAST_SSH_REMOTE_PORT_ENV):
        if not os.environ.get(_var):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as _key:
                    _val, _ = winreg.QueryValueEx(_key, _var)
                if _val:
                    os.environ[_var] = str(_val)
            except OSError:
                pass
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        pass
