#!/system/bin/sh
# post-fs-data.sh - Early boot hardware, seccomp, sysfs & conflict cleanups for ColorOS on t2s.
MODDIR="${0%/*}"
LOGFILE="/data/local/tmp/coloros_s21plus_fix.log"
TMP_MNT="/dev/coloros_t2s_fix"

if [ -f "$MODDIR/lib/common.sh" ]; then
    . "$MODDIR/lib/common.sh"
else
    log() {
        echo "[$(date '+%Y-%m-%d %H:%M:%S')] [$1] $2" >> "$LOGFILE"
    }
fi

echo "=== ColorOS S21+ (t2s) Fix Module Boot Log ===" > "$LOGFILE"
mkdir -p "$TMP_MNT"
touch "$TMP_MNT/empty"
chmod 0644 "$TMP_MNT/empty"

# 1. Samsung SW Codec2 seccomp fix (prevents SIGSYS & StorageManagerService wedge)
C2_POLICY="/vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy"
if [ -f "$C2_POLICY" ] && grep -q '^mremap: arg3 == 3$' "$C2_POLICY" 2>/dev/null; then
    cp -f "$C2_POLICY" "$TMP_MNT/samsung.software.media.c2-base-policy"
    sed -i 's/^mremap: arg3 == 3$/mremap: 1/' "$TMP_MNT/samsung.software.media.c2-base-policy"
    chmod 0644 "$TMP_MNT/samsung.software.media.c2-base-policy"
    chcon u:object_r:vendor_configs_file:s0 "$TMP_MNT/samsung.software.media.c2-base-policy" 2>/dev/null
    mount -o bind "$TMP_MNT/samsung.software.media.c2-base-policy" "$C2_POLICY" 2>/dev/null \
        && log "post-fs-data" "Patched & bind-mounted Codec2 seccomp policy (mremap: 1)" \
        || log "post-fs-data" "Failed to bind-mount Codec2 seccomp policy"
fi

# 1.5. Patch & bind-mount /vendor/etc/audio_policy_configuration.xml to include Bluetooth A2DP HAL
AUDIO_POLICY="/vendor/etc/audio_policy_configuration.xml"
BT_AUDIO_POLICY="/vendor/etc/bluetooth_audio_policy_configuration.xml"
if [ -f "$AUDIO_POLICY" ] && [ -f "$BT_AUDIO_POLICY" ] && ! grep -q 'bluetooth_audio_policy_configuration.xml' "$AUDIO_POLICY" 2>/dev/null; then
    awk '/<\/modules>/{print "        <!-- Bluetooth Audio HAL -->\r"; print "        <xi:include href=\"bluetooth_audio_policy_configuration.xml\"/>\r"}1' \
        "$AUDIO_POLICY" > "$TMP_MNT/audio_policy_configuration.xml"
    if grep -q 'bluetooth_audio_policy_configuration.xml' "$TMP_MNT/audio_policy_configuration.xml" 2>/dev/null; then
        chmod 0644 "$TMP_MNT/audio_policy_configuration.xml"
        chcon u:object_r:vendor_configs_file:s0 "$TMP_MNT/audio_policy_configuration.xml" 2>/dev/null
        mount -o bind "$TMP_MNT/audio_policy_configuration.xml" "$AUDIO_POLICY" 2>/dev/null \
            && log "post-fs-data" "Patched & bind-mounted audio_policy_configuration.xml with bluetooth_audio_policy_configuration.xml" \
            || log "post-fs-data" "Failed to bind-mount audio_policy_configuration.xml"
    else
        rm -f "$TMP_MNT/audio_policy_configuration.xml"
        log "post-fs-data" "Failed to inject bluetooth_audio_policy_configuration.xml into audio_policy_configuration.xml"
    fi
fi

