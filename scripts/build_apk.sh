#!/bin/bash
# 打一个"空壳"APK：hasCode=false + NativeActivity，用来借前台应用进程跑任意二进制
# 依赖: aapt2(见 README)、android.jar、jarsigner、keytool、qemu-user-static(若主机非 x86)
set -e
PKG=${1:?用法: build_apk.sh <包名> <要去执行的二进制> [aapt2路径] [android.jar路径]}
BIN=${2:?}
AAPT2=${3:-aapt2}
AJAR=${4:-android.jar}
WORK=$(mktemp -d)
trap 'rm -rf $WORK' EXIT

sed "s/com.dsh.gputask/$PKG/" "$(dirname "$0")/../apk/AndroidManifest.xml" > $WORK/AndroidManifest.xml
"$AAPT2" link -o $WORK/unsigned.apk --manifest $WORK/AndroidManifest.xml -I "$AJAR"

mkdir -p $WORK/lib/arm64-v8a
# 目标二进制以 .so 名义打包，安装时系统会解压并给可执行权限
cp "$BIN" $WORK/lib/arm64-v8a/libsdcpp.so
clang --target=aarch64-linux-android30 \
  --sysroot=${NDK_SYSROOT:-$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot} \
  -shared -fPIC -O2 -o $WORK/lib/arm64-v8a/libmain.so \
  "$(dirname "$0")/../apk/native_activity_shell.c" -llog -landroid

(cd $WORK && unzip -q unsigned.apk && zip -q -r base.apk AndroidManifest.xml resources.arsc lib)
keytool -genkeypair -keystore $WORK/ks.jks -storepass android -keypass android \
  -alias k -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=t" >/dev/null 2>&1
jarsigner -keystore $WORK/ks.jks -storepass android -keypass android $WORK/base.apk k >/dev/null
cp $WORK/base.apk ./out.apk
echo "已生成 out.apk（包名 $PKG）"
echo "安装: adb install -r out.apk   # MIUI 需先打开「USB 安装」"
