#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 作者：林见 · MIT
#
"""statewatch 分析器：把采样目录变成「进度序列 + 停滞点 + 日志片段 + 结论」。

输入：sw 拉回来的一个运行目录（meta.txt / index.txt / NNN.xml|txt / logcat.txt）
输出：人读报告（默认）、--json（dsh-ui 画图用）、--md 落文件

只读本地文件，不碰手机。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 数据模型


@dataclass
class Sample:
    i: int
    ts: int
    pid: str
    focus: str
    ok: bool
    size: int
    texts: list[str] = field(default_factory=list)
    onscreen: bool = True      # 采样时目标 App 是否在前台
    offscreen_app: str = ""    # 不在前台时，前台是谁


@dataclass
class LogLine:
    ts: float
    pid: str
    tid: str
    level: str
    tag: str
    msg: str
    raw: str

    def render(self) -> str:
        return self.raw.strip()


# ---------------------------------------------------------------- 读取


def read_meta(path: str) -> dict:
    meta = {}
    p = os.path.join(path, "meta.txt")
    if not os.path.exists(p):
        return meta
    for line in open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip()] = v.strip()
    return meta


_TEXT_RE = re.compile(r'(?:text|content-desc)="([^"]*)"')
_DUMPSYS_TEXT_RE = re.compile(r'(?:mText|text)=([^\n]*)')


def extract_texts(raw: str, reader: str) -> list[str]:
    if reader == "dumpsys":
        out = []
        for m in _DUMPSYS_TEXT_RE.finditer(raw):
            t = m.group(1).strip().strip("'\"")
            if t:
                out.append(t)
        return out
    return [t for t in _TEXT_RE.findall(raw) if t.strip()]


def load_run(path: str) -> tuple[dict, list[Sample], list[LogLine]]:
    meta = read_meta(path)
    reader = meta.get("reader", "ui")
    samples: list[Sample] = []
    idx = os.path.join(path, "index.txt")
    if os.path.exists(idx):
        for line in open(idx, encoding="utf-8", errors="replace"):
            parts = line.rstrip("\n").split("|")
            if len(parts) < 6:
                continue
            try:
                s = Sample(
                    i=int(parts[0]),
                    ts=int(parts[1]),
                    pid=parts[2],
                    focus=parts[3],
                    ok=parts[4] == "1",
                    size=int(parts[5] or 0),
                )
            except ValueError:
                continue
            ext = ".txt" if reader == "dumpsys" else ".xml"
            fp = os.path.join(path, f"{s.i}{ext}")
            if s.ok and os.path.exists(fp):
                raw = open(fp, encoding="utf-8", errors="replace").read()
                s.texts = extract_texts(raw, reader)
                if not s.texts:
                    s.ok = False
            else:
                s.ok = False
            samples.append(s)

    logs: list[LogLine] = []
    lp = os.path.join(path, "logcat.txt")
    seen: set[tuple] = set()
    if os.path.exists(lp):
        for raw in open(lp, encoding="utf-8", errors="replace"):
            raw = raw.rstrip("\n")
            if not raw.strip():
                continue
            m = re.match(r"^(\d+(?:\.\d+)?)\s+(\d+)\s+(\d+)\s+([VDIWEF])\s+(.*)$", raw)
            if not m:
                continue
            ts, pid, tid, lvl, rest = m.groups()
            tag, _, msg = rest.partition(":")
            key = (ts, pid, tid, rest)
            if key in seen:
                continue
            seen.add(key)
            logs.append(LogLine(float(ts), pid, tid, lvl, tag.strip(), msg.strip(), raw))
    logs.sort(key=lambda x: x.ts)
    return meta, samples, logs


# ---------------------------------------------------------------- 字段抽取

PCT_RE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*%")
FRAC_RE = re.compile(r"(?<![\d.])(\d{1,9})\s*/\s*(\d{1,9})(?![\d.])")
SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(B|KB|MB|GB|TB)\s*/\s*(\d+(?:[.,]\d+)?)\s*(B|KB|MB|GB|TB)", re.I)

_UNIT = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def num(s: str) -> float:
    return float(s.replace(",", "."))


@dataclass
class Series:
    key: str
    kind: str
    label: str
    values: dict[int, float]  # sample index -> value
    unit: str = "%"

    @property
    def first(self) -> float:
        return self.values[sorted(self.values)[0]]

    @property
    def last(self) -> float:
        return self.values[sorted(self.values)[-1]]

    def distinct(self) -> int:
        return len({round(v, 6) for v in self.values.values()})

    def monotonic_score(self) -> float:
        ks = sorted(self.values)
        if len(ks) < 2:
            return 0.0
        ups = sum(1 for a, b in zip(ks, ks[1:]) if self.values[b] >= self.values[a])
        return ups / (len(ks) - 1)


def build_series(samples: list[Sample]) -> list[Series]:
    acc: dict[tuple[str, str], Series] = {}

    def put(kind: str, label: str, i: int, value: float, unit: str):
        key = f"{kind}::{label}"
        s = acc.get(key)
        if s is None:
            s = Series(key=key, kind=kind, label=label, values={}, unit=unit)
            acc[key] = s
        s.values.setdefault(i, value)

    for s in samples:
        if not s.ok or not s.onscreen:
            continue
        for t in s.texts:
            hit = False
            for m in PCT_RE.finditer(t):
                v = num(m.group(1))
                if 0 <= v <= 100:
                    put("percent", PCT_RE.sub("{v}%", t), s.i, v, "%")
                    hit = True
            if hit:
                continue
            m = SIZE_RE.search(t)
            if m:
                a, ua, b, ub = m.groups()
                total = num(b) * _UNIT[ub.upper()]
                cur = num(a) * _UNIT[ua.upper()]
                if total > 0:
                    put("size", SIZE_RE.sub("{v}/{tot}", t), s.i, cur / total * 100, "%")
                    continue
            m = FRAC_RE.search(t)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if b > 0 and a <= b:
                    put("fraction", FRAC_RE.sub("{v}/{tot}", t), s.i, a / b * 100, "%")
    return list(acc.values())


_WANT = ("下载", "进度", "download", "progress", "生成", "step", "步骤", "加载", "loading", "安装", "install")


def pick_series(series: list[Series], samples: list[Sample], field: str | None) -> tuple[Series | None, str]:
    valid = [s for s in samples if s.ok and s.onscreen]
    n = len(valid) or 1
    if field:
        rx = re.compile(field)
        cand = [s for s in series if rx.search(s.label)]
        if not cand:
            return None, f"没有字段匹配 --field {field}"
        best = max(cand, key=lambda s: (len(s.values) / n, s.distinct()))
        return best, f"--field {field}"

    if not series:
        return None, "没有抽到任何数值字段（回退到界面文本变化判定）"

    rank = {"percent": 3, "fraction": 2, "size": 1}

    def score(s: Series):
        cov = len(s.values) / n
        want = 1.0 if any(w in s.label.lower() for w in _WANT) else 0.0
        # 百分比优先：它最贴「进度」，同覆盖率下不被 "已下载 441MB/1.2GB" 抢走
        return (cov, rank.get(s.kind, 0), want, s.distinct() > 1, s.monotonic_score(), s.distinct())

    best = max(series, key=score)
    why = f"自动选中 label={best.label!r}（覆盖 {len(best.values)}/{n}，{best.distinct()} 种取值）"
    return best, why


# ---------------------------------------------------------------- 停滞判定


@dataclass
class Stall:
    value: float | None
    t0: int
    t1: int
    sample_from: int
    sample_to: int

    @property
    def seconds(self) -> int:
        return self.t1 - self.t0


def find_stalls(samples: list[Sample], series: Series | None, threshold: int) -> list[Stall]:
    valid = [s for s in samples if s.ok and s.onscreen]
    if not valid:
        return []
    if series is None:  # 文本模式：整屏文本指纹不变即视为一个值
        vals = {s.i: hash(tuple(s.texts)) for s in valid}
    else:
        vals = series.values
    out: list[Stall] = []
    run_val = None
    run_start: Sample | None = None
    run_sid = 0
    prev: Sample | None = None
    gap_limit = 15  # 相邻样本间隔异常（采样断了）就断开判定

    def close(end_sample: Sample, end_idx: int):
        if run_start is None or run_val is None:
            return
        dur = end_sample.ts - run_start.ts
        if dur >= threshold:
            out.append(Stall(run_val, run_start.ts, end_sample.ts, run_sid, end_idx))

    for s in valid:
        if s.i not in vals:
            continue
        v = vals[s.i]
        if prev is not None and (s.ts - prev.ts) > gap_limit:
            close(prev, prev.i)
            run_val, run_start, run_sid = v, s, s.i
            prev = s
            continue
        if run_val is None:
            run_val, run_start, run_sid = v, s, s.i
        elif v != run_val:
            close(prev or s, s.i)
            run_val, run_start, run_sid = v, s, s.i
        prev = s
    if prev is not None:
        close(prev, prev.i)
    return out


def text_fingerprint_changed(samples: list[Sample]) -> int:
    valid = [s for s in samples if s.ok and s.onscreen]
    return len({tuple(s.texts) for s in valid})


# ---------------------------------------------------------------- 日志关联


def logs_in(logs: list[LogLine], t0: float, t1: float, pad: float = 1.5) -> list[LogLine]:
    return [l for l in logs if t0 - pad <= l.ts <= t1 + pad]


# ---------------------------------------------------------------- 结论


def verdict(samples: list[Sample], series: Series | None, stalls: list[Stall], logs: list[LogLine]) -> tuple[str, str]:
    valid = [s for s in samples if s.ok and s.onscreen]
    if not valid:
        others = sorted({s.offscreen_app for s in samples if not s.onscreen and s.offscreen_app})
        if others:
            return "fail", ("采样期间目标 App 一次都没在前台（前台是 " + "、".join(others[:3]) +
                            "），本次没有可判定的进度")
        return "fail", "没有任何有效样本：目标 App 没在前台、dump 全失败或被系统拦住了"
    if series is None:
        if text_fingerprint_changed(samples) <= 1 and stalls:
            st = stalls[-1]
            return "stalled", f"界面 {st.seconds} 秒无任何变化（{len(valid)} 个样本），判定为卡住/无响应"
        return "unknown", "抽不到进度类数值字段，且界面在变化；用 --field 指定一个正则再跑"
    if not stalls:
        if series.last >= 99.5:
            return "done", f"进度到 {fmt(series.last)}%，未见停滞，判定为已完成"
        return "moving", f"进度 {fmt(series.first)}% → {fmt(series.last)}%，没有超过阈值的停滞，仍在推进"
    st = stalls[-1]
    hits = logs_in(logs, st.t0, st.t1)
    if series.last >= 99.5 and st.sample_to != valid[-1].i:
        return "moving", f"进度到 {fmt(series.last)}%，中途 {fmt(st.value)}% 停过 {st.seconds} 秒后恢复，最终完成"
    head = f"{fmt(st.value)}% 停滞 {st.seconds} 秒"
    if not hits:
        if (st.value or 0) <= 0.5:
            return "stalled", f"{head}，logcat 无输出，判定为下载失败"
        return "stalled", f"{head}，logcat 无输出，判定为下载中断（无重试、无报错，进程静默）"
    tail = f"logcat {len(hits)} 行"
    lv = [h for h in hits if h.level in ("E", "F")]
    if lv:
        return "stalled", f"{head}，{tail}（含 {len(lv)} 行 E/F 报错），判定为下载失败"
    return "stalled", f"{head}，{tail}（无 E/F），判定为卡死等待"


def fmt(v: float | None) -> str:
    if v is None:
        return "-"
    return str(int(round(v))) if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


# ---------------------------------------------------------------- 渲染


SPARK = "▁▂▃▄▅▆▇█"


def sparkline(values: list[float]) -> str:
    if not values:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    return "".join(SPARK[min(7, int((v - lo) / span * 7.999))] for v in values)


CURVE_ROWS = 8


def ascii_curve(samples: list[Sample], series: Series | None) -> str:
    valid = [s for s in samples if s.ok and s.onscreen]
    if series is None or not valid:
        return ""
    pts = [(s, series.values[s.i]) for s in valid if s.i in series.values]
    if len(pts) < 2:
        return ""
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    flat = (hi - lo) < 1e-9
    if flat:
        hi, lo = lo + 1, lo - 0  # 只为算行号，标签统一用原值
    rows = CURVE_ROWS
    grid = [[" "] * len(pts) for _ in range(rows)]
    for x, (_, v) in enumerate(pts):
        r = rows - 1 - int(round((v - lo) / (hi - lo) * (rows - 1)))
        grid[r][x] = "●"
    t0 = pts[0][0].ts
    lines = []
    if flat:  # 一条水平线就够，别摆 8 行无意义的刻度
        lines.append(f"{fmt(vals[0]):>4} ┤" + "●" * len(pts))
        axis = "     └" + "─" * len(pts)
        ticks = "      " + f"0s{'':<{max(0, len(pts) - len(str(pts[-1][0].ts - t0)) - 2)}}{pts[-1][0].ts - t0}s"
        return "\n".join(lines + [axis, ticks])
    for r in range(rows):
        y = hi - (hi - lo) * r / (rows - 1)
        lines.append(f"{fmt(y):>4} ┤" + "".join(grid[r]))
    axis = "     └" + "─" * len(pts)
    ticks = "      " + f"0s{'':<{max(0, len(pts) - len(str(pts[-1][0].ts - t0)) - 2)}}{pts[-1][0].ts - t0}s"
    lines += [axis, ticks]
    return "\n".join(lines)


def render_text(meta: dict, samples: list[Sample], series: Series | None, why: str,
                stalls: list[Stall], logs: list[LogLine], level: str, message: str,
                stall_threshold: int, log_snippet: int, offscreen: int = 0) -> str:
    valid = [s for s in samples if s.ok and s.onscreen]
    out: list[str] = []
    t0 = valid[0].ts if valid else int(meta.get("start_time", 0) or 0)
    span = (valid[-1].ts - t0) if valid else 0
    out.append("=== statewatch 报告 ===")
    out.append(f"包名   {meta.get('pkg', '?')}")
    drop = f"（{offscreen} 个样本目标不在前台，已剔除）" if offscreen else ""
    out.append(f"采样   {len(valid)}/{len(samples)} 有效 · 跨度 {span}s · 间隔 {meta.get('interval', '?')}s{drop}")
    focus = next((s.focus for s in reversed(valid) if s.focus), "")
    if focus:
        out.append(f"焦点   {focus}")
    pid = next((s.pid for s in reversed(valid) if s.pid), "")
    out.append(f"进程   pid {pid or '-'} · logcat {len(logs)} 行 · 停滞阈值 {stall_threshold}s")
    if series:
        out.append(f"字段   {series.label.replace('{v}', '值')}  ·  {why}")
        vals = [series.values[s.i] for s in valid if s.i in series.values]
        out.append(f"序列   {fmt(vals[0])}{series.unit} → {fmt(vals[-1])}{series.unit} · {len(vals)} 点 · "
                   f"{series.distinct()} 种取值")
        out.append(f"曲线   {sparkline(vals)}")
        out.append("")
        out.append(ascii_curve(samples, series))
    else:
        out.append(f"字段   无（{why}）")
    out.append("")
    if stalls:
        out.append(f"--- 停滞点（≥{stall_threshold}s） ---")
        for k, st in enumerate(stalls, 1):
            rel0, rel1 = st.t0 - t0, st.t1 - t0
            out.append(f"[{k}] {fmt(st.value)}{series.unit if series else ''} 保持 {st.seconds}s"
                       f"（+{rel0}s → +{rel1}s，样本 #{st.sample_from}–#{st.sample_to}）")
            hits = logs_in(logs, st.t0, st.t1)
            if not hits:
                out.append("    logcat: （该时间窗内 0 行 —— 进程静默）")
                tail = [l for l in logs if l.ts < st.t0][-3:]
                if tail:
                    out.append("    停滞前最后 3 行:")
                    for l in tail:
                        out.append("      " + l.render()[:160])
                continue
            out.append(f"    logcat: 该时间窗 {len(hits)} 行，节选 {min(log_snippet, len(hits))} 行:")
            for l in hits[:log_snippet]:
                out.append(f"      +{l.ts - st.t0:0.1f}s [{l.level}] {l.tag}: {l.msg}"[:200])
    else:
        out.append("--- 停滞点 --- 无")
    out.append("")
    flag = {"done": "✅", "moving": "▶", "stalled": "⛔", "unknown": "❔", "fail": "⚠"}.get(level, "·")
    out.append(f"{flag} 结论: {message}")
    return "\n".join(out)


def render_json(meta: dict, samples: list[Sample], series: Series | None,
                stalls: list[Stall], logs: list[LogLine], level: str, message: str) -> dict:
    valid = [s for s in samples if s.ok and s.onscreen]
    t0 = valid[0].ts if valid else 0
    cats, vals = [], []
    if series:
        for s in valid:
            if s.i in series.values:
                cats.append(str(s.ts - t0))
                vals.append(round(series.values[s.i], 2))
    children = [
        {"type": "metric", "label": "结论", "value": message,
         "tone": {"done": "good", "moving": "good", "stalled": "bad", "fail": "warn"}.get(level, "warn")},
        {"type": "metric", "label": "停滞点", "value": str(len(stalls)),
         "tone": "bad" if stalls else "good",
         "caption": " / ".join(f"{fmt(s.value)}%×{s.seconds}s" for s in stalls) or "无"},
    ]
    if cats:
        children.append({
            "type": "chart", "kind": "line", "categories": cats,
            "series": [{"name": series.label.replace("{v}", "值")[:18], "values": vals}],
            "unit": "%", "caption": f"{len(vals)} 个采样点，横轴为相对秒数",
        })
    return {"type": "stack", "title": f"statewatch · {meta.get('pkg', '?')}", "children": children}


# ---------------------------------------------------------------- 主流程


def apply_focus(samples: list[Sample], pkg: str) -> int:
    """只认目标 App 在前台那一刻的样本：采样期间被别的 App/锁屏顶掉的不算数。"""
    off = 0
    for s in samples:
        if not pkg:
            continue
        if pkg in s.focus:
            continue
        if not s.focus or s.focus in ("null", "unknown"):
            s.onscreen = False
            s.offscreen_app = "（锁屏/无焦点）"
            off += 1
            continue
        s.onscreen = False
        m = re.search(r"u0 ([\w.]+)/", s.focus)
        s.offscreen_app = m.group(1) if m else s.focus[:40]
        off += 1
    return off


def analyze(path: str, stall_threshold: int, field: str | None, log_snippet: int) -> dict:
    meta, samples, logs = load_run(path)
    offscreen = apply_focus(samples, meta.get("pkg", ""))
    series_list = build_series(samples)
    series, why = pick_series(series_list, samples, field)
    stalls = find_stalls(samples, series, stall_threshold)
    level, message = verdict(samples, series, stalls, logs)
    return {
        "meta": meta, "samples": samples, "logs": logs, "series": series, "offscreen": offscreen,
        "why": why, "stalls": stalls, "level": level, "message": message,
        "field": field, "threshold": stall_threshold, "snippet": log_snippet,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="statewatch 分析器")
    ap.add_argument("--dir", required=True, help="一次运行的采样目录")
    ap.add_argument("--stall", type=int, default=90, help="停滞阈值（秒），默认 90")
    ap.add_argument("--field", default=None, help="用正则强制指定字段标签")
    ap.add_argument("--log-snippet", type=int, default=10, help="每个停滞点最多显示几行日志")
    ap.add_argument("--json", action="store_true", help="输出 dsh-ui JSON")
    ap.add_argument("--md", default=None, help="把文本报告写到该文件")
    ap.add_argument("--strict", action="store_true", help="检测到停滞时退出码 7")
    a = ap.parse_args(argv)

    if not os.path.isdir(a.dir):
        print(f"目录不存在: {a.dir}", file=sys.stderr)
        return 4
    r = analyze(a.dir, a.stall, a.field, a.log_snippet)

    if a.json:
        print(json.dumps(render_json(r["meta"], r["samples"], r["series"], r["stalls"],
                                     r["logs"], r["level"], r["message"]),
                         ensure_ascii=False, indent=2))
    else:
        text = render_text(r["meta"], r["samples"], r["series"], r["why"], r["stalls"],
                           r["logs"], r["level"], r["message"], a.stall, a.log_snippet, r["offscreen"])
        print(text)
        if a.md:
            open(a.md, "w", encoding="utf-8").write(text + "\n")

    if r["level"] == "fail":
        return 3
    if r["level"] == "stalled" and a.strict:
        return 7
    return 0


if __name__ == "__main__":
    sys.exit(main())
