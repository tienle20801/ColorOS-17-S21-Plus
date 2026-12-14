#!/usr/bin/env bash
# s21plus_adb_audit.sh - 100% READ-ONLY ADB diagnostic tool for Galaxy S21+ (t2s / SM-G996N) on macOS.
set -euo pipefail

SERIAL=""
OUTPUT_FILE=""

usage() {
  cat <<'EOF'
Usage: s21plus_adb_audit.sh [OPTIONS]

100% read-only ADB audit for Samsung Galaxy S21+ (t2s / SM-G996N / G996B)
running Stock One UI, One UI ports, AOSP/LineageOS, or ColorOS GSIs.

Options:
  -s, --serial <id>     Target specific ADB device serial
  -o, --output <file>   Save full report to <file> (also printed to stdout)
  -h, --help            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--serial)
      [[ $# -ge 2 ]] || { echo "Error: --serial requires a value" >&2; exit 2; }
      SERIAL="$2"
      shift 2
      ;;
    -o|--output)
      [[ $# -ge 2 ]] || { echo "Error: --output requires a file path" >&2; exit 2; }
      OUTPUT_FILE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if ! command -v adb >/dev/null 2>&1; then
  echo "Error: 'adb' not found in PATH. Install via: brew install android-platform-tools" >&2
  exit 1
fi

ADB_CMD=(adb)
if [[ -n "$SERIAL" ]]; then
  ADB_CMD=(adb -s "$SERIAL")
else
  mapfile_devices=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && mapfile_devices+=("$line")
  done < <(adb devices | awk 'NR>1 && $2=="device" {print $1}')

  if [[ ${#mapfile_devices[@]} -eq 0 ]]; then
    echo "Error: No authorized ADB device connected in 'device' state." >&2
    adb devices -l >&2
    exit 1
  elif [[ ${#mapfile_devices[@]} -gt 1 ]]; then
    echo "Error: Multiple ADB devices detected. Specify one with --serial <id>:" >&2
    adb devices -l >&2
    exit 1
  fi
  SERIAL="${mapfile_devices[0]}"
  ADB_CMD=(adb -s "$SERIAL")
fi

STATE="$("${ADB_CMD[@]}" get-state 2>/dev/null || true)"
if [[ "$STATE" != "device" ]]; then
  echo "Error: Device '$SERIAL' is not ready (state='$STATE')." >&2
  exit 1
fi

adb_sh() {
  "${ADB_CMD[@]}" shell "$1" 2>/dev/null | tr -d '\r' || true
}

prop() {
  adb_sh "getprop $1"
}

run_audit() {
  local model device prod_name prod_code sales_code multi_csc board modem baseband
  local build_id display_id sec_patch build_date android_ver sdk_ver oneui_ver
  local bootloader binary_bit flash_locked vbmeta_state verified_boot
  local warranty_bit vendor_warranty kg_state kg_bit oem_sys oem_setting selinux_mode
  local oplus_ver oplus_rom rom_type

  model="$(prop ro.product.model)"
  device="$(prop ro.product.device)"
  prod_name="$(prop ro.product.name)"
  prod_code="$(prop ril.product_code)"
  sales_code="$(prop ro.csc.sales_code)"
  multi_csc="$(prop ro.omc.multi_csc)"
  board="$(prop ro.product.board)"
  modem="$(prop ril.modem.board)"
  baseband="$(prop gsm.version.baseband)"
  build_id="$(prop ro.build.id)"
  display_id="$(prop ro.build.display.id)"
  sec_patch="$(prop ro.build.version.security_patch)"
  build_date="$(prop ro.build.date)"
  android_ver="$(prop ro.build.version.release)"
  sdk_ver="$(prop ro.build.version.sdk)"
  oneui_ver="$(prop ro.build.version.oneui)"
  bootloader="$(prop ro.boot.bootloader)"
  flash_locked="$(prop ro.boot.flash.locked)"
  vbmeta_state="$(prop ro.boot.vbmeta.device_state)"
  verified_boot="$(prop ro.boot.verifiedbootstate)"
  warranty_bit="$(prop ro.boot.warranty_bit)"
  vendor_warranty="$(prop ro.vendor.boot.warranty_bit)"
  kg_state="$(prop knox.kg.state)"
  kg_bit="$(prop ro.boot.kg.bit)"
  oem_sys="$(prop sys.oem_unlock_allowed)"
  oem_setting="$(adb_sh "settings get global oem_unlock_allowed")"
  selinux_mode="$(adb_sh "getenforce")"
  oplus_ver="$(prop ro.build.version.oplusrom)"
  [[ -z "$oplus_ver" ]] && oplus_ver="$(prop ro.oplus.version.base)"
  oplus_rom="$(prop ro.rom.featrue.oplus)"

  binary_bit="unknown"
  if [[ ${#bootloader} -ge 5 ]]; then
    binary_bit="${bootloader: -5:1}"
  fi

  if [[ -n "$oplus_ver" ]] || [[ -n "$oplus_rom" ]] || [[ -n "$(adb_sh "pm list packages | grep -E 'com\.oplus\.|com\.coloros\.' | head -n 1")" ]]; then
    rom_type="ColorOS / Oplus-based ROM ($oplus_ver)"
  elif [[ -n "$oneui_ver" ]]; then
    if [[ "$(prop ro.build.tags)" == "release-keys" && "$warranty_bit" == "0" && "$flash_locked" == "1" ]]; then
      rom_type="Samsung Stock One UI (version=$oneui_ver)"
    else
      rom_type="Samsung One UI / Custom One UI Port (version=$oneui_ver)"
    fi
  else
    rom_type="AOSP / LineageOS / Generic GSI"
  fi

  echo "========================================================================"
  echo "Samsung Galaxy S21+ (t2s) Read-Only ADB Audit"
  echo "Timestamp : $(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo "ADB Serial: $SERIAL"
  echo "========================================================================"
  echo
  echo "[1] DEVICE IDENTITY & HARDWARE"
  echo "  Model / Device / Name : ${model:-N/A} / ${device:-N/A} / ${prod_name:-N/A}"
  echo "  Product Code / CSC    : ${prod_code:-N/A} | sales=${sales_code:-N/A} | multi_csc=${multi_csc:-N/A}"
  echo "  SoC / Modem / Baseband: ${board:-N/A} / ${modem:-N/A} / ${baseband:-N/A}"
  echo "  SIM Slots / eSIM      : slots=$(prop ro.multisim.simslotcount) | euicc=$(adb_sh "pm list features | grep -c android.hardware.telephony.euicc || true")"
  echo "  Detected ROM Type     : $rom_type"
  echo "  Android / SDK / Patch : ${android_ver:-N/A} (SDK ${sdk_ver:-N/A}) | Patch ${sec_patch:-N/A}"
  echo "  Display ID / Build    : ${display_id:-N/A} (${build_id:-N/A})"
  echo "  Build Date            : ${build_date:-N/A}"
  echo
  echo "[2] BOOTLOADER, KNOX & SECURITY"
  echo "  Bootloader / Binary   : ${bootloader:-N/A} (Binary/Bit = ${binary_bit})"
  echo "  flash.locked / vbmeta : ${flash_locked:-N/A} / ${vbmeta_state:-N/A} (verifiedbootstate=${verified_boot:-N/A})"
  echo "  Knox Warranty Bit     : boot=${warranty_bit:-N/A} | vendor=${vendor_warranty:-N/A}"
  echo "  KG State / KG Bit     : ${kg_state:-N/A} / ${kg_bit:-N/A}"
  echo "  OEM Unlock (sys/set)  : sys=${oem_sys:-N/A} | global_setting=${oem_setting:-N/A}"
  echo "  SELinux               : ${selinux_mode:-N/A}"
  echo
  echo "[3] VENDOR, KERNEL & FILESYSTEMS"
  echo "  Vendor Release / VNDK : Android $(prop ro.vendor.build.version.release) (API $(prop ro.vendor.api_level), VNDK $(prop ro.vndk.version), first_api=$(prop ro.product.first_api_level))"
  echo "  Kernel (uname -a)     : $(adb_sh "uname -a")"
  echo "  Filesystems           : $(adb_sh "grep -E 'erofs|f2fs|ext4|overlay|bpf' /proc/filesystems | tr '\n' ' '")"
  echo "  Kernel Config Flags   :"
  adb_sh "zcat /proc/config.gz 2>/dev/null | grep -E '^(CONFIG_EROFS_FS|CONFIG_EROFS_FS_ZIP|CONFIG_EROFS_FS_XATTR|CONFIG_OVERLAY_FS|CONFIG_BPF|CONFIG_BPF_SYSCALL|CONFIG_BPF_JIT|CONFIG_F2FS_FS|CONFIG_F2FS_FS_COMPRESSION|CONFIG_F2FS_SEC_ENC_STRICT_MODE)=' | sed 's/^/    /'"
  echo
  echo "[4] MEMORY, STORAGE & DYNAMIC PARTITIONS"
  adb_sh "grep -E '^(MemTotal|MemFree|MemAvailable):' /proc/meminfo | sed 's/^/  /'"
  echo "  A/B Update / Slot     : ab_update=$(prop ro.build.ab_update) | slot=$(prop ro.boot.slot_suffix) | dynamic=$(prop ro.boot.dynamic_partitions)"
  echo "  Super Size (sda28)    : $(adb_sh "awk '\$NF==\"sda28\" {printf \"%s KiB (%.2f GiB)\", \$3, \$3/1048576}' /proc/partitions")"
  echo "  Mount Usage (df -h)   :"
  adb_sh "df -h / /vendor /product /odm /data /storage/emulated 2>/dev/null | sed 's/^/    /'"
  echo "  Key Block Partitions  :"
  adb_sh "ls -l /dev/block/by-name 2>/dev/null | grep -E ' (boot|vendor_boot|recovery|dtbo|vbmeta|vbmeta_system|super|userdata|cache|efs|sec_efs) ' | sed 's/^/    /'"
  echo
  echo "[5] DISPLAY, REFRESH RATE & SENSORS"
  echo "  Refresh Settings      : peak=$(adb_sh "settings get system peak_refresh_rate") | min=$(adb_sh "settings get system min_refresh_rate")"
  echo "  Display Info          :"
  adb_sh "dumpsys display 2>/dev/null | grep -E 'DisplayDeviceInfo|supportedModes|renderFrameRate' | head -n 5 | sed 's/^/    /'"
  echo "  Light / Prox Sensors  :"
  adb_sh "dumpsys sensorservice 2>/dev/null | grep -iE 'light|prox|als|hall' | head -n 15 | sed 's/^/    /'"
  echo
  echo "[6] HARDWARE HALS (BIOMETRIC / CAMERA / AUDIO / BT / RADIO / NFC)"
  echo "  Biometric Sensor Info :"
  adb_sh "dumpsys fingerprint 2>/dev/null | grep -E 'Product ID:|FOD :|TSP :' | head -n 5 | sed 's/^/    /'"
  adb_sh "dumpsys biometric 2>/dev/null | grep -A 3 'Sensors:' | head -n 6 | sed 's/^/    /'"
  echo "  Camera Devices Count  : $(adb_sh "dumpsys media.camera 2>/dev/null | awk '/Number of camera devices:/ && !found {print; found=1}' || echo 'N/A'")"
  echo "  Registered HALs       :"
  adb_sh "lshal 2>/dev/null | grep -E 'biometrics\.(fingerprint|face)|camera\.provider|graphics\.composer|audio@|bluetooth\.(a2dp|audio)|radio(@|\.)|nfc@|imsd' | awk '{print \"    \" \$3}' | sort -u | head -n 45"
  echo
  echo "[7] COLOROS / GSI BUG HEALTH CHECKS"
  echo "  restricted_networking_mode : $(adb_sh "settings get global restricted_networking_mode")"
  echo "  user_setup_complete        : $(adb_sh "settings get secure user_setup_complete")"
  echo "  device_provisioned         : $(adb_sh "settings get global device_provisioned")"
  echo "  a2dp_offload.disabled      : $(prop persist.bluetooth.a2dp_offload.disabled)"
  echo "  init.svc.imsd              : $(prop init.svc.imsd)"
  echo "  ril.ims.ltevoicesupport    : $(prop ril.ims.ltevoicesupport)"
  echo "  PhhIms / Treble packages   : $(adb_sh "pm list packages | grep -iE 'phh|treble|ims|oplus|coloros' | tr '\n' ' '")"
  echo "  IMS Registry Summary       :"
  adb_sh "dumpsys telephony.registry 2>/dev/null | grep -i 'ims' | head -n 8 | sed 's/^/    /'"
  echo "  Recent Crash Buffer (max 10 lines):"
  adb_sh "logcat -d -b crash -t 10 2>/dev/null | tail -n 10 | sed 's/^/    /'"
  echo "========================================================================"
}

if [[ -n "$OUTPUT_FILE" ]]; then
  mkdir -p "$(dirname "$OUTPUT_FILE")"
  run_audit | tee "$OUTPUT_FILE"
  echo "Saved audit report to: $OUTPUT_FILE" >&2
else
  run_audit
fi
