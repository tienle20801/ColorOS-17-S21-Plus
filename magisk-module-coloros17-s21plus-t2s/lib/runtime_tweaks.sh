#!/system/bin/sh
# runtime_tweaks.sh - Late-boot SE killer, Power/DT2W/120Hz settings, Doze & iptables cleanup.

disable_secure_element_crashloop() {
    setprop ctl.stop exynosaudiodump_service 2>/dev/null || true
    if pm list packages -e com.android.se 2>/dev/null | grep -q 'package:com.android.se$'; then
        pm disable-user --user 0 com.android.se >/dev/null 2>&1
        am force-stop com.android.se >/dev/null 2>&1
        log "service" "Disabled com.android.se to stop VINTF declaration crash-loop"
    fi
}

apply_power_and_gesture_settings() {
    if [ -w "$TSP_CMD" ]; then
        echo "fod_enable,1,1,0" > "$TSP_CMD" 2>/dev/null
        echo "aot_enable,1" > "$TSP_CMD" 2>/dev/null
        log "service" "Re-applied TSP fod_enable & aot_enable"
    fi

    # DT2W & suppress spurious sec_touchscreen stylus key 455 + raise-to-wake onFlip
    settings put secure double_tap_to_wake 1 2>/dev/null
    settings put secure oplus_customize_gesture_open_type 1 2>/dev/null
    settings put secure oplus_customize_gesture_double_touch 1 2>/dev/null
    settings put system double_wake_status 1 2>/dev/null
    settings put secure stylus_buttons_enabled 0 2>/dev/null
    settings put secure oplus_customize_gesture_wake_up_arouse 0 2>/dev/null
    settings put secure wake_gesture_enabled 0 2>/dev/null

    # Power button low-latency & Power Menu (no multi-press wait, no 800ms gesture suppression)
    settings put global oplus_customize_ai_power 0 2>/dev/null
    settings put system quick_turn_on_voice_assistant 0 2>/dev/null
    settings put global power_button_long_press 1 2>/dev/null
    settings put global power_button_long_press_duration_ms 350 2>/dev/null
    settings put global power_button_double_press 0 2>/dev/null
    settings put global power_button_triple_press 0 2>/dev/null
    settings put global power_button_suppression_delay_after_gesture_wake 0 2>/dev/null
    log "service" "Applied low-latency Power button (double/triple=0, suppression=0ms, long=350ms) & DT2W settings"
}

apply_display_and_network_settings() {
    settings put global restricted_networking_mode 0 2>/dev/null
    settings delete global disable_gms_apps_settings >/dev/null 2>&1 || true
    settings put global customize_control_cn_gms 0 2>/dev/null || true
    log "service" "Set restricted_networking_mode=0, cleared CN GMS restrictions"

    # Guarded ALS F2-RGB Soft-COPR opt-in (ONLY on Exynos 2100 + TMD4912 + zeroed SVC_OCTA replacement OLED)
    if [ "$(getprop ro.hardware)" = "exynos2100" ] \
        && [ "$(cat /sys/class/sensors/light_sensor/name 2>/dev/null)" = "TMD4912" ] \
        && [ "$(cat /sys/class/lcd/panel/SVC_OCTA 2>/dev/null)" = "0000000000000000000000" ] \
        && [ "$(getprop vendor.t2s.als_copr_fix)" != "0" ]; then
        setprop vendor.t2s.als_copr_fix 1
        log "service" "Enabled guarded ALS F2-RGB Soft-COPR fix (TMD4912 + zeroed SVC_OCTA)"
    fi

    for pkg in \
        com.google.android.gms \
        com.google.android.gsf \
        com.android.vending \
        com.zing.zalo \
        com.facebook.orca \
        com.google.android.gm; do
        dumpsys deviceidle whitelist "+$pkg" >/dev/null 2>&1
    done
    log "service" "Updated deviceidle Doze whitelist for GMS and push apps"
}

apply_charging_and_biometric_fixes() {
    for chg_node in /sys/class/sec/switch/afc_disable /sys/class/power_supply/battery/pd_disable; do
        if [ -w "$chg_node" ]; then
            echo 0 > "$chg_node" 2>/dev/null
        fi
    done

    pm grant com.aiunit.aon android.permission.CAMERA >/dev/null 2>&1 || true

    local _face_jar="$MODDIR/system/bin/t2s_face_hal.jar"
    [ -f "$_face_jar" ] || _face_jar="/system/bin/t2s_face_hal.jar"
    if [ -f "$_face_jar" ] && ! pgrep -x t2s_face_hal >/dev/null 2>&1; then
        mkdir -p /data/vendor_de/t2s_face
        chmod 0700 /data/vendor_de/t2s_face
        nohup env CLASSPATH="/system/framework/framework.jar:/system/framework/services.jar:$_face_jar" \
            /system/bin/app_process64 /system/bin --nice-name=t2s_face_hal \
            com.t2s.facehal.FaceHalDaemon </dev/null >>"$LOGFILE" 2>&1 &
        log "service" "Started t2s_face_hal HIDL daemon fallback in service.sh"
    fi
    log "service" "Verified fast-charging sysfs, AON permission, and Face HAL daemon"
}

