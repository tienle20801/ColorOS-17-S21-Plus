#!/system/bin/sh
# customize.sh - Installer check for Samsung Galaxy S21+ (t2s / SM-G996N / G996B)

SKIPUNZIP=0

REPLACE="
/system/priv-app/NfcNci
"

DEVICE_PROD="$(getprop ro.product.device)"
VENDOR_DEVICE="$(getprop ro.product.vendor.device)"
BOARD_PROP="$(getprop ro.product.board)"
HARDWARE_PROP="$(getprop ro.hardware)"
ONEUI_VER="$(getprop ro.build.version.oneui)"
OPLUS_VER="$(getprop ro.build.version.oplusrom)"
[ -z "$OPLUS_VER" ] && OPLUS_VER="$(getprop ro.oplus.version.base)"

ui_print "===================================================="
ui_print " ColorOS 17 S21+ (t2s / SM-G996N) All-in-One Fix v1.0.0"
ui_print "===================================================="
ui_print "- Device : ${DEVICE_PROD:-$VENDOR_DEVICE} | Board: ${BOARD_PROP:-$HARDWARE_PROP}"

case "${DEVICE_PROD}${VENDOR_DEVICE}${BOARD_PROP}${HARDWARE_PROP}" in
  *t2s*|*exynos2100*)
    ui_print "- Verified Exynos 2100 / t2s platform."
    ;;
  *)
    ui_print "! Warning: Device does not report t2s or exynos2100."
    ui_print "! Proceeding anyway, verify compatibility carefully."
    ;;
esac

if [ -n "$ONEUI_VER" ] && [ -z "$OPLUS_VER" ]; then
  ui_print "!"
  ui_print "! WARNING: Samsung One UI ($ONEUI_VER) detected!"
  ui_print "! This module is intended for ColorOS / AOSP GSIs."
  ui_print "! Flashing on Stock One UI is NOT recommended."
  ui_print "!"
fi

set_perm_recursive "$MODPATH" 0 0 0755 0644
set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
set_perm "$MODPATH/action.sh" 0 0 0755
set_perm "$MODPATH/uninstall.sh" 0 0 0755
rm -rf /data/system/package_cache/* 2>/dev/null || true
for _libsh in "$MODPATH"/lib/*.sh; do
  [ -f "$_libsh" ] && set_perm "$_libsh" 0 0 0755
done
for _syslib in \
  "$MODPATH/system/lib64/"*.so \
  "$MODPATH/system/system_ext/lib64/"*.so; do
  [ -f "$_syslib" ] && set_perm "$_syslib" 0 0 0644 u:object_r:system_lib_file:s0
done
set_perm "$MODPATH/system/system_ext/bin/criticallog" 0 2000 0755 u:object_r:criticallog_exec:s0
set_perm "$MODPATH/system/framework/services.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/framework/oplus-services.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/bin/t2s_face_hal.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/bin/t2s_bt_audio_hal.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/bin/t2s_nfc_hal.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/product/overlay/ColorOST2sOverlay.apk" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/product/overlay/ColorOST2sWifiOverlay.apk" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/product/overlay/ColorOST2sSettingsOverlay.apk" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/app/AONService/AONService.apk" 0 0 0644 u:object_r:system_file:s0
for _t2sxml in "$MODPATH/system/etc/t2s/"*.xml; do
  [ -f "$_t2sxml" ] && set_perm "$_t2sxml" 0 0 0644 u:object_r:system_file:s0
done
set_perm "$MODPATH/system/etc/permissions/privapp-permissions-t2s-google.xml" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/system/system_ext/etc/display_brightness_config_default.xml" 0 0 0644 u:object_r:system_file:s0
for _vlib in "$MODPATH/system/vendor/lib64/"*.so; do
  [ -f "$_vlib" ] && set_perm "$_vlib" 0 0 0644 u:object_r:vendor_file:s0
done

# Promote Google App (Velvet) to /product/priv-app via zero-cost /data hardlink so
# VoiceInteractionManagerService recognizes GsaVoiceInteractionService & grants hotword perms.
GSA_BASE=""
for _gsa_cand in /data/app/*/com.google.android.googlequicksearchbox*/base.apk /data/app/com.google.android.googlequicksearchbox*/base.apk; do
  if [ -f "$_gsa_cand" ]; then
    GSA_BASE="$_gsa_cand"
  fi
done
VELVET_LINKED=0
if [ -n "$GSA_BASE" ]; then
  mkdir -p "$MODPATH/system/product/priv-app/Velvet"
  if ln -f "$GSA_BASE" "$MODPATH/system/product/priv-app/Velvet/Velvet.apk" 2>/dev/null || cp -f "$GSA_BASE" "$MODPATH/system/product/priv-app/Velvet/Velvet.apk"; then
    set_perm "$MODPATH/system/product/priv-app/Velvet" 0 0 0755 u:object_r:system_file:s0
    set_perm "$MODPATH/system/product/priv-app/Velvet/Velvet.apk" 0 0 0644 u:object_r:system_file:s0
    VELVET_LINKED=1
    ui_print "- Promoted Google App to /product/priv-app/Velvet for Ok Google / Voice Match"
  fi
fi

# Initialize persistent runtime boot config if missing (user choices preserved on upgrade)
CFG_PROP="/data/adb/coloros_t2s_config.prop"
if [ ! -f "$CFG_PROP" ]; then
  cat <<'EOF' > "$CFG_PROP"
NOBOOTANIM=0
USAP_POOL=1
EOF
  chmod 0644 "$CFG_PROP"
  ui_print "- Created default boot config: $CFG_PROP (NOBOOTANIM=0, USAP_POOL=1)"
