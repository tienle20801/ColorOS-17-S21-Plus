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
    settings put system peak_refresh_rate 120.0 2>/dev/null
    log "service" "Set restricted_networking_mode=0, peak_refresh_rate=120.0"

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
    for _bt_perm in \
        android.permission.BLUETOOTH_CONNECT \
        android.permission.BLUETOOTH_SCAN \
        android.permission.BLUETOOTH_ADVERTISE; do
        pm grant com.android.systemui "$_bt_perm" >/dev/null 2>&1 || true
    done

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