ensure_als_copr_daemon_running() {
    setprop ctl.stop vendor.nfc_hal_service 2>/dev/null || true
    for _p in $(pidof t2s_nfc_hal 2>/dev/null); do
        kill -9 "$_p" 2>/dev/null || true
    done
    pm disable-user --user 0 com.oplus.nfcengineertest 2>/dev/null || true

    local _als_jar="$MODDIR/system/bin/t2s_nfc_hal.jar"
    [ -f "$_als_jar" ] || _als_jar="/system/bin/t2s_nfc_hal.jar"
    if [ -f "$_als_jar" ] && [ -z "$(pidof t2s_als_copr 2>/dev/null)" ]; then
        nohup env CLASSPATH="/system/framework/framework.jar:$_als_jar" \
            /system/bin/app_process64 /system/bin --nice-name=t2s_als_copr \
            com.t2s.nfchal.AlsOnlyDaemon </dev/null >>"$LOGFILE" 2>&1 &
        log "service" "Started t2s_als_copr ALS-only Soft-COPR daemon (NFC disabled)"
    fi
}

ensure_bt_audio_hal_running() {
    for _bt_perm in \
        android.permission.BLUETOOTH_CONNECT \
        android.permission.BLUETOOTH_SCAN \
        android.permission.BLUETOOTH_ADVERTISE; do
        pm grant com.android.systemui "$_bt_perm" >/dev/null 2>&1 || true
    done
    log "service" "Granted SystemUI runtime Bluetooth permissions (fixes SysUiBg QS Volume/Media freeze)"

    local _bt_jar="$MODDIR/system/bin/t2s_bt_audio_hal.jar"
    [ -f "$_bt_jar" ] || _bt_jar="/system/bin/t2s_bt_audio_hal.jar"
    if [ -f "$_bt_jar" ] && [ -z "$(pidof t2s_bt_audio_hal 2>/dev/null)" ]; then
        nohup env CLASSPATH="/system/framework/framework.jar:$_bt_jar" \
            /system/bin/app_process64 /system/bin --nice-name=t2s_bt_audio_hal \
            com.t2s.btaudiohal.BtAudioHalDaemon </dev/null >>"$LOGFILE" 2>&1 &
        log "service" "Started t2s_bt_audio_hal HIDL bridge daemon fallback in service.sh"
    fi
}

apply_ram_optimization() {
    # Resize zram0 to 4 GB (lz4) if currently smaller
    if [ -b /dev/block/zram0 ] && [ -f /sys/block/zram0/disksize ]; then
        local _cur_zram
        _cur_zram="$(cat /sys/block/zram0/disksize 2>/dev/null || echo 0)"
        if [ "${_cur_zram:-0}" -lt 4294967296 ] 2>/dev/null; then
            if swapoff /dev/block/zram0 2>/dev/null; then
                echo 1 > /sys/block/zram0/reset 2>/dev/null || true
                echo lz4 > /sys/block/zram0/comp_algorithm 2>/dev/null || true
                echo 4294967296 > /sys/block/zram0/disksize 2>/dev/null || true
                mkswap /dev/block/zram0 >/dev/null 2>&1 && swapon /dev/block/zram0 2>/dev/null || true
                log "service" "Resized zram0 to 4294967296 bytes (lz4)"
            else
                log "service" "Skipped zram0 resize: swapoff /dev/block/zram0 failed"
            fi
        fi
    fi

    # Tune VM swappiness & VFS cache pressure for 8 GB + 4 GB zram
    if [ -w /proc/sys/vm/swappiness ]; then
        echo 100 > /proc/sys/vm/swappiness 2>/dev/null || true
    fi
    if [ -w /proc/sys/vm/vfs_cache_pressure ]; then
        echo 80 > /proc/sys/vm/vfs_cache_pressure 2>/dev/null || true
    fi

    # Disable Safe-level China/HeyTap background bloat (non-persistent)
    for _pkg in \
        com.oplus.statistics.rom \
        com.oplus.onetrace \
        com.heytap.quicksearchbox \
        com.heytap.mcs \
        com.oplus.dmp \
        com.oplus.tips \
        com.heytap.accessory \
        com.oplus.gesture; do
        pm disable-user --user 0 "$_pkg" >/dev/null 2>&1 || true
    done
    log "service" "Applied RAM optimization (swappiness=100, vfs_cache_pressure=80, 8 bloat pkgs disabled)"
}

