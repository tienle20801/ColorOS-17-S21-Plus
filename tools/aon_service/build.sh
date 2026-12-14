#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ANDROID_JAR="$ANDROID_SDK/platforms/android-36/android.jar"

TOOLS_DIR="$ANDROID_SDK/build-tools/36.0.0"
[[ -d "$TOOLS_DIR" ]] || TOOLS_DIR="$ANDROID_SDK/build-tools/35.0.0"
AAPT2="$TOOLS_DIR/aapt2"
D8="$TOOLS_DIR/d8"
ZIPALIGN="$TOOLS_DIR/zipalign"
APKSIGNER="$TOOLS_DIR/apksigner"

export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
JAVAC="$JAVA_HOME/bin/javac"
[[ -x "$JAVAC" ]] || JAVAC="$(command -v javac)"
KEYTOOL="$JAVA_HOME/bin/keytool"
[[ -x "$KEYTOOL" ]] || KEYTOOL="$(command -v keytool)"

BUILD="$DIR/build"
rm -rf "$BUILD"
mkdir -p "$BUILD/classes" "$BUILD/dex" "$BUILD/out"

# 1. Compile Java sources
find "$DIR/src" -name '*.java' | sed 's/^/"/;s/$/"/' > "$BUILD/sources.txt"
"$JAVAC" --release 11 -cp "$ANDROID_JAR" -d "$BUILD/classes" @"$BUILD/sources.txt"

# 2. Dex into classes.dex
class_files=()
while IFS= read -r -d '' cls; do
  class_files+=("$cls")
done < <(find "$BUILD/classes" -name '*.class' -print0)

"$D8" --min-api 34 --lib "$ANDROID_JAR" --output "$BUILD/dex" "${class_files[@]}"

# 3. Link manifest via aapt2
"$AAPT2" link \
  --manifest "$DIR/AndroidManifest.xml" \
  -I "$ANDROID_JAR" \
  --min-sdk-version 34 \
  --target-sdk-version 35 \
  -o "$BUILD/unaligned.apk"

# 4. Add classes.dex inside unsigned APK
(
  cd "$BUILD/dex"
  zip -q "$BUILD/unaligned.apk" classes.dex
)

# 5. Align + sign with deterministic testkey
KEYSTORE="$DIR/debug_aon.keystore"
if [[ ! -f "$KEYSTORE" ]]; then
  "$KEYTOOL" -genkeypair -v -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias aonkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=t2s-aon, OU=ColorOS, O=t2s, L=VN, ST=HN, C=VN" >/dev/null 2>&1
fi

"$ZIPALIGN" -f 4 "$BUILD/unaligned.apk" "$BUILD/aligned.apk"
"$APKSIGNER" sign \
  --ks "$KEYSTORE" \
  --ks-pass pass:android \
  --ks-key-alias aonkey \
  --key-pass pass:android \
  --out "$BUILD/out/AONService.apk" \
  "$BUILD/aligned.apk"

rm -f "$BUILD/out/AONService.apk.idsig"
ls -lh "$BUILD/out/AONService.apk"