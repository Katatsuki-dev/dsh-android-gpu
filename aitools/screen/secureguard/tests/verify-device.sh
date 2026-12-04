#!/bin/bash
# 真机验收：安全页识别 + 不返回黑图 + 交接信号 + 续跑
# 只做只读判定与一次返回键，不输入任何内容、不改设置。
set -u
PASS=0; FAIL=0
ok(){ echo "PASS $1"; PASS=$((PASS+1)); }
no(){ echo "FAIL $1 | $2"; FAIL=$((FAIL+1)); }

SECURE_PAGE=${SECURE_PAGE:-com.miui.securitycenter/com.miui.auth.BiometricActivity}
NORMAL_PAGE=${NORMAL_PAGE:-com.miui.home/com.miui.home.launcher.Launcher}

j(){ python3 -c "import json,sys;d=json.load(sys.stdin);print(eval(sys.argv[1]))" "$1"; }

echo "== 0 回桌面，确保不是别的任务在抢前台"
adb shell input keyevent 3 >/dev/null 2>&1; sleep 1

echo "== 1 普通页：应当放行"
adb shell am start -n "$NORMAL_PAGE" >/dev/null 2>&1; sleep 1.5
OUT=$(sguard probe --json); RC=$?
[ $RC -eq 0 ] && ok "普通页 exit=0" || no "普通页 exit=0" "rc=$RC"
[ "$(echo "$OUT" | j 'd["secure"]')" = "False" ] && ok "普通页 secure=False" || no "普通页 secure=False" "$OUT"
rm -f /tmp/sg-normal.png
sguard shot --out /tmp/sg-normal.png >/dev/null 2>&1
[ -s /tmp/sg-normal.png ] && ok "普通页能落图" || no "普通页能落图" "没有图片"

echo "== 2 安全页：结构化回报，不返回黑图"
adb shell am start -n "$SECURE_PAGE" >/dev/null 2>&1; sleep 2.5
OUT=$(sguard probe --json); RC=$?
echo "$OUT" | j 'd["window"]["activity_short"]'
[ $RC -eq 3 ] && ok "安全页 exit=3（需要用户操作）" || no "安全页 exit=3" "rc=$RC"
[ "$(echo "$OUT" | j 'd["secure"]')" = "True" ] && ok "安全页 secure=True" || no "安全页 secure=True" "$OUT"
[ "$(echo "$OUT" | j 'd["screenshot"]')" = "withheld" ] && ok "安全页不返回图片" || no "安全页不返回图片" "$OUT"
[ "$(echo "$OUT" | j 'd["confidence"]')" = "high" ] && ok "安全页置信度 high（窗口标志）" || no "安全页置信度 high" "$OUT"
[ -n "$(echo "$OUT" | j 'd["handoff"]["message"]')" ] && ok "给了交接文案" || no "给了交接文案" "$OUT"
echo "   文案: $(echo "$OUT" | j 'd["handoff"]["message"]')"

rm -f /tmp/sg-secure.png
sguard shot --out /tmp/sg-secure.png --json >/tmp/sg-shot.json 2>&1; SRC=$?
[ $SRC -eq 3 ] && ok "shot 退出码 3" || no "shot 退出码 3" "rc=$SRC"
[ ! -f /tmp/sg-secure.png ] && ok "安全页没有留下黑图" || no "安全页没有留下黑图" "文件存在"

echo "== 3 用户处理完 → wait 给出续跑信号"
( sguard wait --timeout 45 --interval 0.5 --json > /tmp/sg-wait.json ) & W=$!
sleep 1.5
adb shell input keyevent 4 >/dev/null 2>&1     # 只按返回退出该页
wait $W
[ "$(j 'd["completed"]' < /tmp/sg-wait.json)" = "True" ] && ok "wait 检测到页面已离开" || no "wait 检测到页面已离开" "$(cat /tmp/sg-wait.json)"
echo "   $(j '(d["from"], d["to"])' < /tmp/sg-wait.json)"

echo
echo "通过 $PASS 项，失败 $FAIL 项"
[ $FAIL -eq 0 ]

# — 酱