# 2. Suppress crash-looping Samsung vendor services incompatible with ColorOS GSI
for target_empty in \
    /vendor/bin/vendor.samsung.security.proca@1.0-service \
    /vendor/bin/hw/vendor.samsung.hardware.biometrics.face@3.0-service \
    /vendor/bin/hw/vendor.samsung_slsi.hardware.audio_dump@1.0-service \
    /vendor/etc/permissions/samsung.hardware.uwb.xml \
    /vendor/bin/install-recovery.sh; do
    if [ -e "$target_empty" ]; then
        mount -o bind "$TMP_MNT/empty" "$target_empty" 2>/dev/null \
            && log "post-fs-data" "Muted $target_empty"
    fi
done

# 2.5. Stop Mystic GSI continuous boot logcat writer (~1 GB/hr UFS + logd CPU drain)
setprop ctl.stop boot_lc_main 2>/dev/null || true
rm -f /data/boot_lc_main.txt 2>/dev/null || true

# 3. Neutralize source OPPO hardware configs that cause ColorOS bootloop/crashes
for opp_cfg in \
    /my_product/vendor/etc/display_apollo_list.xml \
    /my_product/etc/extension/sys_game_manager_config.json \
    /my_product/etc/extension/sys_graphic_enhancement_config.json \
    /my_product/etc/fusionlight_profile/fusionlight_Main_2_A.json; do
    if [ -f "$opp_cfg" ]; then
        mount -o bind "$TMP_MNT/empty" "$opp_cfg" 2>/dev/null \
            && log "post-fs-data" "Masked conflicting OPPO config $opp_cfg"
    fi
done

# 3.1. Disable OPPO LTPO oti-hw & transition deferrals in oplus_vrr_config.json for T2sSmartVrr
VRR_CFG="/my_product/etc/oplus_vrr_config.json"
rm -f /data/system/oplus_vrr_config.json 2>/dev/null || true
if [ -f "$VRR_CFG" ]; then
    cp -f "$VRR_CFG" "$TMP_MNT/oplus_vrr_config.json"
    sed -i \
        -e 's/"touch_idle"[[:space:]]*:[[:space:]]*true/"touch_idle": false/g' \
        -e 's/"hw_enable"[[:space:]]*:[[:space:]]*true/"hw_enable": false/g' \
        -e 's/"sw_enable"[[:space:]]*:[[:space:]]*true/"sw_enable": false/g' \
        -e 's/"deferred_mode_change"[[:space:]]*:[[:space:]]*true/"deferred_mode_change": false/g' \
        -e 's/"limit_fps_when_app_exit"[[:space:]]*:[[:space:]]*true/"limit_fps_when_app_exit": false/g' \
        "$TMP_MNT/oplus_vrr_config.json"
    chmod 0644 "$TMP_MNT/oplus_vrr_config.json"
    chcon --reference="$VRR_CFG" "$TMP_MNT/oplus_vrr_config.json" 2>/dev/null \
        || chcon u:object_r:system_file:s0 "$TMP_MNT/oplus_vrr_config.json" 2>/dev/null
    mount -o bind "$TMP_MNT/oplus_vrr_config.json" "$VRR_CFG" 2>/dev/null \
        && log "post-fs-data" "Patched & bind-mounted $VRR_CFG (disabled oti-hw & transition deferrals)" \
        || log "post-fs-data" "Failed to bind-mount $VRR_CFG"
fi

