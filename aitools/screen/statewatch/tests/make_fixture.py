#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 作者：林见 · MIT
#
"""生成 statewatch 采样目录夹具（无需真机即可验收分析逻辑）。

kind:
  stalled-zero-90  0% 恒定 90 秒，logcat 空        → 必须是「0% 停滞 90 秒，logcat 无输出，判定为下载失败」
  stall-with-error 37% 恒定 90 秒，logcat 有 E 行   → 判定为下载失败（含报错）
  progressing      0→100% 稳定推进                → 仍在推进/已完成
  dialog-static    界面文本完全不变，无进度字段     → 文本模式判定卡住
"""
import argparse
import os


def xml(texts):
    nodes = "".join(
        f'<node index="{i}" text="{t}" resource-id="" class="android.widget.TextView" '
        f'bounds="[{0},{i*10}][100,{i*10+9}]" />\n'
        for i, t in enumerate(texts)
    )
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<hierarchy rotation="0">\n{nodes}</hierarchy>\n'


def logline(ts, pid, tid, lvl, tag, msg):
    return f"{ts:.3f}  {pid}  {tid} {lvl} {tag: <24}: {msg}\n"


def build(out, kind):
    os.makedirs(out, exist_ok=True)
    interval = 3
    t0 = 1_800_000_000
    rows, logs, n = [], [], 0
    pid = "9418"

    def sample(i, texts):
        nonlocal n
        ts = t0 + i * interval
        with open(os.path.join(out, f"{i}.xml"), "w", encoding="utf-8") as f:
            f.write(xml(texts))
        rows.append(f"{i}|{ts}|{pid}|mCurrentFocus=Window{{x u0 io.github.xororz.localdream/"
                    f"io.github.xororz.localdream.MainActivity}}|1|{os.path.getsize(os.path.join(out, f'{i}.xml'))}")
        n += 1

    if kind == "stalled-zero-90":
        for i in range(31):                      # 31 样本 × 3s = 90s
            sample(i, ["模型下载", "0%", "已下载 0 MB / 1.2 GB", "取消"])
    elif kind == "stall-with-error":
        for i in range(31):
            sample(i, ["模型下载", "37%", "已下载 441 MB / 1.2 GB", "取消"])
        logs.append(logline(t0 + 40, pid, "9430", "E", "DownloadWorker", "java.net.SocketTimeoutException: Read timed out"))
        logs.append(logline(t0 + 62, pid, "9430", "E", "DownloadWorker", "IOException: unexpected end of stream"))
    elif kind == "progressing":
        for i in range(31):
            pct = min(100, i * 4)
            sample(i, ["模型下载", f"{pct}%", f"已下载 {pct*12} MB / 1.2 GB", "取消"])
            if i % 5 == 0:
                logs.append(logline(t0 + i * interval, pid, "9430", "I", "DownloadWorker", f"chunk ok {pct}%"))
    elif kind == "dialog-static":
        for i in range(31):
            sample(i, ["高级参数设置", "生成步数: 20", "CFG Scale: 7.0", "确定"])
    else:
        raise SystemExit(f"unknown kind: {kind}")

    with open(os.path.join(out, "index.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    with open(os.path.join(out, "logcat.txt"), "w", encoding="utf-8") as f:
        f.writelines(logs)
    with open(os.path.join(out, "meta.txt"), "w", encoding="utf-8") as f:
        f.write(f"start_time={t0}\nend_time={t0 + n * interval}\npkg=io.github.xororz.localdream\n"
                f"interval={interval}\nduration={n * interval}\nreader=ui\nsamples={n}\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--kind", default="stalled-zero-90")
    a = ap.parse_args()
    build(a.out, a.kind)
    print(a.out)
