"""taskd 的 worker：真正干活、按检查点续跑、把进度写回账本。

四种任务：
  download  HTTP 断点续传（Range），.part 文件大小即断点
  infer     逐步推理模拟，已完成的步数落盘
  steps     一串 shell 命令，按步检查点（崩在哪步就从哪步重来）
  shell     单条命令，不可检查点，重启后从头跑
"""

# taskd — 长任务托管（落盘 / 断点续跑 / 可查 / 内存降级）
# 作者：Little Code Sauce（小代码酱）· MIT · 2026
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

import common
import store

CHUNK = 1024 * 1024

class Canceled(Exception):
    pass

class Interrupted(Exception):
    pass

class Ctl:
    """worker 与账本之间的唯一通道：心跳、进度、检查点、取消检查。"""

    def __init__(self, con, task: dict, home: str):
        self.con = con
        self.tid = task["id"]
        self.kind = task["kind"]
        self.task = task
        self.home = home
        self.base_elapsed = float(task.get("elapsed") or 0.0)
        self.seg_start = time.time()
        self.last_write = 0.0
        self.progress = float(task.get("progress") or 0.0)
        self.text = task.get("progress_text") or ""
        self.cp = task.get("checkpoint") or {}

    # --- 路径 ---
    def path(self, sub: str, name: str) -> str:
        d = os.path.join(self.home, sub)
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    def log_path(self) -> str:
        return os.path.join(self.home, "logs", f"{self.tid}.log")

    # --- 心跳 / 进度 ---
    def report(self, progress=None, text=None, checkpoint=None, force=False) -> None:
        if progress is not None:
            self.progress = max(0.0, min(1.0, float(progress)))
        if text is not None:
            self.text = text
        if checkpoint is not None:
            self.cp = checkpoint
        t = time.time()
        interval = 0.5
        if not force and (t - self.last_write) < interval:
            return
        self.last_write = t
        row = store.get(self.con, self.tid)
        if row is not None and row["state"] == "canceled":
            raise Canceled()
        store.update(
            self.con, self.tid,
            progress=self.progress,
            progress_text=self.text,
            checkpoint=self.cp,
            elapsed=self.base_elapsed + (t - self.seg_start),
            last_heartbeat=t,
            pid=os.getpid(),
        )

    def log(self, msg: str) -> None:
        print(f"[taskd] {msg}", flush=True)

    def elapsed(self) -> float:
        return self.base_elapsed + (time.time() - self.seg_start)

# ---------------------------------------------------------------- download

def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]

def _size_of(p: str) -> int:
    try:
        return os.path.getsize(p)
    except OSError:
        return 0

def _finalize(ctl: Ctl, spec: dict, part: str, total: int) -> dict:
    size = _size_of(part)
    if total and size != total:
        raise RuntimeError(f"size mismatch: got {size}, want {total}")
    digest = None
    want = (spec.get("sha256") or "").lower()
    if want:
        h = hashlib.sha256()
        with open(part, "rb") as f:
            for block in iter(lambda: f.read(CHUNK), b""):
                h.update(block)
        digest = h.hexdigest()
        if digest != want:
            raise RuntimeError(f"sha256 mismatch: got {digest}, want {want}")
    out = os.path.abspath(os.path.expanduser(spec["output"]))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    os.replace(part, out)
    ctl.log(f"download complete -> {out} ({size} bytes)")
    return {"output": out, "bytes": size, "sha256": digest}

