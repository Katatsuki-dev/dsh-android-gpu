#!/bin/bash
# 装 TypeInject 并打开无障碍服务（不弹界面，只走 adb）
set -e
APK=/root/aitools/typing/typeinject/apk/build/TypeInject.apk
PKG=com.local.typeinject
SVC="$PKG/$PKG.InjectService"

echo "== 1/4 安装"
adb install -r "$APK"

echo "== 2/4 读取现有无障碍列表（不覆盖别人的）"
CUR=$(adb shell settings get secure enabled_accessibility_services | tr -d '\r')
echo "  现有: ${CUR:-<空>}"
case "$CUR" in
  ""|null) NEW="$SVC" ;;
  *"$SVC"*) NEW="$CUR" ;;
  *) NEW="$CUR:$SVC" ;;
esac

echo "== 3/4 写入并启用"
adb shell settings put secure enabled_accessibility_services "'$NEW'"
adb shell settings put secure accessibility_enabled 1

echo "== 4/4 校验"
sleep 2
echo -n "  已启用项: "; adb shell settings get secure enabled_accessibility_services
echo -n "  运行时文件: "; adb shell cat /sdcard/Android/data/$PKG/files/ti.runtime 2>/dev/null || echo "<未生成，可能需要在设置里手动确认>"
echo
echo "完成。若 Android 13+ 提示「受限设置」，在 设置→无障碍→TypeInject 里点一次允许即可。"
