#!/bin/sh
set -u
cd "$(dirname "$0")/.."
FIXDIR=/sdcard/Download/DSH-Go
mkdir -p "$FIXDIR"
mkdir -p "$FIXDIR/.pptest"; F=$FIXDIR/.pptest/x.zip
printf 'PK\003\004test' > "$F" 2>/dev/null || { echo "无法写 $FIXDIR"; exit 1; }
ST=$(mktemp); export ST PATH="$PWD/test/fake:$PATH" PICKPATH_TEST_STATE=$ST
pass=0; fail=0
chk() { if [ "$2" = "$3" ]; then pass=$((pass+1)); printf 'PASS %s (exit %s)\n' "$1" "$3"
        else fail=$((fail+1)); printf 'FAIL %s 期望 %s 实际 %s\n' "$1" "$2" "$3"; fi; }
echo idle > "$ST"; sh bin/pickpath -q -t 10000 "$F"; chk "搜索选中" 0 $?
echo done > "$ST"; sh bin/pickpath -q "$F"; chk "不在选择器" 3 $?
echo idle > "$ST"; sh bin/pickpath -q -t 120 "$F"; chk "超时" 124 $?
sh bin/pickpath --dry-run /storage/1A2B-3C4D/npu/m.zip >/dev/null 2>&1; chk "SD卡路径解析" 0 $?
sh bin/pickpath -q "$FIXDIR/.nope.zip"; chk "文件不存在" 2 $?
rm -rf "$ST" "$FIXDIR/.pptest"
printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" = 0 ]
