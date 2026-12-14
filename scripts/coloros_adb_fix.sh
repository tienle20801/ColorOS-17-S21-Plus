#!/usr/bin/env bash
# coloros_adb_fix.sh - Safe post-flash ColorOS GSI/Port ADB repair helper for Galaxy S21+ (t2s).
# Defaults to --dry-run. Refuses --apply on Stock Samsung One UI unless --force is also passed.
set -euo pipefail

SERIAL=""
DRY_RUN=1
FORCE=0

DO_SKIP_OOBE=0
DO_FIX_120HZ=0
DO_FIX_NETWORK=0
DO_FIX_BT_A2DP=0
DO_FIX_FCM_DOZE=0
DO_FIX_IPTABLES=0
DO_FIX_TSP_UDFPS=0
DO_FIX_SE_CRASH=0
DO_CHECK_VOLTE=0
DO_CHECK_IPTABLES=0
DO_CHECK_CODEC2=0
DO_CHECK_VINTF=0
DO_COLLECT_LOGS=0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

usage() {
  cat <<'EOF'
Usage: coloros_adb_fix.sh [OPTIONS]

Safe ADB repair helper for ColorOS GSIs/Ports on Galaxy S21+ (t2s / SM-G996N).
By default runs in --dry-run mode (prints exact commands without mutating device).
SAFETY GUARD: Refuses --apply if Stock/One UI is detected unless --force is given.

Actions:
  --skip-oobe         Bypass stuck ColorOS OOBE / Setup Wizard
  --fix-120hz         Force peak/min refresh rate to 120.0 Hz
  --fix-network       Clear restricted_networking_mode (Wi-Fi "No Internet")
  --fix-bt-a2dp       Disable Bluetooth A2DP hardware offload (requires root for setprop)
  --fix-fcm-doze      Whitelist GMS & common apps from Doze battery kill
  --fix-iptables      Remove China-ROM REJECT/DROP rules in fw_INPUT/fw_OUTPUT/fw_OUTPUT_oplus_dns/zte_fw_gms (needs su)
  --fix-tsp-udfps     Fix TSP/Flash/PowerShare sysfs perms & write fod_enable,1,1,0 + aot_enable,1 (needs su)
  --fix-se-crash      Disable com.android.se to stop 550ms VINTF crash-loop & high CPU/watchdog reboots
  --check-volte       Read-only check of IMS/VoLTE, PhhIms, and AudioModeHelper state
  --check-iptables    Read-only check of China-ROM Google firewall iptables chains (needs su)
  --check-codec2      Read-only check of Samsung SW Codec2 seccomp policy (mremap rule)
  --check-vintf       Read-only check of /vendor/etc/vintf/manifest.xml HAL completeness & crash-looping daemons
  --collect-logs      Pull logcat/getprop/lshal into ./logs/ (read-only)
  --all               Enable all actions above

Execution mode:
  --dry-run           Print planned commands without modifying device (DEFAULT)
  --apply             Execute selected changes on device
  --force             Override One UI safety guard (NOT recommended on stock phone)
  -s, --serial <id>   Target specific ADB device serial
  -h, --help          Show this help message
EOF
}

if [[ $# -eq 0 ]]; then
  usage
  exit 0
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--serial)
      [[ $# -ge 2 ]] || { echo "Error: --serial requires a value" >&2; exit 2; }
      SERIAL="$2"
      shift 2
      ;;
    --dry-run) DRY_RUN=1; shift ;;
    --apply)   DRY_RUN=0; shift ;;
    --force)   FORCE=1; shift ;;
    --skip-oobe)      DO_SKIP_OOBE=1; shift ;;
    --fix-120hz)      DO_FIX_120HZ=1; shift ;;
    --fix-network)    DO_FIX_NETWORK=1; shift ;;
    --fix-bt-a2dp)    DO_FIX_BT_A2DP=1; shift ;;
    --fix-fcm-doze)   DO_FIX_FCM_DOZE=1; shift ;;
    --fix-iptables)   DO_FIX_IPTABLES=1; shift ;;
    --fix-tsp-udfps)  DO_FIX_TSP_UDFPS=1; shift ;;
    --fix-se-crash)   DO_FIX_SE_CRASH=1; shift ;;
    --check-volte)    DO_CHECK_VOLTE=1; shift ;;
    --check-iptables) DO_CHECK_IPTABLES=1; shift ;;
    --check-codec2)   DO_CHECK_CODEC2=1; shift ;;
    --check-vintf)    DO_CHECK_VINTF=1; shift ;;
    --collect-logs)   DO_COLLECT_LOGS=1; shift ;;
    --all)
      DO_SKIP_OOBE=1
      DO_FIX_120HZ=1
      DO_FIX_NETWORK=1
      DO_FIX_BT_A2DP=1
      DO_FIX_FCM_DOZE=1
      DO_FIX_IPTABLES=1
      DO_FIX_TSP_UDFPS=1
      DO_FIX_SE_CRASH=1
      DO_CHECK_VOLTE=1
      DO_CHECK_IPTABLES=1
      DO_CHECK_CODEC2=1
      DO_CHECK_VINTF=1
      DO_COLLECT_LOGS=1
      shift
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if ! command -v adb >/dev/null 2>&1; then
  echo "Error: 'adb' not found in PATH." >&2
  exit 1