if command -v resetprop >/dev/null 2>&1; then
    for bad_prop in \
        ro.oplus.display.brightness.apollo \
        persist.brightness.apollo \
        persist.vendor.display.pxlw.iris_feature \
        persist.oplus.software.audio.right_volume_key \
        persist.oplus.software.alertslider.location \
        ro.display.underscreen.lightsensor.screenshot.period \
        ro.lcd.display.screen.underlightsensor.region \
        ro.oplus.lcd.display.screen.underlightsensor.region; do
        resetprop --delete "$bad_prop" 2>/dev/null
    done
    resetprop -n ro.product.brand "OPPO" 2>/dev/null
    resetprop -n ro.product.cpuinfo "Samsung Exynos 2100" 2>/dev/null
    resetprop -n ro.product.batterycapacity "4800" 2>/dev/null
    resetprop -n ro.oplus.display.screenSizeInches.primary "6.7" 2>/dev/null
    resetprop -n ro.oplus.display.screenhole.positon "510,20:570,80" 2>/dev/null
    resetprop -n ro.vendor.oplus.market.name "Samsung Galaxy S21+ 5G" 2>/dev/null
    resetprop -n ro.vendor.oplus.market.enname "Samsung Galaxy S21+ 5G" 2>/dev/null
    resetprop -n ro.sf.lcd_density "480" 2>/dev/null
    resetprop -n ro.oplus.density.fhd_default "480" 2>/dev/null
    resetprop -n ro.oplus.density.qhd_default "480" 2>/dev/null
    resetprop -n persist.oplus.display.defaultresolution_density "480" 2>/dev/null
    resetprop -n ro.density.screenzoom.fdh "380,420,480,540,540" 2>/dev/null
    resetprop -n ro.density.screenzoom.qdh "380,420,480,540,540" 2>/dev/null
    log "post-fs-data" "Cleared conflicting OPPO props and applied S21+ t2s device identity props"

    # 3.2. Apply persistent boot/runtime config from /data/adb/coloros_t2s_config.prop
    CFG_PROP="/data/adb/coloros_t2s_config.prop"
    NOBOOTANIM="1"
    USAP_POOL="1"
    if [ -f "$CFG_PROP" ]; then
        while IFS='=' read -r _k _v || [ -n "$_k" ]; do
            _k="${_k%%#*}"
            _k="$(printf '%s' "$_k" | tr -d ' \t\r')"
            _v="$(printf '%s' "$_v" | tr -d ' \t\r')"
            case "$_k" in
                NOBOOTANIM) [ -n "$_v" ] && NOBOOTANIM="$_v" ;;
                USAP_POOL)  [ -n "$_v" ] && USAP_POOL="$_v" ;;
            esac
        done < "$CFG_PROP"
    fi
    if [ "$NOBOOTANIM" = "1" ]; then
        resetprop -n debug.sf.nobootanimation 1 2>/dev/null
    else
        resetprop -n debug.sf.nobootanimation 0 2>/dev/null
    fi
    if [ "$USAP_POOL" = "1" ]; then
        resetprop -n dalvik.vm.usap_pool_enabled true 2>/dev/null
        resetprop -n persist.sys.usap_pool_enabled true 2>/dev/null
    else
        resetprop -n dalvik.vm.usap_pool_enabled false 2>/dev/null
        resetprop -n persist.sys.usap_pool_enabled false 2>/dev/null
    fi
    log "post-fs-data" "Applied persistent config ($CFG_PROP): NOBOOTANIM=$NOBOOTANIM, USAP_POOL=$USAP_POOL"
fi

# 3.5. Bind-mount Air Gesture (AON) feature flags into /my_product/etc/extension/
for aon_xml in com.oplus.oplus-feature.xml com.oplus.app-features.xml; do
    _src_xml="$MODDIR/system/etc/t2s/$aon_xml"
    _dst_xml="/my_product/etc/extension/$aon_xml"
    if [ -f "$_src_xml" ] && [ -f "$_dst_xml" ]; then
        cp -f "$_src_xml" "$TMP_MNT/$aon_xml"
        chmod 0644 "$TMP_MNT/$aon_xml"
        chcon --reference="$_dst_xml" "$TMP_MNT/$aon_xml" 2>/dev/null
        mount -o bind "$TMP_MNT/$aon_xml" "$_dst_xml" 2>/dev/null \
            && log "post-fs-data" "Bind-mounted Air Gesture features: $_dst_xml" \
            || log "post-fs-data" "Failed to bind-mount $_dst_xml"
    fi
done

