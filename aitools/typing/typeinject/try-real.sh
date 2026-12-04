#!/bin/bash
# 真机验收：只碰自带靶子页，不动任何第三方 App
set -e
PKG=com.local.typeinject
TI=/root/aitools/typing/typeinject/tyin
RT=/sdcard/Android/data/$PKG/files/ti.runtime

echo "== 0/5 服务自检"
if ! adb shell cat "$RT" 2>/dev/null | grep -q token=; then
  echo "无障碍服务没起来：先确认 TypeInject 已在 设置→无障碍 里打开。"
  exit 1
fi
adb shell cat "$RT"

echo "== 1/5 打开靶子页"
adb shell am start -n $PKG/.TestActivity --es id verify 2>&1 | tail -1
# 无障碍绑定 + 端口就绪可能要几秒，等到通道可用为止
for i in $(seq 1 20); do
  if $TI --status >/dev/null 2>&1; then break; fi
  sleep 1
done
$TI --status >/dev/null 2>&1 || { echo "通道仍未就绪"; adb shell appops get $PKG 2>/dev/null | head -2; exit 1; }

echo "== 2/5 通道与焦点"
$TI --status

echo "== 3/5 中文 500 字一次性注入"
python3 - "$TI" <<'PY'
import subprocess, sys
ti = sys.argv[1]
base = ("请你扮演一名资深架构师，围绕边缘计算与本地推理的取舍写一份方案，"
        "要求覆盖成本、延迟、隐私与可维护性，并给出三条落地建议。")
prompt = (base * 40)[:500]
assert len(prompt) == 500
p = subprocess.run([ti, prompt], capture_output=True, text=True)
print("  " + (p.stdout.strip() or p.stderr.strip()))
sys.exit(0 if p.returncode == 0 else 1)
PY

echo "== 4/5 连续 10 次"
python3 - "$TI" <<'PY'
import subprocess, sys
ti = sys.argv[1]
samples = [
    "第一次：简单中文。",
    "第二次：emoji 😀🌏🚀 与标点！",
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
    p = subprocess.run([ti, s], capture_output=True, text=True)
    if p.returncode != 0:
        bad += 1
        print(f"  第 {i} 次失败：{(p.stderr or p.stdout).strip()[:120]}")
    else:
        print(f"  第 {i} 次 ok")
print(f"  失败 {bad}/10")
sys.exit(0 if bad == 0 else 1)
PY

echo "== 5/5 追加与清空"
$TI --mode append "（追加）" || true
$TI --read | tail -c 120; echo
$TI --mode clear "清空后只剩这句" || true

echo
echo "验收完成。靶子页可以手动退掉，或：adb shell am force-stop $PKG"
