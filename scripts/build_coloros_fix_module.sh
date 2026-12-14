#!/usr/bin/env bash
# build_coloros_fix_module.sh - Validates and packages magisk-module-coloros-s21plus-t2s into dist/*.zip
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
MOD_SRC="$REPO_ROOT/magisk-module-coloros-s21plus-t2s"
DIST_DIR="$REPO_ROOT/dist"
OUT_ZIP="$DIST_DIR/ColorOS-S21Plus-t2s-AIO-Fix-v1.2.zip"

if [[ ! -d "$MOD_SRC" ]]; then
  echo "Error: Module directory not found: $MOD_SRC" >&2
  exit 1
fi

echo "==> [1/5] Checking module.prop required fields..."
for key in id name version versionCode author description; do
  if ! grep -q "^${key}=" "$MOD_SRC/module.prop"; then
    echo "Error: Missing '$key=' in $MOD_SRC/module.prop" >&2
    exit 1
  fi
done
echo "  module.prop OK"

echo "==> [2/5] Checking shell syntax (sh -n) and Unix LF endings..."
while IFS= read -r -d '' shfile; do
  sh -n "$shfile"
  cr_count="$(python3 -c 'import sys; data=open(sys.argv[1],"rb").read(); print(data.count(b"\r"))' "$shfile")"
  if [[ "$cr_count" -ne 0 ]]; then
    echo "Error: CRLF detected ($cr_count CR bytes) in $shfile" >&2
    exit 1
  fi
  echo "  LF + syntax OK: ${shfile#"$REPO_ROOT/"}"
done < <(find "$MOD_SRC" -type f \( -name '*.sh' -o -name 'update-binary' \) -print0)

echo "==> [3/5] Validating XML configs, brightness curve & prebuilt binaries..."
python3 - "$MOD_SRC" <<'PY'
import os, sys, xml.etree.ElementTree as ET

mod_src = sys.argv[1]
xml_files = []
for root, _, files in os.walk(mod_src):
    for fn in sorted(files):
        if fn.endswith(".xml"):
            xml_files.append(os.path.join(root, fn))

for xf in xml_files:
    tree = ET.parse(xf)
    print(f"  XML OK: {os.path.relpath(xf, mod_src)}")
    if xf.endswith(os.path.join("res", "values", "config.xml")):
        r = tree.getroot()
        names = {el.attrib.get("name"): el for el in r if "name" in el.attrib}
        def count(name):
            el = names.get(name)
            return len(list(el)) if el is not None else -1
        lv, na, bl, ns = (
            count("config_autoBrightnessLevels"),
            count("config_autoBrightnessDisplayValuesNits"),
            count("config_screenBrightnessBacklight"),
            count("config_screenBrightnessNits"),
        )
        assert lv == 26 and na == 27, f"Auto-brightness mismatch: {lv}/{na}"
        assert bl == 460 and ns == 460, f"Brightness curve mismatch: {bl}/{ns}"
        required_power_keys = [
            "config_shortPressEarlyOnPower",
            "config_doublePressOnPowerBehavior",
            "config_triplePressOnPowerBehavior",
            "config_longPressOnPowerBehavior",
            "config_animateScreenLights",
            "config_keyguardDrawnTimeout",
        ]
        missing = [k for k in required_power_keys if k not in names]
        assert not missing, f"Missing overlay power/screen keys: {missing}"
        for bio_item in ("0:2:15", "1:8:4095"):
            bio_el = names.get("config_biometric_sensors")
            assert bio_el is not None and any((c.text or "").strip() == bio_item for c in bio_el), f"Missing {bio_item} in config_biometric_sensors"
        print(f"  Brightness curves verified: auto={lv}/{na}, backlight/nits={bl}/{ns}; power/screen & biometric keys OK")
    if xf.endswith(os.path.join("res", "xml", "power_profile.xml")):
        cap = [el.text.strip() for el in tree.getroot() if el.attrib.get("name") == "battery.capacity"]
        assert cap == ["4800"], f"Unexpected power_profile battery.capacity: {cap}"
        print("  power_profile.xml verified: battery.capacity=4800")

