#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 作者：林见 · MIT
#
"""statewatch 单测：不碰手机，全部用夹具。"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import analyze  # noqa: E402

FAILS = []


def fixture(kind):
    out = os.path.join(tempfile.mkdtemp(prefix="sw-"), kind)
    subprocess.run([sys.executable, os.path.join(HERE, "make_fixture.py"), "--out", out, "--kind", kind],
                   check=True, capture_output=True)
    return out


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def run(kind, stall=90, field=None):
    return analyze.analyze(fixture(kind), stall, field, 10)


def main():
    print("statewatch 单测")

    r = run("stalled-zero-90")
    check("0% 停滞 90 秒被识别", bool(r["stalls"]) and r["stalls"][0].seconds >= 90,
          f"stalls={[(s.value, s.seconds) for s in r['stalls']]}")
    check("字段自动选中百分比", r["series"] is not None and r["series"].unit == "%")
    check("结论为下载失败且文案含关键信息",
          r["message"] == "0% 停滞 90 秒，logcat 无输出，判定为下载失败", r["message"])
    check("停滞窗内日志为 0 行", len(analyze.logs_in(r["logs"], r["stalls"][0].t0, r["stalls"][0].t1)) == 0)

    r = run("stall-with-error")
    check("37% 停滞命中", bool(r["stalls"]) and r["stalls"][0].value == 37)
    check("带 E 行日志时判定下载失败", "报错" in r["message"] and "下载失败" in r["message"], r["message"])
    hits = analyze.logs_in(r["logs"], r["stalls"][0].t0, r["stalls"][0].t1)
    check("日志按时间轴落进停滞窗", len(hits) == 2, f"hits={len(hits)}")

    r = run("progressing")
    check("推进场景无误报停滞", r["stalls"] == [], f"stalls={r['stalls']}")
    check("推进场景结论非 stalled", r["level"] in ("moving", "done"), r["level"])
    check("曲线点数等于有效样本数", r["series"] is not None and len(r["series"].values) == 31)

    r = run("dialog-static")
    check("无进度字段时回退到界面文本判定", r["series"] is None)
    check("静态界面判为 stalled 且给出无变化秒数", r["level"] == "stalled" and "90 秒" in r["message"], r["message"])

    r = run("stalled-zero-90", field="已下载")
    check("--field 指定字段可切换", r["series"] is not None and "已下载" in r["series"].label)

    # 目标不在前台（被别的 App/锁屏顶掉）时必须剔除，不能拿别人的界面当目标状态
    d = fixture("stalled-zero-90")
    p = os.path.join(d, "index.txt")
    lines = open(p, encoding="utf-8").read().splitlines()
    out = []
    for k, ln in enumerate(lines):
        f = ln.split("|")
        if k >= 5:
            f[3] = "mCurrentFocus=Window{x u0 com.android.settings/com.android.settings.Settings}"
        out.append("|".join(f))
    open(p, "w", encoding="utf-8").write("\n".join(out) + "\n")
    r = analyze.analyze(d, 300, None, 10)
    check("不在前台的样本被剔除", r["offscreen"] == 26 and len([s for s in r["samples"] if s.ok and s.onscreen]) == 5,
          f"offscreen={r['offscreen']}")
    check("剔除后不会误报 90s 停滞", not any(st.seconds >= 90 for st in r["stalls"]),
          f"stalls={[(s.value, s.seconds) for s in r['stalls']]}")

    # 全程不在前台 → 明确说没法定，而不是硬判失败
    d = fixture("stalled-zero-90")
    p = os.path.join(d, "index.txt")
    lines = open(p, encoding="utf-8").read().splitlines()
    out = []
    for ln in lines:
        f = ln.split("|")
        f[3] = "mCurrentFocus=Window{x u0 com.miui.home/com.miui.home.launcher.Launcher}"
        out.append("|".join(f))
    open(p, "w", encoding="utf-8").write("\n".join(out) + "\n")
    r = analyze.analyze(d, 90, None, 10)
    check("全程不在前台时说明前台是谁", r["level"] == "fail" and "一次都没在前台" in r["message"], r["message"])

    # 采样断档不应把两段不同值的静默连成一个停滞
    r = analyze.analyze(fixture("stalled-zero-90"), 30, None, 10)
    check("阈值可调（30s 时仍报停滞）", bool(r["stalls"]))

    print()
    if FAILS:
        print(f"❌ {len(FAILS)} 项失败: {', '.join(FAILS)}")
        return 5
    print("✅ 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
