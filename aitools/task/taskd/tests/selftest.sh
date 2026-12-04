#!/bin/bash
# taskd 功能自检：续跑、暂停/恢复、内存降级、失败留痕、查询接口
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TASKD="python3 $ROOT/taskd.py"
export TASKD_HOME=/tmp/taskd-selftest
rm -rf "$TASKD_HOME"; mkdir -p "$TASKD_HOME"
FAIL=0
ok()   { echo "  ✓ $*"; }
bad()  { echo "  ✗ $*"; FAIL=1; }
q()    { $TASKD "$@"; }

cleanup() {
  $TASKD daemon stop >/dev/null 2>&1
  [ -f /tmp/taskd-selftest-srv.pid ] && kill "$(cat /tmp/taskd-selftest-srv.pid)" 2>/dev/null
}
trap cleanup EXIT

echo "== 1. infer 中途 kill -9 后从已完成步数续跑"
q submit --kind infer --steps 300 --step-seconds 0.05 --name infer-kill >/dev/null
ID=$(q list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
sleep 3
PGID=$(python3 -c "import json;print(json.load(open('$TASKD_HOME/daemon.json'))['pgid'])")
kill -9 -"$PGID"; sleep 0.6
BEFORE=$(wc -l < "$TASKD_HOME/artifacts/$ID.jsonl")
[ "$BEFORE" -gt 0 ] && ok "kill 前已完成 $BEFORE 步" || bad "kill 前没有步数"
q daemon start >/dev/null; sleep 1
q wait "$ID" --timeout 120 >/dev/null
LINES=$(wc -l < "$TASKD_HOME/artifacts/$ID.jsonl")
[ "$LINES" -eq 300 ] && ok "续跑后共 $LINES 步，无重复无缺失" || bad "步数 $LINES != 300"
q events "$ID" --json | grep -q '"recovered"' && ok "事件里有 recovered" || bad "缺少 recovered 事件"

echo "== 2. steps 任务按步检查点"
rm -f /tmp/taskd-steps.txt
q submit --kind steps --step "echo a >> /tmp/taskd-steps.txt" --step "sleep 5" --step "echo b >> /tmp/taskd-steps.txt" --name steps >/dev/null
SID=$(q list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
sleep 2
q pause "$SID" >/dev/null
ST=$(q status "$SID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['state'])")
[ "$ST" = "paused" ] && ok "用户暂停生效 state=paused" || bad "暂停状态 $ST"
q resume "$SID" >/dev/null
q wait "$SID" --timeout 60 >/dev/null
[ "$(cat /tmp/taskd-steps.txt | tr -d '\n')" = "ab" ] && ok "steps 完成，输出 ab" || bad "steps 输出异常"

echo "== 3. 内存压力：非关键任务被暂停而不是被杀"
q submit --kind infer --steps 400 --step-seconds 0.05 --name mem >/dev/null
MID=$(q list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
q submit --kind infer --steps 400 --step-seconds 0.05 --name critical-task --critical >/dev/null
CID=$(q list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
sleep 2
q pressure on >/dev/null; sleep 2
S1=$(q status "$MID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['state'])")
S2=$(q status "$CID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['state'])")
[ "$S1" = "paused" ] && ok "非关键任务已暂停 ($S1)" || bad "非关键任务状态 $S1"
[ "$S2" = "running" ] && ok "critical 任务未受影响 ($S2)" || bad "critical 任务状态 $S2"
q pressure off >/dev/null; sleep 2
S1=$(q status "$MID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['state'])")
[ "$S1" = "running" ] && ok "内存恢复后自动继续 ($S1)" || bad "恢复后状态 $S1"
q cancel "$MID" >/dev/null; q cancel "$CID" >/dev/null; sleep 1

echo "== 4. 失败任务落盘留痕"
q submit --kind shell --cmd "echo boom >&2; exit 7" --name fail >/dev/null
FID=$(q list --json | python3 -c "import json,sys;print(json.load(sys.stdin)[0]['id'])")
q wait "$FID" --timeout 30 >/dev/null; RC=$?
[ "$RC" = "1" ] && ok "wait 返回 1" || bad "wait 返回 $RC"
q status "$FID" --json | grep -q '"state": "failed"' && ok "终态 failed 已落盘" || bad "终态未落盘"
q status "$FID" --json | grep -q "exit 7" && ok "last_error 记录 exit 7" || bad "last_error 缺失"

echo "== 5. 只读 HTTP 查询接口"
q serve --port 17355 >/tmp/taskd-serve.log 2>&1 &
sleep 1
curl -s http://127.0.0.1:17355/tasks | head -c 80 | grep -q '"id"' && ok "/tasks 可查" || bad "/tasks 不通"
q status "$FID" --json >/dev/null && ok "status --json 可查" || bad "status --json 失败"
kill %1 2>/dev/null

echo
[ "$FAIL" = "0" ] && echo "ALL PASS" || echo "SOME FAILED"
exit "$FAIL"
