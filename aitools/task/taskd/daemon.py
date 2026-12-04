"""taskd 守护进程：拉起 worker、看心跳、恢复孤儿、内存降级。"""

# taskd — 长任务托管（落盘 / 断点续跑 / 可查 / 内存降级）
# 作者：Little Code Sauce（小代码酱）· MIT · 2026
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import traceback

import common
import store

ENTRY = os.path.abspath(os.path.join(os.path.dirname(__file__), "taskd.py"))

class Daemon:
    def __init__(self) -> None:
        self.home = common.home()
        self.cfg = common.load_config()
        self.con = None
        self.children: dict[int, tuple[subprocess.Popen, str]] = {}
        self.stopping = False
        self.degraded = False

    # ---------------- 生命周期 ----------------
    def run(self) -> int:
        common.ensure_dirs()
        store.init(self.home)
        lockf = open(os.path.join(self.home, "daemon.lock"), "a+")
        try:
            fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("taskd daemon already running", file=sys.stderr)
            return 1
        try:
            os.setsid()
        except OSError:
            pass
        self.con = store.connect(self.home)
        self.write_pidfile()
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        store.event(self.con, "*", "daemon-start", f"pid={os.getpid()} home={self.home}")
        try:
            self.recover()
            while not self.stopping:
                self.reap()
                self.propagate_cancel()
                self.memory_guard()
                self.schedule()
                time.sleep(0.4)
        except Exception:
            traceback.print_exc()
        finally:
            self.shutdown()
        return 0

    def _stop(self, *_) -> None:
        self.stopping = True

    def write_pidfile(self) -> None:
        pidfile = os.path.join(self.home, "daemon.json")
        tmp = pidfile + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "pgid": os.getpgrp(),
                       "started": time.time(), "home": self.home}, f)
        os.replace(tmp, pidfile)

    # ---------------- 恢复 ----------------
    def recover(self) -> None:
        rows = self.con.execute(
            "SELECT * FROM tasks WHERE state IN ('running','resuming','paused')").fetchall()
        for r in rows:
            tid = r["id"]
            killed = self.kill_orphan(r["pid"], r["pid_start"])
            if r["state"] == "paused" and r["paused_by"] == "user":
                store.update(self.con, tid, pid=None, last_heartbeat=None)
                store.event(self.con, tid, "paused-hold", "daemon restart, kept paused by user")
                continue
            store.update_guarded(
                self.con, tid, r["state"],
                state="queued", pid=None, last_heartbeat=None, paused_by=None,
                progress_text="recovered, will resume from checkpoint",
            )
            store.event(self.con, tid, "recovered",
                        f"previous run (pid {r['pid']}) lost, {'killed' if killed else 'gone'}")
            print(f"recover {tid}: requeue (checkpoint kept)", flush=True)

    def kill_orphan(self, pid, start_ticks) -> bool:
        if not common.same_process(pid, start_ticks):
            return False
        try:
            os.kill(pid, signal.SIGCONT)
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return False
        for _ in range(20):
            if not common.pid_alive(pid):
                return True
            time.sleep(0.05)
        return True

    # ---------------- 调度 ----------------
    def running_count(self) -> int:
        row = self.con.execute(
            "SELECT COUNT(*) c FROM tasks WHERE state IN ('running','resuming')").fetchone()
        return int(row["c"])

    def schedule(self) -> None:
        cap = int(self.cfg["max_workers"])
        if self.running_count() >= cap:
            return
        sql = "SELECT * FROM tasks WHERE state='queued'"
        args: list = []
        if self.degraded:
            sql += " AND critical=1"
        sql += " ORDER BY priority ASC, created_at ASC LIMIT ?"
        args.append(cap - self.running_count())
        rows = self.con.execute(sql, args).fetchall()
        for r in rows:
            if self.running_count() >= cap:
                break
            self.spawn(r)

    def spawn(self, row) -> None:
        tid = row["id"]
        run_no = int(row["run_no"] or 0) + 1
        claimed = store.update_guarded(
            self.con, tid, "queued", state="running", run_no=run_no,
            pid=None, last_heartbeat=store.now(), paused_by=None,
            started_at=row["started_at"] or store.now(),
        )
        if not claimed:
            return
        log = os.path.join(self.home, "logs", f"{tid}.log")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        fh = open(log, "ab")
        env = os.environ.copy()
        env["TASKD_HOME"] = self.home
        try:
            proc = subprocess.Popen(
                [sys.executable, ENTRY, "_worker", tid],
                stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                cwd=self.home, env=env,
            )
        except Exception as e:
            fh.close()
            store.update(self.con, tid, state="queued", last_error=f"spawn failed: {e}")
            store.event(self.con, tid, "spawn-error", str(e))
            return
        finally:
            try:
                fh.close()
            except Exception:
                pass
        self.children[proc.pid] = (proc, tid)
        store.update_guarded(
            self.con, tid, "running", pid=proc.pid,
            pid_start=common.proc_starttime(proc.pid), last_heartbeat=store.now(),
        )
        store.event(self.con, tid, "start", f"run {run_no} pid {proc.pid}")
        print(f"spawn {tid} pid={proc.pid} run={run_no}", flush=True)

    # ---------------- 回收 ----------------
    def reap(self) -> None:
        for pid, (proc, tid) in list(self.children.items()):
            rc = proc.poll()
            if rc is None:
                continue
            del self.children[pid]
            row = store.get(self.con, tid)
            if row is None:
                continue
            st = row["state"]
            if st in ("running", "resuming"):
                attempts = int(row["attempts"] or 0) + 1
                if rc == 0:
                    store.update(self.con, tid, state="done", progress=1.0,
                                 progress_text="done", finished_at=store.now(),
                                 pid=None, last_heartbeat=store.now())
                elif attempts < int(self.cfg["max_attempts"]):
                    store.update_guarded(
                        self.con, tid, st, state="queued", attempts=attempts,
                        pid=None, progress_text="worker died, retrying",
                        last_error=f"worker exited rc={rc}",
                    )
                    store.event(self.con, tid, "retry", f"worker exited rc={rc}, attempt {attempts}")
                else:
                    store.update_guarded(
                        self.con, tid, st, state="failed", attempts=attempts,
                        finished_at=store.now(), pid=None,
                        last_error=f"worker exited rc={rc} after {attempts} attempts",
                    )
                    store.event(self.con, tid, "failed", f"worker exited rc={rc}")
            elif st == "queued":
                store.update(self.con, tid, pid=None)
            # canceled / paused 等状态不改

    # ---------------- 取消传递 ----------------
    def propagate_cancel(self) -> None:
        for pid, (proc, tid) in list(self.children.items()):
            row = store.get(self.con, tid)
            if row is not None and row["state"] == "canceled":
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    # ---------------- 内存 ----------------
    def memory_guard(self) -> None:
        flag = os.path.exists(os.path.join(self.home, "pressure.on"))
        avail = common.mem_available_mb()
        low = flag or (avail is not None and avail < self.cfg["mem_low_mb"])
        high = (not flag) and (avail is None or avail > self.cfg["mem_high_mb"])
        if low and not self.degraded:
            self.degraded = True
            store.meta_set(self.con, "degraded", {"on": True, "ts": store.now(),
                                                  "avail_mb": avail, "simulated": flag})
            store.event(self.con, "*", "degrade",
                        f"mem_available={avail}MB low<{self.cfg['mem_low_mb']}MB simulated={flag}")
            paused = 0
            for row in self.con.execute(
                    "SELECT * FROM tasks WHERE state='running' AND critical=0").fetchall():
                if row["pid"] and common.pid_alive(row["pid"]):
                    try:
                        os.kill(row["pid"], signal.SIGSTOP)
                    except ProcessLookupError:
                        continue
                    store.update(self.con, row["id"], state="paused", paused_by="memory")
                    store.event(self.con, row["id"], "paused", "memory pressure: paused non-critical")
                    paused += 1
            print(f"degraded: paused {paused} task(s), avail={avail}MB", flush=True)
        elif self.degraded and high:
            self.degraded = False
            store.meta_set(self.con, "degraded", {"on": False, "ts": store.now(),
                                                  "avail_mb": avail})
            store.event(self.con, "*", "recover", f"mem_available={avail}MB recovered")
            for row in self.con.execute(
                    "SELECT * FROM tasks WHERE state='paused' AND paused_by='memory'").fetchall():
                if row["pid"] and common.pid_alive(row["pid"]):
                    try:
                        os.kill(row["pid"], signal.SIGCONT)
                    except ProcessLookupError:
                        continue
                store.update(self.con, row["id"], state="running", paused_by=None)
                store.event(self.con, row["id"], "resumed", "memory recovered: resumed")
            print(f"recovered: avail={avail}MB", flush=True)

    # ---------------- 退出 ----------------
    def shutdown(self) -> None:
        store.event(self.con, "*", "daemon-stop", "graceful shutdown")
        for pid, (proc, tid) in list(self.children.items()):
            try:
                os.kill(pid, signal.SIGCONT)
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.time() + 5
        while time.time() < deadline and self.children:
            self.reap()
            time.sleep(0.1)
        for pid, (proc, tid) in list(self.children.items()):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            store.update_any(self.con, tid, ("running", "paused"), state="queued", pid=None,
                             progress_text="daemon stopped, will resume")
        try:
            os.unlink(os.path.join(self.home, "daemon.json"))
        except OSError:
            pass
        print("daemon stopped", flush=True)

def main() -> int:
    return Daemon().run()

if __name__ == "__main__":
    sys.exit(main())