# 3.5b. Bind-mount t2s-calibrated auto-brightness curve (expressiveness + HBM)
_src_brt="$MODDIR/system/etc/t2s/multimedia_display_brightness_config.xml"
if [ -f "$_src_brt" ]; then
    cp -f "$_src_brt" "$TMP_MNT/multimedia_display_brightness_config.xml"
    chmod 0644 "$TMP_MNT/multimedia_display_brightness_config.xml"
    chcon u:object_r:vendor_configs_file:s0 "$TMP_MNT/multimedia_display_brightness_config.xml" 2>/dev/null \
        || chcon u:object_r:system_file:s0 "$TMP_MNT/multimedia_display_brightness_config.xml" 2>/dev/null
    for _dst_brt in \
        /my_product/vendor/etc/multimedia_display_brightness_config.xml \
        /my_product/etc/multimedia_display_brightness_config.xml; do
        if [ -f "$_dst_brt" ]; then
            mount -o bind "$TMP_MNT/multimedia_display_brightness_config.xml" "$_dst_brt" 2>/dev/null \
                && log "post-fs-data" "Bind-mounted t2s auto-brightness config: $_dst_brt" \
                || log "post-fs-data" "Failed to bind-mount $_dst_brt"
        fi
    done
fi

# 3.55. Remove China-GMS cn.google.services restriction so Google Assistant / Voice Match are unlocked
CN_GMS_XML="/my_product/etc/permissions/oplus_google_cn_gms_features.xml"
if [ -f "$CN_GMS_XML" ]; then
    printf '%s\n' '<?xml version="1.0" encoding="utf-8"?>' '<permissions></permissions>' > "$TMP_MNT/empty_cn_gms.xml"
    chmod 0644 "$TMP_MNT/empty_cn_gms.xml"
    chcon --reference="$CN_GMS_XML" "$TMP_MNT/empty_cn_gms.xml" 2>/dev/null
    mount -o bind "$TMP_MNT/empty_cn_gms.xml" "$CN_GMS_XML" 2>/dev/null \
        && log "post-fs-data" "Masked cn.google.services in $CN_GMS_XML" \
        || log "post-fs-data" "Failed to mask $CN_GMS_XML"
fi

# 3.6. Bind-mount centered ColorOS bootanimation (y=1120) to align with up_param splash
for ba_zip in bootanimation.zip rbootanimation.zip; do
    _src_ba="$MODDIR/assets/bootanimation/$ba_zip"
    _dst_ba="/my_product/media/bootanimation/$ba_zip"
    if [ -f "$_src_ba" ] && [ -f "$_dst_ba" ]; then
        cp -f "$_src_ba" "$TMP_MNT/$ba_zip"
        chmod 0644 "$TMP_MNT/$ba_zip"
        chcon --reference="$_dst_ba" "$TMP_MNT/$ba_zip" 2>/dev/null
        mount -o bind "$TMP_MNT/$ba_zip" "$_dst_ba" 2>/dev/null \
            && log "post-fs-data" "Bind-mounted centered bootanimation: $_dst_ba" \
            || log "post-fs-data" "Failed to bind-mount $_dst_ba"
    fi
done

# 4. Fix sysfs ownership & SELinux contexts for TSP, DT2W, Proximity, Flash, PowerShare
for tsp_node in \
    /sys/class/sec/tsp/ear_detect_enable \
    /sys/class/sec/tsp/cmd \
    /sys/class/sec/tsp/cmd_list \
    /sys/class/sec/tsp/cmd_result \
    /sys/class/sec/tsp/cmd_status; do
    if [ -e "$tsp_node" ]; then
        chown system:system "$tsp_node" 2>/dev/null
        chcon u:object_r:sysfs_ss_writable:s0 "$tsp_node" 2>/dev/null
    fi
done

if [ -e /sys/class/sec/tsp/input/enabled ]; then
    chown system:system /sys/class/sec/tsp/input/enabled 2>/dev/null
    chcon u:object_r:sysfs_ss_writable:s0 /sys/class/sec/tsp/input/enabled 2>/dev/null
    setprop ctl.restart sec-miscpower-2-0 2>/dev/null
    log "post-fs-data" "Fixed /sys/class/sec/tsp/input/enabled & restarted sec-miscpower-2-0"
fi

if [ -e /sys/class/camera/flash/rear_flash ]; then
    chown system:system /sys/class/camera/flash/rear_flash 2>/dev/null
    chcon u:object_r:sysfs_camera_writable:s0 /sys/class/camera/flash/rear_flash 2>/dev/null
    log "post-fs-data" "Fixed rear_flash permissions"
