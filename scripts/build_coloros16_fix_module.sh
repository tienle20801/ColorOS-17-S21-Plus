#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MOD_DIR="$ROOT_DIR/magisk-module-coloros16-s21plus-t2s"
OUT_DIR="$ROOT_DIR/dist"
OVERLAY_SRC="$MOD_DIR/overlay-source-t2s"
OVERLAY_OUT="$MOD_DIR/system/product/overlay/ColorOST2sOverlay.apk"

log() { printf '[build-c16] %s\n' "$*"; }

# 1. Validate module.prop
grep -q '^id=coloros16_s21plus_t2s_aio_fix$' "$MOD_DIR/module.prop"
log "Validated module.prop"

# 2. Validate shell scripts (syntax + LF line endings)
while IFS= read -r -d '' shf; do
    if grep -q $'\r' "$shf"; then
        echo "ERROR: CRLF detected in $shf" >&2
        exit 1
    fi
    sh -n "$shf"
done < <(find "$MOD_DIR" -maxdepth 2 -name '*.sh' -print0)
log "Validated shell scripts (sh -n + LF)"

# 3. Validate XML files
python3 - "$MOD_DIR" <<'PY'
import os, sys, xml.etree.ElementTree as ET
root = sys.argv[1]
count = 0
for dp, _, fns in os.walk(root):
    if "/dist" in dp or "/build" in dp:
        continue
    for fn in fns:
        if fn.endswith(".xml"):
            p = os.path.join(dp, fn)
            ET.parse(p)
            count += 1
print(f"[build-c16] Validated {count} XML files")
PY

# 4. Build ColorOST2sOverlay.apk targeting SDK 36
export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
if [[ -d "$JAVA_HOME/bin" ]]; then
    export PATH="$JAVA_HOME/bin:$PATH"
fi
SDK_DIR="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
BT_DIR="$(ls -d "$SDK_DIR"/build-tools/* 2>/dev/null | sort -V | tail -n1)"
PLAT_JAR="$(ls -d "$SDK_DIR"/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -n1)"
AAPT2="$BT_DIR/aapt2"
ZIPALIGN="$BT_DIR/zipalign"
APKSIGNER="$BT_DIR/apksigner"

TMP_BUILD="$(mktemp -d)"
trap 'rm -rf "$TMP_BUILD"' EXIT

"$AAPT2" compile --dir "$OVERLAY_SRC/res" -o "$TMP_BUILD/res.zip"
"$AAPT2" link \
    -o "$TMP_BUILD/unaligned.apk" \
    -I "$PLAT_JAR" \
    --manifest "$OVERLAY_SRC/AndroidManifest.xml" \
    --min-sdk-version 35 \
    --target-sdk-version 36 \
    -R "$TMP_BUILD/res.zip" \
    --auto-add-overlay

"$ZIPALIGN" -f -p 4 "$TMP_BUILD/unaligned.apk" "$TMP_BUILD/aligned.apk"

KEYSTORE="$TMP_BUILD/debug.keystore"
keytool -genkeypair -v -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
"$APKSIGNER" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
    --out "$OVERLAY_OUT" "$TMP_BUILD/aligned.apk"
"$APKSIGNER" verify "$OVERLAY_OUT"
log "Built & signed ColorOST2sOverlay.apk (targetSdk=36): $(ls -lh "$OVERLAY_OUT" | awk '{print $5}')"

# 5. Verify required C16 patched artifacts exist
REQ_FILES=(
    "system/framework/services.jar"
    "system/framework/oplus-services.jar"
    "system/lib64/oplus_performance_shared.so"
    "system/lib64/liboplusvideoboostservice.so"
    "system/system_ext/lib64/lib_inputflingerEx.so"
    "system/system_ext/lib64/libaudioclientextimpl.so"
    "system/system_ext/lib64/libcsextimpl.so"
    "system/system_ext/bin/criticallog"
    "system/bin/t2s_bt_audio_hal.jar"
    "system/bin/t2s_face_hal.jar"
    "system/vendor/lib64/libexynoscamera3.so"
    "system/product/overlay/ColorOST2sOverlay.apk"
)
for rf in "${REQ_FILES[@]}"; do
    if [[ ! -s "$MOD_DIR/$rf" ]]; then
        echo "ERROR: Missing or empty $MOD_DIR/$rf" >&2
        exit 1
    fi
done
log "All ${#REQ_FILES[@]} required C16 module payloads verified"

# 6. Package Magisk module ZIP
mkdir -p "$OUT_DIR"
ZIP_OUT="$OUT_DIR/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip"
rm -f "$ZIP_OUT"
(
    cd "$MOD_DIR"
    zip -r9 "$ZIP_OUT" . \
        -x "overlay-source-t2s/*" "dist/*" ".git/*" "*.DS_Store"
) >/dev/null
unzip -t "$ZIP_OUT" >/dev/null
log "Packaged & verified: $ZIP_OUT ($(ls -lh "$ZIP_OUT" | awk '{print $5}'))"
