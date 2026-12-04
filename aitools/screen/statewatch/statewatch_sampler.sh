#!/system/bin/sh
# 作者：林见 · MIT
#
# statewatch 设备端采样器（Android shell 身份，由 sw start 推送到 /data/local/tmp 后后台运行）
# 用法: statewatch_sampler.sh RUN_ID PKG INTERVAL DURATION [READER]
#   READER = ui (默认, uiautomator dump) | dumpsys (轻量, 只抓 dumpsys activity top)
# 产出目录 /data/local/tmp/statewatch/$RUN_ID:
#   meta.txt     键=值（start_time/end_time/pkg/interval/duration/samples/reader）
#   index.txt    每行  i|unix_ts|pid|focus|dump_ok|dump_bytes
#   NNN.xml      UI 树快照（dump 失败则不存在）
#   logcat.txt   逐轮 logcat -d --pid 追加（由分析器按时间戳去重）
#   STOP         出现即提前结束
set -u
RUN="$1"; PKG="$2"; INT="${3:-3}"; DUR="${4:-600}"; READER="${5:-ui}"
OUT="/data/local/tmp/statewatch/$RUN"
mkdir -p "$OUT" 2>/dev/null
: > "$OUT/index.txt"
: > "$OUT/logcat.txt"

now() { date +%s; }

{
  echo "start_time=$(now)"
  echo "pkg=$PKG"
  echo "interval=$INT"
  echo "duration=$DUR"
  echo "reader=$READER"
} > "$OUT/meta.txt"

i=0
end=$(( $(now) + DUR ))
while [ "$(now)" -lt "$end" ] && [ ! -f "$OUT/STOP" ]; do
  t=$(now)
  pid=$(pidof "$PKG" 2>/dev/null | awk '{print $1}')
  focus=$(dumpsys window 2>/dev/null | grep -m1 'mCurrentFocus' | sed 's/.*mCurrentFocus=//')
  ok=0; bytes=0
  if [ "$READER" = "dumpsys" ]; then
    dumpsys activity top 2>/dev/null > "$OUT/$i.txt" && ok=1
    bytes=$(wc -c < "$OUT/$i.txt" 2>/dev/null | tr -d ' ')
  else
    rm -f "$OUT/$i.xml"
    if uiautomator dump "$OUT/$i.xml" >/dev/null 2>&1 && [ -s "$OUT/$i.xml" ]; then
      ok=1; bytes=$(wc -c < "$OUT/$i.xml" 2>/dev/null | tr -d ' ')
    fi
  fi
  echo "$i|$t|$pid|$focus|$ok|$bytes" >> "$OUT/index.txt"
  if [ -n "${pid:-}" ]; then
    logcat -d -v epoch --pid "$pid" -t 200 >> "$OUT/logcat.txt" 2>/dev/null
  fi
  i=$(( i + 1 ))
  sleep "$INT"
done

{
  echo "end_time=$(now)"
  echo "samples=$i"
} >> "$OUT/meta.txt"