fi

if [ -e /sys/class/power_supply/battery/wc_tx_en ]; then
    chown system:system /sys/class/power_supply/battery/wc_tx_en 2>/dev/null
    chcon u:object_r:sysfs_app_writable:s0 /sys/class/power_supply/battery/wc_tx_en 2>/dev/null
    log "post-fs-data" "Fixed wc_tx_en (Wireless PowerShare) permissions"
fi

# 5. Initialize Samsung TSP for Ultrasonic FOD (QBT2600) & Double-Tap-to-Wake
if [ -w /sys/class/sec/tsp/cmd ]; then
    echo "fod_enable,1,1,0" > /sys/class/sec/tsp/cmd 2>/dev/null
    echo "set_fod_rect,426,1743,654,1971" > /sys/class/sec/tsp/cmd 2>/dev/null
    echo "aot_enable,1" > /sys/class/sec/tsp/cmd 2>/dev/null
    log "post-fs-data" "Sent fod_enable,1,1,0 | set_fod_rect | aot_enable,1 to TSP"
fi

# 5.5. Ensure Samsung AFC / USB-PD fast charging is enabled at kernel level
for chg_node in /sys/class/sec/switch/afc_disable /sys/class/power_supply/battery/pd_disable; do
    if [ -e "$chg_node" ]; then
        chmod 0664 "$chg_node" 2>/dev/null
        echo 0 > "$chg_node" 2>/dev/null
    fi
done
log "post-fs-data" "Ensured afc_disable=0 & pd_disable=0 for Samsung Fast/PD Charging"

# 6. Start Camera2 HIDL IBiometricsFace@1.0 Face Unlock daemon before system_server binds
if [ -f "$MODDIR/system/bin/t2s_face_hal.jar" ]; then
    (
        _w=0
        while [ "$_w" -lt 40 ]; do
            [ "$(getprop init.svc.hwservicemanager)" = "running" ] && break
            sleep 0.5
            _w=$((_w + 1))
        done
        setprop ctl.stop vendor.face_hal 2>/dev/null
        pkill -x 'vendor.samsung.hardware.biometrics.face@3.0-service' 2>/dev/null || true
        pkill -x 't2s_face_hal' 2>/dev/null || true
        mkdir -p /data/vendor_de/t2s_face
        chmod 0700 /data/vendor_de/t2s_face
        nohup env CLASSPATH="/system/framework/framework.jar:/system/framework/services.jar:$MODDIR/system/bin/t2s_face_hal.jar" \
            /system/bin/app_process64 /system/bin --nice-name=t2s_face_hal \
            com.t2s.facehal.FaceHalDaemon </dev/null >>"$LOGFILE" 2>&1 &
    ) </dev/null >/dev/null 2>&1 &
    log "post-fs-data" "Queued t2s_face_hal HIDL daemon startup"
fi

# 6.5. Start HIDL android.hardware.bluetooth.audio@2.0 bridge daemon (ColorOS BT <-> Samsung ISehBluetoothAudioProvidersFactory)
if [ -f "$MODDIR/system/bin/t2s_bt_audio_hal.jar" ]; then
    (
        _w=0
        while [ "$_w" -lt 40 ]; do
            [ "$(getprop init.svc.hwservicemanager)" = "running" ] && break
            sleep 0.5
            _w=$((_w + 1))
        done
        for _p in $(pidof t2s_bt_audio_hal 2>/dev/null); do kill -9 "$_p" 2>/dev/null || true; done
        nohup env CLASSPATH="/system/framework/framework.jar:$MODDIR/system/bin/t2s_bt_audio_hal.jar" \
            /system/bin/app_process64 /system/bin --nice-name=t2s_bt_audio_hal \
            com.t2s.btaudiohal.BtAudioHalDaemon </dev/null >>"$LOGFILE" 2>&1 &
    ) </dev/null >/dev/null 2>&1 &
    log "post-fs-data" "Queued t2s_bt_audio_hal HIDL bridge daemon startup"
fi


