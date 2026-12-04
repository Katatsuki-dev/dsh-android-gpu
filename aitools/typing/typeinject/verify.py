#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeInject 验收：分片、回读校验、三种模式、连续注入、降级路径、故障必须报错、随机 fuzz。"""
import base64
import random
import socket
import subprocess
import sys

TYIN = "/root/aitools/typing/typeinject/tyin"
PORT = 17311
TOKEN = "testtoken"
PASS, FAIL = [], []


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + detail) if detail and not cond else ""))


def chan():
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    f = s.makefile("rwb")
    f.write(b"AUTH " + TOKEN.encode() + b"\n"); f.flush(); f.readline()
    return s, f


def ctrl(mode):
    s, f = chan()
    f.write(("CTRL " + mode + "\n").encode()); f.flush(); f.readline()
    s.close()


def read_text():
    s, f = chan()
    f.write(b"READ\n"); f.flush()
    r = f.readline().decode().strip()
    s.close()
    if not r.startswith("OK "):
        return None
    fields = dict(x.split("=", 1) for x in r.split(" ")[1:] if "=" in x)
    return base64.b64decode(fields["text"]).decode()


def run(args):
    p = subprocess.run([TYIN] + args, capture_output=True, text=True, timeout=300)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def main():
    ctrl("ok")

    # ---- 1. 中文 500 字 ----
    print("[1] 中文 500 字 prompt 一次性注入")
    prompt = ("请你扮演一名资深架构师，围绕边缘计算与本地推理的取舍写一份方案，"
              "要求覆盖成本、延迟、隐私与可维护性，并给出三条落地建议。") * 40
    prompt = prompt[:500]
    rc, out, err = run([prompt])
    ok("退出码 0", rc == 0, f"rc={rc} err={err}")
    ok("回读逐字一致（500 字）", read_text() == prompt)
    ok("长度正好 500", len(prompt) == 500)

    # ---- 2. 连续 10 次 ----
    print("[2] 连续 10 次不丢字")
    samples = [
        "第一次：简单中文。",
        "第二次：带 emoji 😀🌏🚀 与标点！",
        "第三次：多行\n第二行\n第三行",
        "第四次：" + "长文本" * 500,
        "第五次：" + "超长" * 3000,
        "第六次：引用 “引号” —— 破折号",
        "第七次：表格 | 列1 | 列2 |",
        "第八次：代码 `func() { return 1; }`",
        "第九次：全角ＡＢＣ１２３与半角ABC123",
        "第十次：结尾不带换行",
    ]
    bad = 0
    for i, s in enumerate(samples, 1):
        rc, out, err = run([s])
        if not (rc == 0 and read_text() == s):
            bad += 1
            print(f"    第 {i} 次失败 rc={rc} err={err[:100]}")
    ok("10 次全部一致", bad == 0, f"{bad} 次失败")

    # ---- 3. 三种模式 ----
    print("[3] 覆盖 / 追加 / 清空后输入")
    ctrl("ok"); run(["原内容一二三"])
    rc, out, err = run(["--mode", "append", "追加部分"])
    ok("追加正确", read_text() == "原内容一二三追加部分", read_text())

    ctrl("ok"); run(["旧的脏内容" * 100])
    rc, out, err = run(["--mode", "clear", "只留这一句"])
    ok("清空后只剩新内容", read_text() == "只留这一句", (read_text() or "")[:30])

    # ---- 4. 提交 ----
    print("[4] 提交开关")
    rc, out, err = run(["--submit", "在吗"])
    ok("--submit 成功", rc == 0 and "已提交" in out, out + err)

    # ---- 5. SET_TEXT 不可用 → 必须靠剪贴板降级成功 ----
    print("[5] 降级路径：ACTION_SET_TEXT 不可用")
    ctrl("nosettext")
    t = "这段文字在只支持粘贴的输入框里也必须完整落地，" * 20
    rc, out, err = run([t])
    ok("降级后退出码 0", rc == 0, f"rc={rc} err={err}")
    ok("降级后内容完整（%d 字）" % len(t), read_text() == t,
       f"got={len(read_text() or '')}")

    # ---- 6. 只有 SET_TEXT 可用 ----
    print("[6] 粘贴不可用、SET_TEXT 正常")
    ctrl("nopaste")
    rc, out, err = run(["SET_TEXT 单独也能写进去"])
    ok("退出码 0 且内容正确", rc == 0 and read_text() == "SET_TEXT 单独也能写进去", err)

    # ---- 7. 故障必须报错 ----
    print("[7] 输入框截字：必须报错，不许假装成功")
    ctrl("truncate:50")
    rc, out, err = run(["这段会被输入框截断到 50 字，剩下的必须报错而不是静默丢字" * 3])
    ok("退出码非 0", rc != 0, f"rc={rc} out={out}")
    ok("提示不一致", "不一致" in (out + err) or "MISMATCH" in (out + err), out + err)

    ctrl("nofocus")
    rc, out, err = run(["没有焦点框"])
    ok("无焦点退出码 3", rc == 3, f"rc={rc}")

    ctrl("unreadable")
    rc, out, err = run(["--mode", "append", "读不到原值就不许瞎覆盖"])
    ok("读不到原值时追加退出码 4", rc == 4, f"rc={rc} err={err[:80]}")

    # ---- 8. 代理对边界 ----
    print("[8] 分片边界不劈开 emoji")
    ctrl("ok")
    e = "😀" * 3000
    rc, out, err = run([e])
    ok("3000 个 emoji 完整", rc == 0 and read_text() == e,
       f"rc={rc} len={len(read_text() or '')}/{len(e)}")

    # ---- 9. 随机 fuzz ----
    print("[9] 随机 fuzz 120 轮")
    alphabet = ["你", "好", "世", "界", "😀", "🌏", "\n", " ", "a", "Z", "9", "，", "。",
                "𠮷", "\u200b", "Ａ", "“", "”", "\t", "-"]
    rnd = random.Random(20261205)
    bad = 0
    for i in range(120):
        n = rnd.choice([0, 1, 50, 499, 500, 1999, 2000, 2001, 4000, 6000])
        s = "".join(rnd.choice(alphabet) for _ in range(n))
        rc, out, err = run([s])
        if not (rc == 0 and read_text() == s):
            bad += 1
            if bad <= 3:
                print(f"    fuzz#{i} n={n} rc={rc} err={err[:90]}")
    ok("120 轮全部一致", bad == 0, f"{bad} 轮失败")

    print()
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败：" + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
