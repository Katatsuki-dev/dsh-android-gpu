#!/bin/bash
# 验收：1GiB 下载 → 中途 kill -9 整个守护进程组 → 重启自动续传 → 校验完成
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TASKD="python3 $ROOT/taskd.py"
export TASKD_HOME=${TASKD_HOME:-/tmp/taskd-accept}
WORK="$TASKD_HOME/work"
RATE=${RATE:-24}

rm -rf "$TASKD_HOME"; mkdir -p "$WORK"
echo "home=$TASKD_HOME"

python3 "$ROOT/tests/range_server.py" --size 1GiB --rate "$RATE" --port 0 \
  > "$TASKD_HOME/server.log" 2>&1 &
SRV=$!
cleanup() {
  $TASKD daemon stop >/dev/null 2>&1 || true
  kill "$SRV" 2>/dev/null || true
}
trap cleanup EXIT

for _ in $(seq 1 150); do
  grep -q '^SHA256=' "$TASKD_HOME/server.log" && break
  sleep 0.2
done
PORT=$(sed -n 's/^PORT=//p' "$TASKD_HOME/server.log")
SHA=$(sed -n 's/^SHA256=//p' "$TASKD_HOME/server.log")
SIZE=$(sed -n 's/^SIZE=//p' "$TASKD_HOME/server.log")
echo "server port=$PORT size=$SIZE sha256=$SHA"

ID=$($TASKD submit --kind download \
      --url "http://127.0.0.1:$PORT/blob" \
      --output "$WORK/blob-1g.bin" \
      --sha256 "$SHA" --size "$SIZE" | head -1)
echo "task=$ID"

echo "-- 等待进度超过 20%"
for _ in $(seq 1 600); do
  P=$($TASKD status "$ID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['progress'])")
  if python3 -c "import sys;sys.exit(0 if float('$P')>=0.20 else 1)"; then break; fi
  sleep 0.3
done
$TASKD status "$ID" | sed -n '1,7p'

PGID=$(python3 -c "import json;print(json.load(open('$TASKD_HOME/daemon.json'))['pgid'])")
BEFORE=$(stat -c %s "$TASKD_HOME/parts/$ID.part" 2>/dev/null || echo 0)
echo "-- kill -9 进程组 $PGID（.part=$BEFORE 字节）"
kill -9 -"$PGID"
sleep 1
if $TASKD daemon status | head -1 | grep -q running; then
  echo "FAIL: daemon 还活着"; exit 1
fi
BEFORE=$(stat -c %s "$TASKD_HOME/parts/$ID.part" 2>/dev/null || echo 0)
echo "   part 保留 $BEFORE 字节"

echo "-- 重启守护进程"
$TASKD daemon start
sleep 2
$TASKD status "$ID" | sed -n '1,7p'

echo "-- 等待完成"
$TASKD wait "$ID" --timeout 600 | tail -3

echo "-- 校验"
GOT=$(sha256sum "$WORK/blob-1g.bin" | awk '{print $1}')
GSIZE=$(stat -c %s "$WORK/blob-1g.bin")
echo "   size=$GSIZE  sha256=$GOT"
[ "$GOT" = "$SHA" ] || { echo "FAIL: sha256 不匹配"; exit 1; }
[ "$GSIZE" = "$SIZE" ] || { echo "FAIL: 大小不匹配"; exit 1; }
$TASKD events "$ID" --limit 20
grep -q "resume at byte" "$TASKD_HOME/logs/$ID.log" || { echo "FAIL: 日志里没有断点续传记录"; exit 1; }
runs=$($TASKD status "$ID" --json | python3 -c "import json,sys;print(json.load(sys.stdin)['run_no'])")
[ "$runs" -ge 2 ] || { echo "FAIL: run_no=$runs，没有发生重启续跑"; exit 1; }
echo "PASS: 1GiB 下载中途被 kill -9，重启后从 $BEFORE 字节续传完成，sha256 一致，run=$runs"