required_bins = [
    "action.sh",
    "system/framework/services.jar",
    "system/framework/oplus-services.jar",
    "system/bin/t2s_face_hal.jar",
    "system/bin/t2s_bt_audio_hal.jar",
    "system/vendor/etc/vintf/manifest/vendor.mediatek.hardware.bluetooth.audio@2.1.xml",
    "system/app/AONService/AONService.apk",
    "system/etc/t2s/com.oplus.oplus-feature.xml",
    "system/etc/t2s/com.oplus.app-features.xml",
    "system/etc/t2s/multimedia_display_brightness_config.xml",
    "system/vendor/lib64/libexynoscamera3.so",
    "system/system_ext/bin/criticallog",
    "system/system_ext/lib64/libcomposer_ext.so",
    "system/system_ext/lib64/lib_inputflingerEx.so",
    "system/system_ext/lib64/libinputflingerextimpl.so",
    "system/system_ext/lib64/libged_sys.so",
    "system/system_ext/lib64/libaudioclientextimpl.so",
    "system/system_ext/lib64/libcsextimpl.so",
    "system/lib64/oplus_performance_shared.so",
    "system/lib64/liboplusvideoboostservice.so",
    "assets/up_param_black/logo.jpg",
    "assets/up_param_black/svb_orange.jpg",
    "assets/up_param_black/booting_warning.jpg",
    "assets/up_param_black/warning_svb.jpg",
    "assets/up_param_coloros/logo.jpg",
    "assets/bootanimation/bootanimation.zip",
    "assets/bootanimation/rbootanimation.zip",
]
for rel in required_bins:
    p = os.path.join(mod_src, rel)
    assert os.path.isfile(p) and os.path.getsize(p) > 0, f"Missing or empty prebuilt binary: {rel}"
    print(f"  Binary OK: {rel} ({os.path.getsize(p)} bytes)")
PY

echo "==> [4/5] Compiling, aligning, and signing ColorOST2sOverlay.apk..."
ANDROID_SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
BUILD_TOOLS_DIR="$ANDROID_SDK/build-tools/35.0.0"
if [[ ! -d "$BUILD_TOOLS_DIR" ]]; then
  BUILD_TOOLS_DIR="$(find "$ANDROID_SDK/build-tools" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n 1)"
fi
ANDROID_JAR="$ANDROID_SDK/platforms/android-36/android.jar"
if [[ ! -f "$ANDROID_JAR" ]]; then
  ANDROID_JAR="$(find "$ANDROID_SDK/platforms" -mindepth 2 -maxdepth 2 -name 'android.jar' | sort -V | tail -n 1)"
fi

AAPT2="$BUILD_TOOLS_DIR/aapt2"
ZIPALIGN="$BUILD_TOOLS_DIR/zipalign"
APKSIGNER="$BUILD_TOOLS_DIR/apksigner"

for bin in "$AAPT2" "$ZIPALIGN" "$APKSIGNER"; do
  if [[ ! -x "$bin" ]]; then
    echo "Error: Required Android SDK tool not executable: $bin" >&2
    exit 1
  fi
done
if [[ ! -f "$ANDROID_JAR" ]]; then
  echo "Error: android.jar not found under $ANDROID_SDK/platforms" >&2
  exit 1
fi

OVERLAY_SRC="$MOD_SRC/overlay-source-t2s"
BUILD_DIR="$OVERLAY_SRC/build"
KEYSTORE="$BUILD_DIR/overlay-debug.jks"
OVERLAY_OUT_DIR="$MOD_SRC/system/product/overlay"
OVERLAY_APK="$OVERLAY_OUT_DIR/ColorOST2sOverlay.apk"

if [[ -z "${JAVA_HOME:-}" ]]; then
  for jdk_home in \
    /opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home \
    /opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home \
    /opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home; do
    if [[ -d "$jdk_home" ]]; then
      export JAVA_HOME="$jdk_home"
      export PATH="$JAVA_HOME/bin:$PATH"
      break
    fi
  done
fi

KEYTOOL_BIN="$(command -v keytool)"
if [[ ! -x "$KEYTOOL_BIN" ]]; then
  echo "Error: keytool not found; install openjdk@17" >&2
  exit 1
fi