fi

ADB_CMD=(adb)
if [[ -n "$SERIAL" ]]; then
  ADB_CMD=(adb -s "$SERIAL")
else
  devices=()
  while IFS= read -r line; do
    [[ -n "$line" ]] && devices+=("$line")
  done < <(adb devices | awk 'NR>1 && $2=="device" {print $1}')

  if [[ ${#devices[@]} -eq 0 ]]; then
    echo "Error: No authorized ADB device connected." >&2
    exit 1
  elif [[ ${#devices[@]} -gt 1 ]]; then
    echo "Error: Multiple ADB devices detected. Use --serial <id>." >&2
    exit 1
  fi
  SERIAL="${devices[0]}"
  ADB_CMD=(adb -s "$SERIAL")
fi

oneui_ver="$("${ADB_CMD[@]}" shell getprop ro.build.version.oneui 2>/dev/null | tr -d '\r' || true)"
oplus_ver="$("${ADB_CMD[@]}" shell getprop ro.build.version.oplusrom 2>/dev/null | tr -d '\r' || true)"
[[ -z "$oplus_ver" ]] && oplus_ver="$("${ADB_CMD[@]}" shell getprop ro.oplus.version.base 2>/dev/null | tr -d '\r' || true)"
model="$("${ADB_CMD[@]}" shell getprop ro.product.model 2>/dev/null | tr -d '\r' || true)"

echo "Target Device : $SERIAL ($model)"
echo "Mode          : $([[ $DRY_RUN -eq 1 ]] && echo 'DRY-RUN (no device changes)' || echo 'APPLY')"
echo "Detected ROM  : oneui=${oneui_ver:-none} | oplus=${oplus_ver:-none}"

MUTATING=$((DO_SKIP_OOBE + DO_FIX_120HZ + DO_FIX_NETWORK + DO_FIX_BT_A2DP + DO_FIX_FCM_DOZE + DO_FIX_IPTABLES + DO_FIX_TSP_UDFPS + DO_FIX_SE_CRASH))

if [[ $DRY_RUN -eq 0 && $MUTATING -gt 0 && -n "$oneui_ver" && -z "$oplus_ver" && $FORCE -eq 0 ]]; then
  echo >&2
  echo "SAFETY ABORT: Connected device '$SERIAL' is running Samsung One UI (ro.build.version.oneui=$oneui_ver), NOT ColorOS." >&2
  echo "Refusing to apply ColorOS GSI fixes to a Stock/One UI device." >&2
  echo "Use --dry-run to preview commands, or pass --force only if you truly intend to override." >&2
  exit 3
fi

run_cmd() {
  local desc="$1"
  local cmd="$2"
  echo "  [$desc]"
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "    DRY-RUN: adb -s $SERIAL shell \"$cmd\""
  else
    echo "    EXEC   : adb -s $SERIAL shell \"$cmd\""
    "${ADB_CMD[@]}" shell "$cmd"
  fi
}

if [[ $DO_SKIP_OOBE -eq 1 ]]; then
  echo
  echo "==> [Fix] Bypass ColorOS Setup Wizard (OOBE)"
  run_cmd "user_setup_complete" "settings put secure user_setup_complete 1"
  run_cmd "device_provisioned"  "settings put global device_provisioned 1"
  run_cmd "disable bootreg"     "cmd package disable-user --user 0 com.coloros.bootreg 2>/dev/null || true"
fi

if [[ $DO_FIX_120HZ -eq 1 ]]; then
  echo
  echo "==> [Fix] Force 120Hz Refresh Rate"
  run_cmd "peak_refresh_rate" "settings put system peak_refresh_rate 120.0"
  run_cmd "min_refresh_rate"  "settings put system min_refresh_rate 120.0"
fi

if [[ $DO_FIX_NETWORK -eq 1 ]]; then
  echo
  echo "==> [Fix] Clear Restricted Networking Mode"
  run_cmd "restricted_networking_mode" "settings put global restricted_networking_mode 0"
fi

if [[ $DO_FIX_BT_A2DP -eq 1 ]]; then
  echo
  echo "==> [Fix] Disable Bluetooth A2DP Hardware Offload"
  has_su="$("${ADB_CMD[@]}" shell "which su 2>/dev/null" | tr -d '\r' || true)"
  if [[ -n "$has_su" ]]; then
    run_cmd "setprop a2dp_offload" "su -c 'setprop persist.bluetooth.a2dp_offload.disabled true'"
  else
    echo "  [Notice] 'su' not found on device. In non-root ColorOS GSI, toggle:"
    echo "           Phh-Treble Settings -> Misc features -> Force disable A2DP offload"
    run_cmd "check a2dp_offload prop" "getprop persist.bluetooth.a2dp_offload.disabled"
  fi
fi

if [[ $DO_FIX_FCM_DOZE -eq 1 ]]; then
  echo
  echo "==> [Fix] Whitelist GMS & Messaging Apps from Doze"
  for pkg in com.google.android.gms com.google.android.gsf com.android.vending com.zing.zalo com.facebook.orca com.google.android.gm; do
    run_cmd "whitelist $pkg" "dumpsys deviceidle whitelist +$pkg 2>/dev/null || true"
  done
  echo "  [Note] On China-ROM ColorOS 16/17, also install ByteJuno/fcmfix-coloros in LSPosed (System Framework + com.oplus.battery)."
fi

if [[ $DO_FIX_IPTABLES -eq 1 ]]; then
  echo
  echo "==> [Fix] Purge China-ROM Google Firewall iptables REJECT/DROP rules"
  has_su="$("${ADB_CMD[@]}" shell "which su 2>/dev/null" | tr -d '\r' || true)"
  if [[ -n "$has_su" || $DRY_RUN -eq 1 ]]; then
    run_cmd "purge fw chains (ipv4+ipv6)" "su -c 'for c in fw_INPUT fw_OUTPUT fw_OUTPUT_oplus_dns zte_fw_gms; do for cmd in iptables ip6tables; do for ln in \$(\$cmd -t filter -nvL \$c --line-numbers 2>/dev/null | awk \"/REJECT|DROP/ {print \\\$1}\" | sort -rn); do \$cmd -t filter -D \$c \$ln; done; done; done'"
  else
    echo "  Skipped: requires root (su) to modify netfilter iptables rules."
  fi
fi

if [[ $DO_FIX_TSP_UDFPS -eq 1 ]]; then
  echo
  echo "==> [Fix] Samsung TSP, Touch Wake, Proximity, Flashlight, PowerShare & FOD Init"
  has_su="$("${ADB_CMD[@]}" shell "which su 2>/dev/null" | tr -d '\r' || true)"
  if [[ -n "$has_su" || $DRY_RUN -eq 1 ]]; then
    run_cmd "fix sysfs perms + fod_enable + aot_enable" "su -c 'for n in /sys/class/sec/tsp/ear_detect_enable /sys/class/sec/tsp/cmd /sys/class/sec/tsp/cmd_list /sys/class/sec/tsp/cmd_result /sys/class/sec/tsp/cmd_status /sys/class/sec/tsp/input/enabled; do [ -e \$n ] && chown system:system \$n && chcon u:object_r:sysfs_ss_writable:s0 \$n; done; [ -e /sys/class/camera/flash/rear_flash ] && chown system:system /sys/class/camera/flash/rear_flash && chcon u:object_r:sysfs_camera_writable:s0 /sys/class/camera/flash/rear_flash; [ -e /sys/class/power_supply/battery/wc_tx_en ] && chown system:system /sys/class/power_supply/battery/wc_tx_en && chcon u:object_r:sysfs_app_writable:s0 /sys/class/power_supply/battery/wc_tx_en; echo fod_enable,1,1,0 > /sys/class/sec/tsp/cmd; echo set_fod_rect,426,1743,654,1971 > /sys/class/sec/tsp/cmd; echo aot_enable,1 > /sys/class/sec/tsp/cmd'"
  else
    echo "  Skipped: requires root (su) to adjust /sys/class/sec/tsp & flash sysfs nodes."
  fi
fi

if [[ $DO_FIX_SE_CRASH -eq 1 ]]; then
  echo
  echo "==> [Fix] Disable com.android.se (Stop 550ms VINTF Declaration Crash-Loop)"
  run_cmd "disable com.android.se" "cmd package disable-user --user 0 com.android.se 2>/dev/null || pm disable-user --user 0 com.android.se"
  run_cmd "force-stop com.android.se" "am force-stop com.android.se 2>/dev/null || true"
fi

if [[ $DO_CHECK_VOLTE -eq 1 ]]; then
  echo
  echo "==> [Check] VoLTE / IMS & Audio Mode (read-only)"
  "${ADB_CMD[@]}" shell "
    echo '  init.svc.imsd           :' \$(getprop init.svc.imsd)
    echo '  persist.dbg.volte_avail :' \$(getprop persist.dbg.volte_avail_ovr)
    echo '  PhhIms installed        :' \$(pm list packages me.phh.ims 2>/dev/null)
    echo '  Audio Requested mode    :' \$(dumpsys audio 2>/dev/null | grep -m1 'Requested mode' || true)
    echo '  IMS Registry            :'
    dumpsys telephony.registry 2>/dev/null | grep -i ims | head -n 6 | sed 's/^/    /'
  " | tr -d '\r' || true
fi

if [[ $DO_CHECK_IPTABLES -eq 1 ]]; then
  echo
  echo "==> [Check] China-ROM Google Firewall iptables (read-only)"
  if [[ -n "$("${ADB_CMD[@]}" shell "which su 2>/dev/null" | tr -d '\r' || true)" ]]; then
    "${ADB_CMD[@]}" shell "su -c 'for c in fw_INPUT fw_OUTPUT fw_OUTPUT_oplus_dns zte_fw_gms; do echo \"--- IPv4 \$c ---\"; iptables -t filter -nvL \$c --line-numbers 2>/dev/null | grep -E \"REJECT|DROP\" || true; echo \"--- IPv6 \$c ---\"; ip6tables -t filter -nvL \$c --line-numbers 2>/dev/null | grep -E \"REJECT|DROP\" || true; done'" | tr -d '\r' || true
  else
    echo "  Skipped: requires root (su) to read netfilter iptables rules."
  fi
fi

if [[ $DO_CHECK_CODEC2 -eq 1 ]]; then
  echo
  echo "==> [Check] Samsung SW Codec2 Seccomp Policy (read-only)"
  "${ADB_CMD[@]}" shell "grep -E 'mremap:' /vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy 2>/dev/null || echo 'policy file not found'" | tr -d '\r' || true
fi

if [[ $DO_CHECK_VINTF -eq 1 ]]; then
  echo
  echo "==> [Check] Vendor VINTF Manifest & Native HAL Health (read-only)"
  "${ADB_CMD[@]}" shell "
    echo '  uptime / load         :' \$(uptime)
    echo '  camera devices        :' \$(dumpsys media.camera 2>/dev/null | awk '/Number of camera devices:/ && !found {print; found=1}')
    echo '  sec-camera-provider   :' \$(getprop init.svc.sec-camera-provider-4-0)
    for hal in vendor.samsung.hardware.camera.provider vendor.samsung_slsi.hardware.configstore vendor.samsung.hardware.snap; do
      if grep -q \"<name>\$hal</name>\" /vendor/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/*.xml 2>/dev/null; then
        echo \"  VINTF \$hal : PRESENT\"
      else
        echo \"  VINTF \$hal : MISSING (causes native SIGABRT loop!)\"
      fi
    done
  " | tr -d '\r' || true
fi

if [[ $DO_COLLECT_LOGS -eq 1 ]]; then
  echo
  echo "==> [Collect] Diagnostic Logs"
  ts="$(date '+%Y%m%d_%H%M%S')"
  log_dir="$REPO_ROOT/logs/coloros_logs_$ts"
  if [[ $DRY_RUN -eq 1 ]]; then
    echo "  DRY-RUN: Would save getprop, lshal, dumpsys display/audio/telephony, logcat -d to:"
    echo "           $log_dir"
  else
    mkdir -p "$log_dir"
    "${ADB_CMD[@]}" shell getprop > "$log_dir/getprop.txt" || true
    "${ADB_CMD[@]}" shell lshal > "$log_dir/lshal.txt" 2>/dev/null || true
    "${ADB_CMD[@]}" shell dumpsys telephony.registry > "$log_dir/telephony_registry.txt" 2>/dev/null || true
    "${ADB_CMD[@]}" shell dumpsys audio > "$log_dir/audio.txt" 2>/dev/null || true
    "${ADB_CMD[@]}" shell dumpsys display > "$log_dir/display.txt" 2>/dev/null || true
    "${ADB_CMD[@]}" logcat -d -t 500 > "$log_dir/logcat_tail500.txt" 2>/dev/null || true
    echo "  Saved logs to: $log_dir"
  fi
fi

echo
echo "Done."
