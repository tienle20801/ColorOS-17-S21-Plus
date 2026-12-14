#!/system/bin/sh
# service.sh - Late-boot orchestrator for ColorOS 16 S21+ (t2s) fixes.
MODDIR="${0%/*}"

while [ "$(getprop sys.boot_completed)" != "1" ]; do
    sleep 2
done
sleep 5

. "$MODDIR/lib/common.sh"
. "$MODDIR/lib/runtime_tweaks.sh"
. "$MODDIR/lib/tsp_power_daemon.sh"

log "service" "Boot completed (ColorOS 16). Applying runtime S21+ (t2s) fixes..."

disable_secure_element_crashloop
apply_power_and_gesture_settings
apply_display_and_network_settings
apply_charging_and_biometric_fixes
apply_voice_assistant_fixes

# Disable ColorOS OTA service on GSI so system update prompts never appear
pm disable-user --user 0 com.oplus.ota 2>/dev/null || true

start_tsp_lpm_watcher
start_dt2w_daemon
start_usb_debug_nocharge_watcher
start_firewall_cleanup_async