apply_battery_optimization() {
    # Stop continuous Mystic GSI / MediaTek debug loggers (non-Exynos or debug leftovers)
    setprop ctl.stop boot_lc_main 2>/dev/null || true
    rm -f /data/boot_lc_main.txt 2>/dev/null || true
    setprop ctl.stop emdlogger 2>/dev/null || true
    setprop ctl.stop netdiag 2>/dev/null || true
    setprop debug.oplus.video.log.enable 0 2>/dev/null || true
    setprop debug.sf.oplus_display_trace.enable 0 2>/dev/null || true

    # Preserve user's Screen refresh rate choice (0=Auto/T2sSmartVrr, 2=Standard 60Hz, 3=High 120Hz); default to 0 if unset
    _cur_rr="$(settings get secure oplus_customize_screen_refresh_rate 2>/dev/null || true)"
    if [ -z "$_cur_rr" ] || [ "$_cur_rr" = "null" ]; then
        settings put secure oplus_customize_screen_refresh_rate 0 2>/dev/null || true
        _cur_rr="0"
    fi
    if [ "$_cur_rr" = "0" ] || [ "$_cur_rr" = "3" ]; then
        settings put system peak_refresh_rate 120.00001 2>/dev/null || true
    fi
    settings delete system min_refresh_rate >/dev/null 2>&1 || true
    settings put secure adaptive_sleep 0 2>/dev/null || true

    # Disable background Wi-Fi & BLE location scanning (normal Wi-Fi/BT unaffected)
    settings put global wifi_scan_always_enabled 0 2>/dev/null || true
    settings put global ble_scan_always_enabled 0 2>/dev/null || true

    # Faster Deep Doze entry (~5-6 min screen off; GMS/Zalo/Messenger/Gmail remain whitelisted)
    # + let ColorOS native OplusHansManager freeze background apps without cgroup conflict
    settings put global device_idle_constants "inactive_to=300000,sensing_to=0,locating_to=0,location_accuracy=20.0,motion_inactive_to=60000,idle_after_inactive_to=300000" 2>/dev/null || true
    settings put global cached_apps_freezer default 2>/dev/null || true

    # Restore com.oplus.cosa for ColorOS app-launch boost hooks; disable 3 Safe-level China update/log packages
    pm enable --user 0 com.oplus.cosa >/dev/null 2>&1 || true
    for _pkg in \
        com.oplus.sau \
        com.oplus.romupdate \
        com.oplus.logkit; do
        pm disable-user --user 0 "$_pkg" >/dev/null 2>&1 || true
    done
    log "service" "Applied battery optimization (stopped boot_lc_main/emdlogger/netdiag, refresh_rate=${_cur_rr}, adaptive_sleep=0, Wi-Fi/BLE scan off, faster Doze, native HANS, 3 China update/log pkgs disabled)"
}

remove_block_rules() {
    local _table _chain _cmd _line_numbers _deleted _ln
    _table="$1"
    _chain="$2"
    _cmd="$3"
    command -v "$_cmd" >/dev/null 2>&1 || return 0
    _line_numbers="$($_cmd -t "$_table" -nvL "$_chain" --line-numbers 2>/dev/null | awk '/REJECT|DROP/ {print $1}' | sort -rn)"
    [ -z "$_line_numbers" ] && return 0
    _deleted=0
    for _ln in $_line_numbers; do
        if $_cmd -t "$_table" -D "$_chain" "$_ln" 2>/dev/null; then
            _deleted=$((_deleted + 1))
        fi
    done
    [ "$_deleted" -gt 0 ] && log "service" "Removed $_deleted REJECT/DROP rule(s) from $_cmd [$_table/$_chain]"
}

# Configure Google VoiceInteractionService & RecognitionService for "Ok Google"
apply_voice_assistant_fixes() {
    local _gsa="com.google.android.googlequicksearchbox"
    local _vis="$_gsa/com.google.android.voiceinteraction.GsaVoiceInteractionService"
    local _rec="$_gsa/com.google.android.voicesearch.serviceapi.GoogleRecognitionService"
    if pm path "$_gsa" >/dev/null 2>&1; then
        pm enable "$_rec" >/dev/null 2>&1 || true
        pm enable "$_vis" >/dev/null 2>&1 || true
        settings put secure assistant "$_vis" 2>/dev/null
        settings put secure voice_interaction_service "$_vis" 2>/dev/null
        settings put secure voice_recognition_service "$_rec" 2>/dev/null
        cmd role add-role-holder android.app.role.ASSISTANT "$_gsa" >/dev/null 2>&1 || true
        appops set "$_gsa" RECORD_AUDIO allow >/dev/null 2>&1 || true
        appops set "$_gsa" RECEIVE_AMBIENT_TRIGGER_AUDIO allow >/dev/null 2>&1 || true
        log "service" "Configured Google VoiceInteractionService & GoogleRecognitionService"
    fi
}

# Run China-ROM ColorOS netd firewall cleanup asynchronously so service.sh never blocks Magisk.
start_firewall_cleanup_async() {
    (
        sleep 45
        for chain in fw_INPUT fw_OUTPUT fw_OUTPUT_oplus_dns zte_fw_gms; do
            remove_block_rules filter "$chain" iptables
            remove_block_rules filter "$chain" ip6tables
        done
        log "service" "Completed ColorOS Google firewall iptables check"
    ) </dev/null >/dev/null 2>&1 &
}
