#!/usr/bin/env bash
# 直接用 Android SDK 自带工具构建 APK（不依赖 Gradle / 外网下载）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"

echo "SDK=$SDK"
if [ ! -d "$SDK" ]; then
  echo "Android SDK not found: $SDK"
  exit 1
fi

BT_ROOT="$SDK/build-tools"
if [ ! -d "$BT_ROOT" ] || [ -z "$(ls -A "$BT_ROOT" 2>/dev/null)" ]; then
  echo "build-tools missing; installing via sdkmanager..."
  SDKMGR="$(ls "$SDK"/cmdline-tools/*/bin/sdkmanager 2>/dev/null | head -n1 || true)"
  if [ -z "$SDKMGR" ]; then echo "sdkmanager not found"; exit 1; fi
  yes | "$SDKMGR" --licenses >/dev/null 2>&1 || true
  "$SDKMGR" "build-tools;34.0.0" "platforms;android-34" >/dev/null
fi

BT="$BT_ROOT/$(ls "$BT_ROOT" | sort -V | tail -n1)"
echo "build-tools: $BT"

PLAT_ROOT="$SDK/platforms"
if [ -d "$PLAT_ROOT/android-34" ]; then
  PLAT="$PLAT_ROOT/android-34"
elif [ -d "$PLAT_ROOT" ] && [ -n "$(ls -A "$PLAT_ROOT" 2>/dev/null)" ]; then
  PLAT="$PLAT_ROOT/$(ls "$PLAT_ROOT" | sort -V | tail -n1)"
else
  SDKMGR="$(ls "$SDK"/cmdline-tools/*/bin/sdkmanager 2>/dev/null | head -n1)"
  "$SDKMGR" "platforms;android-34" >/dev/null
  PLAT="$PLAT_ROOT/android-34"
fi
echo "platform: $PLAT"

OUT="$ROOT/build"
rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

echo "== aapt2 compile =="
"$BT/aapt2" compile --dir "$ROOT/res" -o "$OUT/res.zip"

echo "== aapt2 link =="
"$BT/aapt2" link -o "$OUT/base.apk" \
  -I "$PLAT/android.jar" \
  --manifest "$ROOT/AndroidManifest.xml" \
  -R "$OUT/res.zip" \
  --java "$OUT/gen" \
  --min-sdk-version 24 \
  --target-sdk-version 34 \
  --version-code 1 \
  --version-name "1.0" \
  --auto-add-overlay

echo "== javac =="
find "$ROOT/src" "$OUT/gen" -name '*.java' > "$OUT/sources.txt"
javac -encoding UTF-8 -source 8 -target 8 -Xlint:-options \
  -bootclasspath "$PLAT/android.jar" \
  -d "$OUT/classes" @"$OUT/sources.txt"

echo "== d8 =="
find "$OUT/classes" -name '*.class' > "$OUT/classes.txt"
"$BT/d8" --release --lib "$PLAT/android.jar" --min-api 24 \
  --output "$OUT/dex" $(cat "$OUT/classes.txt")

cp "$OUT/base.apk" "$OUT/unsigned.apk"
( cd "$OUT/dex" && zip -q -j "$OUT/unsigned.apk" classes.dex )
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "== sign =="
KS="$OUT/xdown.keystore"
keytool -genkeypair -keystore "$KS" -storepass xdown123456 -keypass xdown123456 \
  -alias xdown -keyalg RSA -keysize 2048 -validity 10000 \
  -dname "CN=XDownloader, O=Personal, C=CN" >/dev/null 2>&1
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:xdown123456 --key-pass pass:xdown123456 \
  --out "$OUT/XDownloader.apk" "$OUT/aligned.apk"
"$BT/apksigner" verify --verbose "$OUT/XDownloader.apk"
ls -l "$OUT/XDownloader.apk"
echo "APK OK: $OUT/XDownloader.apk"
