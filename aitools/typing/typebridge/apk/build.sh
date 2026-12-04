#!/bin/bash
# 无 gradle 构建：aapt -> javac -> D8 -> zipalign -> apksigner
set -e
cd /root/aitools/typing/typebridge/apk

SDK=/usr/lib/android-sdk
BT=$SDK/build-tools/29.0.3
AJAR=/root/apkbuild/android.jar
R8=/root/tb/r8.jar
OUT=build

rm -rf "$OUT"; mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

echo "== 1/6 aapt 打包资源与清单"
"$BT/aapt" package -f -M AndroidManifest.xml -S res -I "$AJAR" \
    -F "$OUT/base.apk" -J "$OUT/gen"

echo "== 2/6 javac"
javac -nowarn -source 8 -target 8 -classpath "$AJAR" -d "$OUT/classes" \
    $(find src "$OUT/gen" -name '*.java') 2>&1 | grep -v 'bootstrap class path' || true

echo "== 3/6 D8 转 dex"
java -cp "$R8" com.android.tools.r8.D8 --lib "$AJAR" --min-api 24 \
    --output "$OUT/dex" $(find "$OUT/classes" -name '*.class') 2>&1 | tail -5
ls -l "$OUT/dex"

echo "== 4/6 合并 dex"
(cd "$OUT/dex" && "$BT/aapt" add "../base.apk" classes.dex)

echo "== 5/6 zipalign"
"$BT/zipalign" -f 4 "$OUT/base.apk" "$OUT/aligned.apk"

echo "== 6/6 签名"
KS=/root/aitools/typing/typebridge/ks.jks
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -storepass android -keypass android \
    -alias typebridge -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=TypeBridge, O=Local, C=CN" >/dev/null 2>&1

"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/TypeBridge.apk" "$OUT/aligned.apk"
"$BT/apksigner" verify --print-certs "$OUT/TypeBridge.apk" | head -2
echo
ls -lh "$OUT/TypeBridge.apk"