mkdir -p "$BUILD_DIR" "$OVERLAY_OUT_DIR"
if [[ ! -f "$KEYSTORE" ]]; then
  "$KEYTOOL_BIN" -genkeypair -v -keystore "$KEYSTORE" \
    -storepass android -keypass android -alias overlay \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=ColorOS-t2s-Overlay,O=Exynos2100,C=VN" >/dev/null 2>&1
fi

rm -f "$BUILD_DIR/res.zip" "$BUILD_DIR/unaligned.apk" "$BUILD_DIR/aligned.apk" \
      "$OVERLAY_APK" "$OVERLAY_OUT_DIR"/*.idsig

"$AAPT2" compile --dir "$OVERLAY_SRC/res" -o "$BUILD_DIR/res.zip"
"$AAPT2" link \
  -I "$ANDROID_JAR" \
  --manifest "$OVERLAY_SRC/AndroidManifest.xml" \
  -o "$BUILD_DIR/unaligned.apk" \
  "$BUILD_DIR/res.zip" \
  --auto-add-overlay \
  --min-sdk-version 30 \
  --target-sdk-version 35
"$ZIPALIGN" -f -p 4 "$BUILD_DIR/unaligned.apk" "$BUILD_DIR/aligned.apk"
"$APKSIGNER" sign \
  --v4-signing-enabled false \
  --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android --ks-key-alias overlay \
  --out "$OVERLAY_APK" \
  "$BUILD_DIR/aligned.apk"
rm -f "$OVERLAY_OUT_DIR"/*.idsig
"$APKSIGNER" verify --print-certs "$OVERLAY_APK"
echo "  Built & signed: ${OVERLAY_APK#"$REPO_ROOT/"} ($(wc -c < "$OVERLAY_APK" | tr -d ' ') bytes)"

echo "==> [5/5] Packaging flashable Magisk/KernelSU ZIP (forward slashes)..."
mkdir -p "$DIST_DIR"
python3 - "$MOD_SRC" "$OUT_ZIP" <<'PY'
import hashlib, os, sys, zipfile

mod_src, out_zip = sys.argv[1], sys.argv[2]
exec_names = {"update-binary", "customize.sh", "post-fs-data.sh", "service.sh", "action.sh"}

with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(mod_src):
        dirs[:] = sorted(d for d in dirs if d not in {"overlay-source-t2s", "dist", ".git", "__pycache__"})
        for fn in sorted(files):
            if fn == ".DS_Store":
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, mod_src).replace(os.sep, "/")
            zi = zipfile.ZipInfo(rel)
            zi.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if (fn in exec_names or fn.endswith(".sh")) else 0o644
            zi.external_attr = (0o100000 | mode) << 16
            with open(full, "rb") as f:
                zf.writestr(zi, f.read())

sha = hashlib.sha256(open(out_zip, "rb").read()).hexdigest()
sha_path = out_zip + ".sha256"
with open(sha_path, "w", encoding="utf-8") as f:
    f.write(f"{sha}  {os.path.basename(out_zip)}\n")

print(f"  Built: {out_zip} ({os.path.getsize(out_zip)} bytes)")
print(f"  SHA256: {sha}")
PY
if [[ -d "$REPO_ROOT/downloads" ]]; then
  cp -f "$OUT_ZIP" "$REPO_ROOT/downloads/"
  echo "  Synced copy to: downloads/$(basename "$OUT_ZIP")"
fi
mkdir -p "$MOD_SRC/dist"
cp -f "$OUT_ZIP" "${OUT_ZIP}.sha256" "$MOD_SRC/dist/"
VER_NAME="$(awk -F= '/^version=/{print $2; exit}' "$MOD_SRC/module.prop")"
if [[ -n "$VER_NAME" ]]; then
  VER_ZIP="$DIST_DIR/ColorOS-S21Plus-t2s-AIO-Fix-${VER_NAME}.zip"
  cp -f "$OUT_ZIP" "$VER_ZIP"
  (cd "$DIST_DIR" && shasum -a 256 "$(basename "$VER_ZIP")" > "${VER_ZIP}.sha256")
  cp -f "$VER_ZIP" "${VER_ZIP}.sha256" "$MOD_SRC/dist/"
  echo "  Synced versioned copy: dist/$(basename "$VER_ZIP")"
fi
echo "  Synced copy to: magisk-module-coloros-s21plus-t2s/dist/$(basename "$OUT_ZIP") (+ .sha256)"