def _download_once(ctl: Ctl, spec: dict, part: str, st: dict) -> None:
    url = spec["url"]
    offset = st["offset"]
    headers = {"User-Agent": "taskd/1.0", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and st["total"] and offset == st["total"]:
            return
        raise
    with resp:
        code = resp.getcode()
        if offset and code == 200:
            # 服务器不认 Range：只能从头来，明确记事件
            ctl.log("server ignored Range, restarting from byte 0")
            store.event(ctl.con, ctl.tid, "resume-unsupported", "server returned 200 to a Range request")
            offset = 0
            st["offset"] = 0
            st["total"] = 0
            open(part, "wb").close()
        if code == 206 and offset:
            cr = resp.headers.get("Content-Range") or ""
            try:
                st["total"] = int(cr.rsplit("/", 1)[1])
            except Exception:
                pass
            ctl.log(f"resume at byte {offset}")
        elif not st["total"]:
            cl = resp.headers.get("Content-Length")
            if cl:
                st["total"] = offset + int(cl)
        total = int(st["total"] or 0)
        clen = resp.headers.get("Content-Length")
        if total and clen and int(clen) != total - offset:
            # 头里的总量可能来自 200 响应，按 206 的 Content-Range 修正
            pass
        flags = os.O_WRONLY | os.O_CREAT
        if offset == 0:
            flags |= os.O_TRUNC
        fd = os.open(part, flags, 0o644)
        try:
            os.lseek(fd, offset, os.SEEK_SET)
            while True:
                ctl.report()
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                _write_all(fd, chunk)
                offset += len(chunk)
                st["offset"] = offset
                if total:
                    pct = offset / total
                    text = f"{common.fmt_bytes(offset)} / {common.fmt_bytes(total)} ({pct * 100:.1f}%)"
                else:
                    pct = 0.0
                    text = f"{common.fmt_bytes(offset)} / ?"
                ctl.report(progress=pct, text=text,
                           checkpoint={"offset": offset, "total": total})
            os.fsync(fd)
        finally:
            os.close(fd)

def run_download(ctl: Ctl, spec: dict) -> dict:
    part = ctl.path("parts", f"{ctl.tid}.part")
    total = int(spec.get("size") or 0)
    st = {"offset": _size_of(part), "total": total}
    if st["total"] and st["offset"] > st["total"]:
        open(part, "wb").close()
        st["offset"] = 0
    if st["total"] and st["offset"] == st["total"]:
        return _finalize(ctl, spec, part, st["total"])
    attempt = 0
    while True:
        try:
            _download_once(ctl, spec, part, st)
            break
        except (Canceled, Interrupted):
            raise
        except Exception as e:  # 网络抖动：保留 .part，指数退避重试
            attempt += 1
            msg = f"{type(e).__name__}: {e}"
            store.update(ctl.con, ctl.tid, last_error=msg)
            ctl.log(f"attempt {attempt} failed: {msg}")
            if attempt >= 5:
                raise
            time.sleep(min(2 * attempt, 8))
    total = int(st["total"] or _size_of(part))
    return _finalize(ctl, spec, part, total)

# ---------------------------------------------------------------- infer

def run_infer(ctl: Ctl, spec: dict) -> dict:
    total = int(spec.get("steps") or 0)
    if total <= 0:
        raise ValueError("infer needs steps > 0")
    secs = float(spec.get("step_seconds") or 0.05)
    out = ctl.path("artifacts", f"{ctl.tid}.jsonl")
    done = sum(1 for _ in open(out, "rb")) if os.path.exists(out) else 0
    ctl.log(f"infer resume: {done}/{total} steps already done")
    if done:
        ctl.report(progress=done / total, text=f"step {done}/{total}",
                   checkpoint={"step": done}, force=True)
    with open(out, "a", encoding="utf-8") as f:
        for i in range(done, total):
            time.sleep(secs)
            f.write(json.dumps({"step": i, "ts": round(time.time(), 3)}) + "\n")
            f.flush()
            ctl.report(progress=(i + 1) / total, text=f"step {i + 1}/{total}",
                       checkpoint={"step": i + 1})
    return {"steps": total, "output": out}

# ---------------------------------------------------------------- steps

def run_steps(ctl: Ctl, spec: dict) -> dict:
    steps = spec.get("steps") or []
    if not steps:
        raise ValueError("steps task has no steps")
    cwd = spec.get("cwd") or None
    idx = int((ctl.cp or {}).get("index") or 0)
    ctl.log(f"steps resume at {idx}/{len(steps)}")
    for i in range(idx, len(steps)):
        item = steps[i]
        cmd = item if isinstance(item, str) else item.get("cmd", "")
        step_cwd = (item.get("cwd") if isinstance(item, dict) else None) or cwd
        ctl.report(progress=i / len(steps), text=f"step {i + 1}/{len(steps)}: {cmd[:60]}",
                   checkpoint={"index": i}, force=True)
        ctl.log(f"$ {cmd}")
        r = subprocess.run(cmd, shell=True, cwd=step_cwd, capture_output=True, text=True)
        if r.stdout:
            ctl.log(r.stdout.rstrip()[-4000:])
        if r.stderr:
            ctl.log(r.stderr.rstrip()[-4000:])
        if r.returncode != 0:
            raise RuntimeError(f"step {i + 1} exit {r.returncode}: {(r.stderr or r.stdout or '')[-400:]}")
        ctl.report(progress=(i + 1) / len(steps), text=f"step {i + 1}/{len(steps)} done",
                   checkpoint={"index": i + 1}, force=True)
    return {"steps": len(steps)}

# ---------------------------------------------------------------- shell

def run_shell(ctl: Ctl, spec: dict) -> dict:
    cmd = spec["cmd"]
    cwd = spec.get("cwd") or None
    ctl.log(f"$ {cmd}")
    ctl.report(progress=0.05, text="running shell", force=True)
    r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        ctl.log(r.stdout.rstrip()[-4000:])
    if r.stderr:
        ctl.log(r.stderr.rstrip()[-4000:])
    if r.returncode != 0:
        raise RuntimeError(f"exit {r.returncode}: {(r.stderr or r.stdout or '')[-400:]}")
    return {"exit": r.returncode}

RUNNERS = {
    "download": run_download,
    "infer": run_infer,
    "steps": run_steps,
    "shell": run_shell,
}

# ---------------------------------------------------------------- worker entry

def _on_term(signum, frame):
    raise Interrupted(f"signal {signum}")

def worker_main(tid: str) -> int:
    home = common.home()
    store.init(home)
    con = store.connect(home)
    row = store.get(con, tid)
    if row is None:
        print(f"no such task: {tid}", file=sys.stderr)
        return 2
    task = dict(row)
    try:
        task["spec"] = json.loads(task["spec"] or "{}")
    except Exception:
        task["spec"] = {}
    try:
        task["checkpoint"] = json.loads(task["checkpoint"] or "{}")
    except Exception:
        task["checkpoint"] = {}

    os.makedirs(os.path.join(home, "logs"), exist_ok=True)
    logf = open(os.path.join(home, "logs", f"{tid}.log"), "ab", buffering=0)
    os.dup2(logf.fileno(), 1)
    os.dup2(logf.fileno(), 2)
    print(f"\n=== worker pid={os.getpid()} kind={task['kind']} run={task['run_no'] + 1} "
          f"{time.strftime('%Y-%m-%d %H:%M:%S')} ===", flush=True)

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    ctl = Ctl(con, task, home)
    runner = RUNNERS.get(task["kind"])
    try:
        if runner is None:
            raise ValueError(f"unknown kind: {task['kind']}")
        result = runner(ctl, task["spec"]) or {}
        cur = store.get(con, tid)
        if cur is not None and cur["state"] == "canceled":
            ctl.log("canceled by user")
            return 2
        store.update(
            con, tid,
            state="done", progress=1.0, progress_text="done",
            checkpoint=ctl.cp, finished_at=store.now(), elapsed=ctl.elapsed(),
            last_error=None, pid=None, last_heartbeat=store.now(),
            output=json.dumps(result, ensure_ascii=False),
        )
        store.event(con, tid, "done", json.dumps(result, ensure_ascii=False))
        ctl.log("done")
        return 0
    except Canceled:
        store.update(con, tid, state="canceled", finished_at=store.now(),
                     elapsed=ctl.elapsed(), pid=None, last_heartbeat=store.now())
        store.event(con, tid, "canceled", "canceled by user")
        return 2
    except Interrupted as e:
        # 被要求停（daemon 优雅退出 / 内存降级之后的停止）：保住检查点，回到队列
        cur = store.get(con, tid)
        if cur is not None and cur["state"] == "canceled":
            return 2
        store.update_guarded(
            con, tid, "running", state="queued", pid=None,
            elapsed=ctl.elapsed(), last_heartbeat=store.now(),
            progress=ctl.progress, progress_text="interrupted, will resume",
            checkpoint=ctl.cp,
        )
        store.event(con, tid, "interrupted", str(e))
        ctl.log(f"interrupted: {e}")
        return 3
    except Exception as e:
        traceback.print_exc()
        msg = f"{type(e).__name__}: {e}"
        cur = store.get(con, tid)
        if cur is not None and cur["state"] == "canceled":
            return 2
        store.update(con, tid, state="failed", finished_at=store.now(),
                     elapsed=ctl.elapsed(), last_error=msg, pid=None,
                     last_heartbeat=store.now())
        store.event(con, tid, "failed", msg)
        ctl.log(f"failed: {msg}")
        return 1
