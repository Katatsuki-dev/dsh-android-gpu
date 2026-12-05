#!/bin/bash
# find-listener.sh <端口> [--adb]
# 查出谁在监听某个端口。手机上 proot 读不到 /proc/net/tcp，用 --adb 走安卓侧。
set -u
PORT=${1:?用法: find-listener.sh <端口> [--adb]}
MODE=${2:-local}
HEX=$(printf '%04X' "$PORT")

read_table(){ if [ "$MODE" = "--adb" ]; then adb shell "cat /proc/net/tcp /proc/net/tcp6 2>/dev/null"
              else cat /proc/net/tcp /proc/net/tcp6 2>/dev/null; fi; }

TAB=$(read_table)
[ -z "$TAB" ] && { echo "读不到 socket 表（--adb 试一下）"; exit 2; }

# 0A = LISTEN。第 2 列 local_address，第 8 列 uid，第 10 列 inode
HITS=$(echo "$TAB" | awk -v h=":$HEX" 'NR>1 && $4=="0A" && index($2,h)==length($2)-length(h)+1 {print $8, $10}')
[ -z "$HITS" ] && { echo "端口 $PORT (0x$HEX) 没有监听者"; exit 1; }

echo "端口 $PORT (0x$HEX) 的监听者："
echo "$HITS" | while read -r LUID INODE; do
  echo "  uid=$LUID inode=$INODE"
  if [ "$MODE" = "--adb" ]; then
    adb shell "for p in /proc/[0-9]*; do ls -l \$p/fd 2>/dev/null | grep -q 'socket:\[$INODE\]' && { echo \"    pid=\${p#/proc/} cmd=\$(tr '\0' ' ' < \$p/cmdline)\"; break; }; done" 2>/dev/null
  else
    for d in /proc/[0-9]*; do
      ls -l "$d/fd" 2>/dev/null | grep -q "socket:\[$INODE\]" && \
        { echo "    pid=${d#/proc/} cmd=$(tr '\0' ' ' < "$d/cmdline")"; break; }
    done
  fi
done
