#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeInject 服务端语义镜像（与 InjectService.java 逐步对齐）。

模式（CTRL 指令切换，仅测试用）:
  ok                 一切正常
  nosettext          不支持 ACTION_SET_TEXT —— 必须靠剪贴板降级成功
  nopaste            ACTION_PASTE 不可用 —— 只能走 SET_TEXT
  truncate:N         输入框有长度过滤，两条路都被截到 N 字
  nofocus            没有焦点输入框
  unreadable         getText() 读不出来（append 必须报错，不能瞎覆盖）
"""
import base64
import json
import os
import socket
import sys
import threading

PORT = int(os.environ.get("TI_PORT", "17311"))
TOKEN = os.environ.get("TI_TOKEN", "testtoken")
CHUNK = 2000

state = {"text": "", "mode": "ok"}


def split(s, size):
    out, i = [], 0
    while i < len(s):
        end = min(i + size, len(s))
        if end < len(s) and 0xDC00 <= ord(s[end]) <= 0xDFFF:
            end -= 1
        out.append(s[i:end])
        i = end
    return out or [""]


def set_text(v):
    m = state["mode"]
    if m == "nofocus" or m == "nosettext":
        return False
    if m.startswith("truncate:"):
        state["text"] = v[: int(m.split(":")[1])]
        return True
    state["text"] = v
    return True


def paste_replace(v):
    m = state["mode"]
    if m == "nofocus" or m == "nopaste":
        return False
    if m.startswith("truncate:"):
        state["text"] = v[: int(m.split(":")[1])]
        return True
    state["text"] = v
    return True


def write_and_verify(want):
    if set_text(want) and state["text"] == want:
        return None
    if paste_replace(want) and state["text"] == want:
        return None
    return "MISMATCH at=0 want=%d got=%d" % (len(want), len(state["text"]))


def inject(mode, text, submit):
    if state["mode"] == "nofocus":
        return "NOFOCUS"

    if mode == "replace":
        target = text
    elif mode == "append":
        if state["mode"] == "unreadable":
            return "ERR unreadable-append"
        target = state["text"] + text
    elif mode == "clear":
        if not set_text("") and not paste_replace(""):
            return "ERRLOCK clear-failed"
        if state["text"] != "":
            return "ERRLOCK clear-failed:%d" % len(state["text"])
        target = text
    else:
        return "ERR bad-mode"

    parts = split(target, CHUNK)
    acc = ""
    for i, p in enumerate(parts):
        acc += p
        err = write_and_verify(acc)
        if err:
            return err + " chunk=%d/%d" % (i, len(parts))

    if state["text"] != target:
        return "MISMATCH at=0 want=%d got=%d" % (len(target), len(state["text"]))
    return "OK len=%d sha=- chunks=%d submit=%s" % (
        len(target), len(parts), "entered" if submit else "skipped")


def handle(c):
    f = c.makefile("rwb")
    auth = f.readline().decode().strip()
    if auth != "AUTH " + TOKEN:
        f.write(b"ERR bad token\n"); f.flush(); c.close(); return
    f.write(("OK %d\n" % PORT).encode()); f.flush()
    while True:
        ln = f.readline()
        if not ln:
            break
        ln = ln.decode().strip()
        if ln == "BYE":
            f.write(b"BYE\n"); f.flush(); break
        if ln.startswith("CTRL "):
            newmode = ln.split(" ", 1)[1].strip()
            state["mode"] = newmode
            if not newmode.startswith("truncate"):
                state["text"] = ""
            f.write(b"OK\n")
        elif ln == "PING":
            f.write(b"OK\n")
        elif ln == "STATUS":
            f.write(("OK %s port=%d\n" % (
                "no-focus" if state["mode"] == "nofocus" else "editable", PORT)).encode())
        elif ln == "READ":
            if state["mode"] == "nofocus":
                f.write(b"NOFOCUS\n")
            elif state["mode"] == "unreadable":
                f.write(b"ERR unreadable\n")
            else:
                t = state["text"]
                f.write(("OK len=%d sha=- text=%s\n" % (
                    len(t), base64.b64encode(t.encode()).decode())).encode())
        elif ln.startswith("INJECT"):
            parts = ln.split(" ", 3)
            if len(parts) < 4:
                f.write(b"ERR usage\n")
            else:
                raw = parts[3].strip()
                txt = "" if raw == "~" else base64.b64decode(raw).decode("utf-8")
                f.write((inject(parts[1], txt, parts[2] == "1") + "\n").encode())
        else:
            f.write(b"ERR unknown-op\n")
        f.flush()
    c.close()


def serve():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", PORT))
    s.listen(8)
    while True:
        conn, _ = s.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    os.makedirs("/root/aitools/typing/typeinject", exist_ok=True)
    with open("/root/aitools/typing/typeinject/state.json", "w") as f:
        json.dump({"port": PORT, "token": TOKEN}, f)
    print("mock on %d" % PORT, flush=True)
    serve()
