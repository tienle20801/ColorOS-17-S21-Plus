#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ANDROID_JAR="$ANDROID_SDK/platforms/android-36/android.jar"
D8="$ANDROID_SDK/build-tools/36.0.0/d8"
[[ -x "$D8" ]] || D8="$ANDROID_SDK/build-tools/35.0.0/d8"

export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
JAVAC="$JAVA_HOME/bin/javac"
[[ -x "$JAVAC" ]] || JAVAC="$(command -v javac)"

BUILD="$DIR/build"
rm -rf "$BUILD"
mkdir -p "$BUILD/stubs_classes" "$BUILD/app_classes" "$BUILD/out"

# 1. Compile framework AIDL/System stubs separately so they are never dexed into output JAR.
find "$DIR/stubs" -name '*.java' | sed 's/^/"/;s/$/"/' > "$BUILD/stubs_sources.txt"
"$JAVAC" --release 11 -cp "$ANDROID_JAR" -d "$BUILD/stubs_classes" @"$BUILD/stubs_sources.txt"

# 2. Compile daemon implementation against Android SDK + framework stubs.
find "$DIR/src" -name '*.java' | sed 's/^/"/;s/$/"/' > "$BUILD/app_sources.txt"
"$JAVAC" --release 11 -cp "$ANDROID_JAR:$BUILD/stubs_classes" -d "$BUILD/app_classes" @"$BUILD/app_sources.txt"

# 3. Dex ONLY com/t2s/facehal classes into t2s_face_hal.jar
mapfile_classes=()
while IFS= read -r -d '' cls; do
  mapfile_classes+=("$cls")
done < <(find "$BUILD/app_classes" -name '*.class' -print0)

"$D8" --min-api 34 --lib "$ANDROID_JAR" --output "$BUILD/out/t2s_face_hal.jar" "${mapfile_classes[@]}"
ls -lh "$BUILD/out/t2s_face_hal.jar"