else
  ui_print "- Preserved existing boot config: $CFG_PROP"
fi

# Keep warm ART & package caches when JARs / APKs are unchanged across module updates
FW_SHA_FILE="/data/adb/coloros_t2s_fw.sha256"
OLD_MOD_DIR="/data/adb/modules/coloros17_s21plus_t2s_aio_fix"

file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" 2>/dev/null | awk '{print $1}'
  elif [ -x /data/adb/magisk/busybox ]; then
    /data/adb/magisk/busybox sha256sum "$1" 2>/dev/null | awk '{print $1}'
  fi
}

saved_sha_for() {
  local _key="$1" _old_rel="$2" _val=""
  if [ -f "$FW_SHA_FILE" ]; then
    _val="$(awk -v k="$_key" '$1 == k {print $2; exit}' "$FW_SHA_FILE" 2>/dev/null)"
  fi
  if [ -z "$_val" ] && [ -f "$OLD_MOD_DIR/$_old_rel" ]; then
    _val="$(file_sha256 "$OLD_MOD_DIR/$_old_rel")"
  fi
  printf '%s' "$_val"
}

SVC_SHA="$(file_sha256 "$MODPATH/system/framework/services.jar")"
OP_SHA="$(file_sha256 "$MODPATH/system/framework/oplus-services.jar")"
OVL_SHA="$(file_sha256 "$MODPATH/system/product/overlay/ColorOST2sOverlay.apk")"
WOVL_SHA="$(file_sha256 "$MODPATH/system/product/overlay/ColorOST2sWifiOverlay.apk")"
SOVL_SHA="$(file_sha256 "$MODPATH/system/product/overlay/ColorOST2sSettingsOverlay.apk")"
AON_SHA="$(file_sha256 "$MODPATH/system/app/AONService/AONService.apk")"

OLD_SVC_SHA="$(saved_sha_for services.jar system/framework/services.jar)"
OLD_OP_SHA="$(saved_sha_for oplus-services.jar system/framework/oplus-services.jar)"
OLD_OVL_SHA="$(saved_sha_for ColorOST2sOverlay.apk system/product/overlay/ColorOST2sOverlay.apk)"
OLD_WOVL_SHA="$(saved_sha_for ColorOST2sWifiOverlay.apk system/product/overlay/ColorOST2sWifiOverlay.apk)"
OLD_SOVL_SHA="$(saved_sha_for ColorOST2sSettingsOverlay.apk system/product/overlay/ColorOST2sSettingsOverlay.apk)"
OLD_AON_SHA="$(saved_sha_for AONService.apk system/app/AONService/AONService.apk)"

if [ -z "$SVC_SHA" ] || [ "$SVC_SHA" != "$OLD_SVC_SHA" ]; then
  rm -f /data/misc/apexdata/com.android.art/dalvik-cache/arm64/system@framework@services.jar* 2>/dev/null
  rm -f /data/dalvik-cache/arm64/system@framework@services.jar* 2>/dev/null
  ui_print "- services.jar changed -> purged services.jar ART cache"
else
  ui_print "- services.jar unchanged -> kept warm ART cache"
fi

if [ -z "$OP_SHA" ] || [ "$OP_SHA" != "$OLD_OP_SHA" ]; then
  rm -f /data/misc/apexdata/com.android.art/dalvik-cache/arm64/system@framework@oplus-services.jar* 2>/dev/null
  rm -f /data/dalvik-cache/arm64/system@framework@oplus-services.jar* 2>/dev/null
  ui_print "- oplus-services.jar changed -> purged oplus-services.jar ART cache"
else
  ui_print "- oplus-services.jar unchanged -> kept warm ART cache"
fi

if [ "$VELVET_LINKED" -eq 1 ] || [ -z "$OVL_SHA" ] || [ "$OVL_SHA" != "$OLD_OVL_SHA" ] || [ -z "$WOVL_SHA" ] || [ "$WOVL_SHA" != "$OLD_WOVL_SHA" ] || [ -z "$SOVL_SHA" ] || [ "$SOVL_SHA" != "$OLD_SOVL_SHA" ] || [ -z "$AON_SHA" ] || [ "$AON_SHA" != "$OLD_AON_SHA" ]; then
  rm -rf /data/system/package_cache/* 2>/dev/null
  rm -f /data/resource-cache/system@product@overlay@ColorOST2s*.apk@idmap 2>/dev/null
  ui_print "- APK(s) changed -> cleared package_cache & ColorOST2s idmap cache"
else
  ui_print "- Overlay/AON APKs unchanged -> kept package_cache"
fi

cat <<EOF > "$FW_SHA_FILE"
services.jar $SVC_SHA
oplus-services.jar $OP_SHA
ColorOST2sOverlay.apk $OVL_SHA
ColorOST2sWifiOverlay.apk $WOVL_SHA
ColorOST2sSettingsOverlay.apk $SOVL_SHA
AONService.apk $AON_SHA
EOF
chmod 0644 "$FW_SHA_FILE"

ui_print "- Installed signed ColorOST2sOverlay.apk + ColorOST2sWifiOverlay.apk (4800mAh, 1080x2400, 120Hz, biometrics, Wi-Fi fix)"
ui_print "  + t2s_face_hal.jar (HIDL Face Unlock), t2s_nfc_hal.jar (ALS Soft-COPR daemon; NFC disabled) & AONService.apk (Air Gestures),"
ui_print "  + patched criticallog (0ms IOplusProject bypass), lib_inputflingerEx, libged_sys, t2s_bt_audio_hal.jar & OTA disable,"
ui_print "  + action.sh Magisk Action menu (NOBOOTANIM, USAP_POOL, up_param hide/restore)."
