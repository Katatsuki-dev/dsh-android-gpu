#!/bin/bash
# 构建安全页验收夹具 APK（com.fixture.securepages）
set -e
cd "$(dirname "$0")"

SDK=/usr/lib/android-sdk
BT=$SDK/build-tools/29.0.3
AJAR=/root/apkbuild/android.jar
R8=/root/tb/r8.jar
OUT=build

rm -rf "$OUT"; mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

echo "== 1/6 aapt"
"$BT/aapt" package -f -M AndroidManifest.xml -S res -I "$AJAR" -F "$OUT/base.apk" -J "$OUT/gen"

echo "== 2/6 javac"
javac -nowarn -source 8 -target 8 -classpath "$AJAR" -d "$OUT/classes" \
    $(find src "$OUT/gen" -name '*.java') 2>&1 | grep -v 'bootstrap class path' || true

echo "== 3/6 D8"
java -cp "$R8" com.android.tools.r8.D8 --lib "$AJAR" --min-api 24 \
    --output "$OUT/dex" $(find "$OUT/classes" -name '*.class') 2>&1 | tail -3

echo "== 4/6 merge dex"
(cd "$OUT/dex" && "$BT/aapt" add "../base.apk" classes.dex)

echo "== 5/6 zipalign"
"$BT/zipalign" -f 4 "$OUT/base.apk" "$OUT/aligned.apk"

echo "== 6/6 sign"
KS=ks.jks
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -storepass android -keypass android \
    -alias securefixture -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=SecureFixture, O=Local, C=CN" >/dev/null 2>&1

"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/securefixture.apk" "$OUT/aligned.apk"
"$BT/apksigner" verify "$OUT/securefixture.apk" >/dev/null && echo "签名校验通过"
ls -lh "$OUT/securefixture.apk"

# — 酱
