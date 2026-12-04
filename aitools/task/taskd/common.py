"""taskd 公共设施：路径、配置、进程身份、内存读数。"""

# taskd — 长任务托管（落盘 / 断点续跑 / 可查 / 内存降级）
# 作者：Little Code Sauce（小代码酱）· MIT · 2026
from __future__ import annotations

import json
import os
import time

DEFAULT_HOME = "/root/aitools/task/taskd/state"
PROG = "taskd"

def home() -> str:
    return os.path.abspath(os.path.expanduser(os.environ.get("TASKD_HOME") or DEFAULT_HOME))

def path(*parts: str) -> str:
    return os.path.join(home(), *parts)

def ensure_dirs() -> None:
    for sub in ("", "logs", "parts", "artifacts"):
        os.makedirs(os.path.join(home(), sub), exist_ok=True)

DEFAULT_CONFIG = {
    "max_workers": 2,
    "mem_low_mb": 512,
    "mem_high_mb": 900,
    "stale_seconds": 45,
    "max_attempts": 3,
    "checkpoint_seconds": 0.5,
}

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = path("config.json")
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                user = json.load(f)
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if k in cfg})
        except Exception:
            pass
    env_map = {
        "TASKD_MAX_WORKERS": ("max_workers", int),
        "TASKD_MEM_LOW_MB": ("mem_low_mb", int),
        "TASKD_MEM_HIGH_MB": ("mem_high_mb", int),
        "TASKD_STALE_SECONDS": ("stale_seconds", int),
        "TASKD_MAX_ATTEMPTS": ("max_attempts", int),
    }
    for env, (key, cast) in env_map.items():
        raw = os.environ.get(env)
        if raw:
            try:
                cfg[key] = cast(raw)
            except ValueError:
                pass
    return cfg

# ---------- 进程身份 ----------

def proc_starttime(pid: int | None) -> int | None:
    """读 /proc/<pid>/stat 第 22 字段，用来防 pid 复用误杀。"""
    if not pid:
        return None
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            data = f.read()
        # comm 可能带空格和右括号，从最后一个 ')' 之后切
        rest = data[data.rfind(")") + 2:].split()
        return int(rest[19])
    except Exception:
        return None

def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

def same_process(pid: int | None, start_ticks: int | None) -> bool:
    if not pid_alive(pid):
        return False
    if start_ticks is None:
        return True
    return proc_starttime(pid) == start_ticks

# ---------- 内存 ----------

def mem_available_mb() -> float | None:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:
        return None
    return None

# ---------- 格式化 ----------

def fmt_bytes(n: float | int | None) -> str:
    if n is None:
        return "-"
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"

def fmt_dur(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    s = max(0, int(seconds))
    if seconds < 10:
        return f"{max(0.0, seconds):.1f}s"
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"

def fmt_ts(ts: float | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
