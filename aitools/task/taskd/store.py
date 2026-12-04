"""taskd 账本：所有任务状态、检查点、事件都落 SQLite，进程内存只做缓存。"""

# taskd — 长任务托管（落盘 / 断点续跑 / 可查 / 内存降级）
# 作者：Little Code Sauce（小代码酱）· MIT · 2026
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time

TERMINAL = ("done", "failed", "canceled")
ACTIVE = ("queued", "running", "paused", "resuming")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS tasks(
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        name TEXT,
        spec TEXT NOT NULL,
        state TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 5,
        critical INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        started_at REAL,
        finished_at REAL,
        elapsed REAL NOT NULL DEFAULT 0,
        progress REAL NOT NULL DEFAULT 0,
        progress_text TEXT,
        checkpoint TEXT,
        output TEXT,
        pid INTEGER,
        pid_start INTEGER,
        run_no INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        last_heartbeat REAL,
        paused_by TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS events(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL,
        ts REAL NOT NULL,
        kind TEXT NOT NULL,
        message TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, seq)",
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)",
]

JSON_FIELDS = ("spec", "checkpoint")
EDITABLE = {
    "state", "name", "priority", "critical", "started_at", "finished_at",
    "elapsed", "progress", "progress_text", "checkpoint", "output",
    "pid", "pid_start", "run_no", "attempts", "last_error",
    "last_heartbeat", "paused_by",
}

def now() -> float:
    return time.time()

def db_path(home: str) -> str:
    return os.path.join(home, "tasks.db")

def connect(home: str, readonly: bool = False) -> sqlite3.Connection:
    p = db_path(home)
    if readonly:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=15, isolation_level=None)
    else:
        con = sqlite3.connect(p, timeout=15, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=15000")
    return con

def init(home: str) -> None:
    os.makedirs(home, exist_ok=True)
    con = connect(home)
    try:
        for stmt in SCHEMA:
            con.execute(stmt)
    finally:
        con.close()

def new_id() -> str:
    return "t" + time.strftime("%m%d%H%M%S") + secrets.token_hex(2)

def _encode(field: str, value):
    if field in JSON_FIELDS and value is not None and not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value

def create(con, kind: str, spec: dict, name: str | None = None,
           priority: int = 5, critical: bool = False) -> str:
    tid = new_id()
    ts = now()
    con.execute(
        "INSERT INTO tasks(id,kind,name,spec,state,priority,critical,created_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (tid, kind, name, _encode("spec", spec), "queued", int(priority),
         1 if critical else 0, ts, ts),
    )
    event(con, tid, "created", f"kind={kind} priority={priority} critical={int(critical)}")
    return tid

def update(con, tid: str, **fields) -> int:
    sets, vals = [], []
    for k, v in fields.items():
        if k not in EDITABLE:
            raise KeyError(f"bad task field: {k}")
        sets.append(f"{k}=?")
        vals.append(_encode(k, v))
    if not sets:
        return 0
    sets.append("updated_at=?")
    vals.append(now())
    vals.append(tid)
    cur = con.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", vals)
    return cur.rowcount

def update_guarded(con, tid: str, guard_state: str, **fields) -> int:
    """只在当前状态匹配时才改，避免和 worker 的终态写入互相覆盖。"""
    sets, vals = [], []
    for k, v in fields.items():
        if k not in EDITABLE:
            raise KeyError(f"bad task field: {k}")
        sets.append(f"{k}=?")
        vals.append(_encode(k, v))
    if not sets:
        return 0
    sets.append("updated_at=?")
    vals.append(now())
    vals.extend([tid, guard_state])
    cur = con.execute(
        f"UPDATE tasks SET {', '.join(sets)} WHERE id=? AND state=?", vals)
    return cur.rowcount

def update_any(con, tid: str, states: tuple, **fields) -> int:
    """状态落在给定集合里才更新（用于 running/paused 同时收尾）。"""
    sets, vals = [], []
    for k, v in fields.items():
        if k not in EDITABLE:
            raise KeyError(f"bad task field: {k}")
        sets.append(f"{k}=?")
        vals.append(_encode(k, v))
    if not sets:
        return 0
    sets.append("updated_at=?")
    vals.append(now())
    vals.extend([tid, *states])
    marks = ",".join("?" * len(states))
    cur = con.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=? AND state IN ({marks})", vals)
    return cur.rowcount

def get(con, tid: str):
    return con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()

def view(row) -> dict:
    d = dict(row)
    for f in JSON_FIELDS:
        raw = d.get(f)
        if raw:
            try:
                d[f] = json.loads(raw)
            except Exception:
                d[f] = {}
    d["checkpoint"] = d.get("checkpoint") or {}
    base = d.get("elapsed") or 0.0
    hb = d.get("last_heartbeat")
    if d["state"] == "running" and hb:
        base += max(0.0, now() - hb)
    d["elapsed"] = round(base, 2)
    d["progress_pct"] = round((d.get("progress") or 0.0) * 100, 1)
    return d

def all_tasks(con, states: tuple | None = None, limit: int = 200) -> list[dict]:
    if states:
        q = "SELECT * FROM tasks WHERE state IN (%s) ORDER BY created_at DESC LIMIT ?" % ",".join("?" * len(states))
        rows = con.execute(q, (*states, limit)).fetchall()
    else:
        rows = con.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [view(r) for r in rows]

def event(con, tid: str, kind: str, message: str | None = None) -> None:
    con.execute("INSERT INTO events(task_id,ts,kind,message) VALUES(?,?,?,?)",
                (tid, now(), kind, (message or "")[:2000]))

def events(con, tid: str, limit: int = 50) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM events WHERE task_id=? ORDER BY seq DESC LIMIT ?", (tid, limit)
    ).fetchall()
    return [dict(r) for r in reversed(rows)]

def meta_set(con, key: str, value) -> None:
    con.execute("INSERT INTO meta(key,value) VALUES(?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)))

def meta_get(con, key: str, default=None):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return default
