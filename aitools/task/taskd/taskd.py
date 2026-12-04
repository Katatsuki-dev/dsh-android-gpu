#!/usr/bin/env python3
"""taskd — 任务托管：长任务落盘、断点续跑、可查询、可降级。

用法见 `taskd --help` 或同目录 README.md。
"""

# taskd — 长任务托管（落盘 / 断点续跑 / 可查 / 内存降级）
# 作者：Little Code Sauce（小代码酱）· MIT · 2026
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common  # noqa: E402
import store  # noqa: E402

ENTRY = os.path.realpath(__file__)

# ---------------------------------------------------------------- helpers

def _daemon_info() -> dict:
    p = common.path("daemon.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def daemon_alive() -> bool:
    info = _daemon_info()
    return bool(info.get("pid")) and common.pid_alive(info.get("pid"))

def ensure_daemon(quiet: bool = False) -> bool:
    if daemon_alive():
        return True
    common.ensure_dirs()
    store.init(common.home())
    log = open(common.path("daemon.log"), "ab")
    try:
        subprocess.Popen(
            [sys.executable, ENTRY, "_daemon"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True, cwd=common.home(),
        )
    finally:
        log.close()
    for _ in range(60):
        if daemon_alive():
            if not quiet:
                print(f"daemon started pid={_daemon_info().get('pid')}")
            return True
        time.sleep(0.1)
    print("daemon failed to start, see state/daemon.log", file=sys.stderr)
    return False

def stop_daemon() -> bool:
    info = _daemon_info()
    pid = info.get("pid")
    if not pid or not common.pid_alive(pid):
        print("daemon not running")
        _clean_pidfile()
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _clean_pidfile()
        return True
    for _ in range(100):
        if not common.pid_alive(pid):
            break
        time.sleep(0.1)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    _clean_pidfile()
    print("daemon stopped")
    return True

def _clean_pidfile() -> None:
    try:
        os.unlink(common.path("daemon.json"))
    except OSError:
        pass

def open_db(readonly: bool = False):
    store.init(common.home())
    return store.connect(common.home(), readonly=readonly)

def fmt_status(t: dict) -> str:
    lines = []
    lines.append(f"id        {t['id']}")
    lines.append(f"name      {t.get('name') or '-'}")
    lines.append(f"kind      {t['kind']}  state={t['state']}")
    pct = t.get("progress_pct")
    lines.append(f"progress  {pct}%  {t.get('progress_text') or ''}".rstrip())
    lines.append(f"elapsed   {common.fmt_dur(t.get('elapsed'))}")
    lines.append(f"pid       {t.get('pid') or '-'}  run={t.get('run_no')}")
    cp = t.get("checkpoint") or {}
    if cp:
        lines.append(f"checkpoint {json.dumps(cp, ensure_ascii=False)[:300]}")
    if t.get("last_error"):
        lines.append(f"last_error {t['last_error']}")
    if t.get("output"):
        lines.append(f"output    {str(t['output'])[:300]}")
    lines.append(f"created   {common.fmt_ts(t.get('created_at'))}  "
                 f"finished {common.fmt_ts(t.get('finished_at'))}")
    return "\n".join(lines)

def get_task_or_die(con, tid: str) -> dict:
    row = store.get(con, tid)
    if row is None:
        # 支持唯一前缀
        rows = con.execute("SELECT * FROM tasks WHERE id LIKE ?", (tid + "%",)).fetchall()
        if len(rows) == 1:
            row = rows[0]
    if row is None:
        print(f"no such task: {tid}", file=sys.stderr)
        raise SystemExit(2)
    return store.view(row)

# ---------------------------------------------------------------- commands

def cmd_submit(args) -> int:
    if args.kind == "download":
        if not (args.url and args.output):
            print("download 需要 --url 与 --output", file=sys.stderr)
            return 2
        spec = {"url": args.url,
                "output": os.path.abspath(os.path.expanduser(args.output))}
        if args.sha256:
            spec["sha256"] = args.sha256.strip().lower()
        if args.size:
            spec["size"] = int(args.size)
        default_name = os.path.basename(spec["output"])
    elif args.kind == "infer":
        if not args.steps:
            print("infer 需要 --steps", file=sys.stderr)
            return 2
        spec = {"steps": int(args.steps), "step_seconds": float(args.step_seconds)}
        default_name = f"infer-{args.steps}steps"
    elif args.kind == "steps":
        if not args.step:
            print("steps 需要至少一个 --step", file=sys.stderr)
            return 2
        spec = {"steps": list(args.step)}
        if args.cwd:
            spec["cwd"] = os.path.abspath(os.path.expanduser(args.cwd))
        default_name = f"steps-{len(args.step)}"
    else:  # shell
        if not args.cmd:
            print("shell 需要 --cmd", file=sys.stderr)
            return 2
        spec = {"cmd": args.cmd}
        if args.cwd:
            spec["cwd"] = os.path.abspath(os.path.expanduser(args.cwd))
        default_name = args.cmd[:48]
    con = open_db()
    tid = store.create(con, args.kind, spec, args.name or default_name,
                       priority=args.priority, critical=args.critical)
    task = store.view(store.get(con, tid))
    if not ensure_daemon(quiet=True):
        return 1
    print(tid)
    if args.json:
        print(json.dumps(task, ensure_ascii=False, indent=2))
    else:
        print(f"submitted {tid} ({args.kind}) -> {task['state']}")
    if args.wait:
        return cmd_wait(argparse.Namespace(id=tid, timeout=args.timeout,
                                           json=args.json, quiet=False))
    return 0

def cmd_list(args) -> int:
    con = open_db()
    states = tuple(args.state.split(",")) if args.state else None
    tasks = store.all_tasks(con, states, limit=args.limit)
    if args.json:
        print(json.dumps(tasks, ensure_ascii=False, indent=2))
        return 0
    if not tasks:
        print("(no tasks)")
        return 0
    print(f"{'ID':<16} {'KIND':<9} {'STATE':<9} {'PROGRESS':>8} {'ELAPSED':>8}  NAME")
    for t in tasks:
        print(f"{t['id']:<16} {t['kind']:<9} {t['state']:<9} "
              f"{t['progress_pct']:>7.1f}% {common.fmt_dur(t['elapsed']):>8}  {t.get('name') or ''}")
    return 0

def cmd_status(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    if args.json:
        print(json.dumps(t, ensure_ascii=False, indent=2))
    else:
        print(fmt_status(t))
    return 0

def cmd_events(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    evs = store.events(con, t["id"], limit=args.limit)
    if args.json:
        print(json.dumps(evs, ensure_ascii=False, indent=2))
        return 0
    for e in evs:
        print(f"{common.fmt_ts(e['ts'])}  {e['kind']:<16} {e.get('message') or ''}")
    return 0

def cmd_log(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    p = common.path("logs", f"{t['id']}.log")
    if not os.path.exists(p):
        print("(no log yet)")
        return 0
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        data = f.readlines()
    tail = data[-args.lines:] if args.lines else data
    print("".join(tail), end="")
    return 0

def cmd_wait(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    deadline = time.time() + args.timeout if args.timeout else None
    last = None
    while True:
        t = get_task_or_die(con, t["id"])
        if args.json:
            last = t
        else:
            line = f"{t['state']:<9} {t['progress_pct']:>5.1f}%  {t.get('progress_text') or ''}"
            if line != last:
                print(line, flush=True)
                last = line
        if t["state"] in store.TERMINAL:
            break
        if deadline and time.time() > deadline:
            print(f"timeout waiting for {t['id']}", file=sys.stderr)
            return 3
        time.sleep(0.4)
    if args.json:
        print(json.dumps(last or t, ensure_ascii=False, indent=2))
    else:
        print(f"[{t['state']}] {t['id']}")
        if t.get("last_error"):
            print(f"last_error: {t['last_error']}")
    return 0 if t["state"] == "done" else 1

def cmd_cancel(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    if t["state"] in store.TERMINAL:
        print(f"already {t['state']}")
        return 0
    store.update(con, t["id"], state="canceled", finished_at=store.now(),
                 paused_by=None)
    store.event(con, t["id"], "cancel-request", "canceled by user")
    if t.get("pid") and common.pid_alive(t["pid"]):
        try:
            os.kill(t["pid"], signal.SIGCONT)
            os.kill(t["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    print(f"canceled {t['id']}")
    return 0

def cmd_pause(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    if t["state"] not in ("running", "queued"):
        print(f"cannot pause in state {t['state']}")
        return 1
    if t.get("pid") and common.pid_alive(t["pid"]):
        try:
            os.kill(t["pid"], signal.SIGSTOP)
        except ProcessLookupError:
            pass
    n = store.update_guarded(con, t["id"], "running", state="paused",
                             paused_by="user", progress_text="paused by user")
    if not n:
        n = store.update_guarded(con, t["id"], "queued", state="paused",
                                 paused_by="user", progress_text="paused by user")
    if not n:
        print(f"pause race: task is now {get_task_or_die(con, t['id'])['state']}")
        return 1
    store.event(con, t["id"], "paused", "paused by user")
    print(f"paused {t['id']}")
    return 0

def cmd_resume(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    if t["state"] in store.TERMINAL:
        print(f"already {t['state']}")
        return 1
    if t["state"] == "paused" and t.get("pid") and common.pid_alive(t["pid"]):
        try:
            os.kill(t["pid"], signal.SIGCONT)
        except ProcessLookupError:
            pass
        store.update_guarded(con, t["id"], "paused", state="running", paused_by=None)
        store.event(con, t["id"], "resumed", "resumed by user")
        print(f"resumed {t['id']}")
        return 0
    store.update_guarded(con, t["id"], "paused", state="queued", paused_by=None,
                         pid=None, progress_text="resumed by user, waiting for worker")
    store.event(con, t["id"], "resumed", "requeued by user")
    ensure_daemon(quiet=True)
    print(f"requeued {t['id']}")
    return 0

def cmd_rm(args) -> int:
    con = open_db()
    t = get_task_or_die(con, args.id)
    if t["state"] not in store.TERMINAL:
        print("只能删除已完成/失败/取消的任务（先 cancel）", file=sys.stderr)
        return 1
    con.execute("DELETE FROM tasks WHERE id=?", (t["id"],))
    con.execute("DELETE FROM events WHERE task_id=?", (t["id"],))
    print(f"removed {t['id']}")
    return 0

def cmd_daemon(args) -> int:
    if args.action == "start":
        common.ensure_dirs()
        store.init(common.home())
        if daemon_alive():
            print(f"daemon already running pid={_daemon_info().get('pid')}")
            return 0
        return 0 if ensure_daemon() else 1
    if args.action == "stop":
        return 0 if stop_daemon() else 1
    if args.action == "foreground":
        import daemon as daemon_mod
        return daemon_mod.main()
    # status
    common.ensure_dirs()
    store.init(common.home())
    info = _daemon_info()
    alive = daemon_alive()
    con = open_db()
    counts = dict(con.execute(
        "SELECT state, COUNT(*) c FROM tasks GROUP BY state").fetchall())
    print(f"daemon    {'running' if alive else 'stopped'} pid={info.get('pid') or '-'}")
    print(f"home      {common.home()}")
    print(f"mem_avail {common.mem_available_mb()} MB  "
          f"degraded={store.meta_get(con, 'degraded', {}).get('on', False)}")
    print("tasks     " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "(none)"))
    return 0

def cmd_pressure(args) -> int:
    flag = common.path("pressure.on")
    if args.action == "on":
        open(flag, "w").close()
        ensure_daemon(quiet=True)
        print("pressure flag ON（模拟内存紧张，非关键任务会被暂停）")
    elif args.action == "off":
        try:
            os.unlink(flag)
        except OSError:
            pass
        print("pressure flag OFF")
    else:
        print("ON" if os.path.exists(flag) else "OFF")
    return 0

def cmd_serve(args) -> int:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse

    class Handler(BaseHTTPRequestHandler):
        def _send(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = urlparse(self.path).path.rstrip("/") or "/"
            con = store.connect(common.home(), readonly=True)
            try:
                if p == "/health":
                    return self._send({"ok": True, "daemon": daemon_alive()})
                if p == "/tasks":
                    return self._send(store.all_tasks(con))
                if p.startswith("/tasks/"):
                    tid = p.split("/")[-1]
                    row = store.get(con, tid)
                    return self._send(store.view(row)) if row else self._send(
                        {"error": "not found"}, 404)
                if p.startswith("/events/"):
                    tid = p.split("/")[-1]
                    return self._send(store.events(con, tid, 100))
                return self._send({"error": "not found"}, 404)
            except Exception as e:
                return self._send({"error": str(e)}, 500)
            finally:
                con.close()

        def log_message(self, fmt, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"taskd api on http://127.0.0.1:{args.port}  (read-only)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0

def cmd_doctor(args) -> int:
    print(f"home       {common.home()}")
    print(f"python     {sys.version.split()[0]}")
    print(f"daemon     {'running' if daemon_alive() else 'stopped'}")
    print(f"mem_avail  {common.mem_available_mb()} MB")
    print(f"cfg        {json.dumps(common.load_config(), ensure_ascii=False)}")
    con = open_db()
    print(f"journal    {con.execute('PRAGMA journal_mode').fetchone()[0]}")
    print(f"tasks      {con.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]}")
    print(f"pressure   {'ON' if os.path.exists(common.path('pressure.on')) else 'OFF'}")
    return 0

# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="taskd", description="任务托管：落盘、续跑、可查、可降级")
    sub = ap.add_subparsers(dest="cmd")

    d = sub.add_parser("daemon", help="守护进程")
    d.add_argument("action", nargs="?", default="status",
                   choices=["start", "stop", "status", "foreground"])
    d.set_defaults(func=cmd_daemon)

    s = sub.add_parser("submit", help="提交任务")
    s.add_argument("--kind", required=True, choices=["download", "infer", "steps", "shell"])
    s.add_argument("--name")
    s.add_argument("--priority", type=int, default=5)
    s.add_argument("--critical", action="store_true", help="内存降级时也不暂停")
    s.add_argument("--json", action="store_true")
    s.add_argument("--wait", action="store_true")
    s.add_argument("--timeout", type=float, default=0)
    s.add_argument("--url")
    s.add_argument("--output")
    s.add_argument("--sha256")
    s.add_argument("--size", type=int)
    s.add_argument("--steps", type=int)
    s.add_argument("--step-seconds", type=float, default=0.05)
    s.add_argument("--step", action="append", help="steps 任务的一条命令，可重复")
    s.add_argument("--cmd")
    s.add_argument("--cwd")
    s.set_defaults(func=cmd_submit)

    l = sub.add_parser("list", help="列出任务")
    l.add_argument("--state", help="逗号分隔的状态过滤")
    l.add_argument("--limit", type=int, default=50)
    l.add_argument("--json", action="store_true")
    l.set_defaults(func=cmd_list)

    for name, fn, helptext in (
        ("status", cmd_status, "任务状态/已用时间/进度/最后错误"),
        ("wait", cmd_wait, "等任务结束"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("id")
        p.add_argument("--json", action="store_true")
        if name == "wait":
            p.add_argument("--timeout", type=float, default=0)
        p.set_defaults(func=fn)

    e = sub.add_parser("events", help="任务事件流水")
    e.add_argument("id")
    e.add_argument("--limit", type=int, default=50)
    e.add_argument("--json", action="store_true")
    e.set_defaults(func=cmd_events)

    lg = sub.add_parser("log", help="任务日志尾部")
    lg.add_argument("id")
    lg.add_argument("--lines", type=int, default=80)
    lg.set_defaults(func=cmd_log)

    for name, fn in (("cancel", cmd_cancel), ("pause", cmd_pause),
                     ("resume", cmd_resume), ("rm", cmd_rm)):
        p = sub.add_parser(name, help=name)
        p.add_argument("id")
        p.set_defaults(func=fn)

    pr = sub.add_parser("pressure", help="模拟/查看内存压力")
    pr.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    pr.set_defaults(func=cmd_pressure)

    sv = sub.add_parser("serve", help="只读 HTTP 查询接口")
    sv.add_argument("--port", type=int, default=17350)
    sv.set_defaults(func=cmd_serve)

    doc = sub.add_parser("doctor", help="环境自检")
    doc.set_defaults(func=cmd_doctor)
    return ap

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "_worker":
        import runners
        return runners.worker_main(argv[1])
    if argv and argv[0] == "_daemon":
        import daemon as daemon_mod
        return daemon_mod.main()
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)

if __name__ == "__main__":
    sys.exit(main())
