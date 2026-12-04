#!/system/bin/sh
# 一条命令入口：sh run.sh /sdcard/Download/x.zip
# 首次运行自安装到 /data/local/tmp/pickpath（读写更快、不受 /sdcard 权限影响）
SRC="$(dirname "$0")/pickpath"
[ -f "$SRC" ] || SRC=/sdcard/Download/DSH-Go/pickpath/pickpath
DST_DIR=/data/local/tmp/pickpath
if mkdir -p "$DST_DIR" 2>/dev/null && cp -f "$SRC" "$DST_DIR/pickpath" 2>/dev/null; then
  exec sh "$DST_DIR/pickpath" "$@"
fi
exec sh "$SRC" "$@"
