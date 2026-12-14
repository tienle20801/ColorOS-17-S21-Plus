#!/usr/bin/env bash
set -euo pipefail

# Zero-touch ColorOS 17 early /vendor + /cache boot watchdog + early-ADB logger for Galaxy S21+ (t2s / SM-G996N).
# Runs on `on post-fs` (after /cache mounts, before mount_all --late /data) so it captures logs even if /data fails to mount,
# and automatically reboots back to TWRP if sys.boot_completed != 1 within timeout.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_ROOT="$ROOT_DIR/logs"
HOST_LOG="$LOG_ROOT/c17_watchdog_host.log"
ADB_PUB="${HOME}/.android/adbkey.pub"

mkdir -p "$LOG_ROOT"

ts() { date '+%Y%m%d_%H%M%S'; }
log() {
    local msg
    msg="[$(date '+%Y-%m-%d %H:%M:%S')] [watchdog] $*"
    printf '%s\n' "$msg" | tee -a "$HOST_LOG"
}

usage() {
    cat <<EOF
Usage: $(basename "$0") <mode> [arg]
  --arm-twrp [timeout_sec]       In TWRP: pull prior logs, install /vendor watchdog (default 65s) + adb_keys, reboot, and collect
  --wait-and-collect [max_sec]   Poll adb (default 140s); collect live logs if booted or TWRP dumps if watchdog triggered
  --disarm                       Remove /vendor/etc/init/zz_c17_watchdog.rc, /vendor/bin/zz_c17_watchdog.sh, and /data/adb/post-fs-data.d/00_c17_watchdog.sh
EOF
}

ensure_twrp_mounts() {
    adb shell '
        if ! mountpoint -q /data 2>/dev/null; then
            mount -t f2fs /dev/block/by-name/userdata /data 2>/dev/null || mount /data 2>/dev/null || true
        fi
        if ! mountpoint -q /cache 2>/dev/null; then
            mount -t ext4 /dev/block/by-name/cache /cache 2>/dev/null || mount /cache 2>/dev/null || true
        fi
    '
}

print_summary() {
    local dir="$1"
    if [[ -f "$dir/c17_boot_diag/props_timeline.log" ]]; then
        echo "=== props_timeline.log (tail 30) ===" | tee -a "$HOST_LOG"
        tail -n 30 "$dir/c17_boot_diag/props_timeline.log" | tee -a "$HOST_LOG"
    elif [[ -f "$dir/props_snapshot.txt" ]]; then
        echo "=== props_snapshot.txt ===" | tee -a "$HOST_LOG"
        cat "$dir/props_snapshot.txt" | tee -a "$HOST_LOG"
    fi
    if [[ -f "$dir/c17_boot_diag/errors_summary.log" ]]; then
        echo "=== errors_summary.log (head 100) ===" | tee -a "$HOST_LOG"
        head -n 100 "$dir/c17_boot_diag/errors_summary.log" | tee -a "$HOST_LOG"
    elif [[ -f "$dir/errors_summary.log" ]]; then
        echo "=== errors_summary.log (head 100) ===" | tee -a "$HOST_LOG"
        head -n 100 "$dir/errors_summary.log" | tee -a "$HOST_LOG"
    fi
    find "$dir" -maxdepth 3 -type f -exec ls -lh {} + | tee -a "$HOST_LOG"
}

pull_twrp_artifacts() {
    local out_dir="$1"
    mkdir -p "$out_dir"
    ensure_twrp_mounts
    local found=0
    for remote in /cache/c17_boot_diag /data/local/tmp/c17_boot_diag /data/tombstones /data/anr /data/system/dropbox; do
        if adb shell "[ -d '$remote' ] && [ \"\$(ls -A '$remote' 2>/dev/null)\" ]" 2>/dev/null; then
            log "Pulling $remote -> $out_dir/"
            adb pull "$remote" "$out_dir/" >>"$HOST_LOG" 2>&1 || true
            found=1
        fi
    done
    if [[ "$found" -eq 0 ]]; then
        log "No prior crash artifacts found in /cache/c17_boot_diag, /data/local/tmp/c17_boot_diag, tombstones, anr, or dropbox."
    else
        print_summary "$out_dir"
    fi
}

collect_live_logs() {
    local out_dir="$LOG_ROOT/c17_live_$(ts)"
    mkdir -p "$out_dir"
    log "Device online in Android! Collecting live logs -> $out_dir"
    adb shell "
        echo '=== KEY PROPS ==='
        for p in sys.boot_completed ro.crypto.state vold.decrypt bpf.progs_loaded init.svc.bpfloader init.svc.vold init.svc.netd init.svc.zygote init.svc.surfaceflinger init.svc.bootanim init.svc.adbd ro.build.display.id; do
            echo \"\$p=\$(getprop \$p)\"
        done
        echo '=== UNAME / SELINUX ==='
        uname -r
        getenforce
        echo '=== MOUNTS ==='
        grep -E '(/data|/cache|/metadata|/system|/vendor)' /proc/mounts || true
    " > "$out_dir/props_snapshot.txt" 2>&1 || true

    adb shell "ps -ef" > "$out_dir/ps.txt" 2>&1 || true
    adb shell "dmesg" > "$out_dir/dmesg.log" 2>&1 || adb shell "su -c 'dmesg'" > "$out_dir/dmesg.log" 2>&1 || true
    adb logcat -d -b all -v threadtime > "$out_dir/logcat_all.log" 2>&1 || true
    adb pull /cache/c17_boot_diag "$out_dir/c17_boot_diag" >>"$HOST_LOG" 2>&1 || true

    grep -iE "mount_all|userdata|f2fs|fsck|vold|NetBpfLoad|bpfload|bpf\.progs_loaded|FATAL|SIGABRT|SIGSEGV|AndroidRuntime|zygote|system_server|avc: denied|selinux|keystore|apexd|bootanim|failed|error" \
        "$out_dir/logcat_all.log" "$out_dir/dmesg.log" 2>/dev/null | head -n 200 > "$out_dir/errors_summary.log" || true
    print_summary "$out_dir"
}

wait_and_collect() {
    local max_sec="${1:-140}"
    local elapsed=0
    log "Polling ADB for up to ${max_sec}s..."
    while (( elapsed < max_sec )); do
        local st
        st="$(adb get-state 2>/dev/null | tr -d '\r' || true)"
        if [[ "$st" == "device" ]]; then
            collect_live_logs
            return 0
        elif [[ "$st" == "recovery" ]]; then
            local out_dir="$LOG_ROOT/c17_twrp_dump_$(ts)"
            log "Watchdog returned device to TWRP! Collecting crash dumps -> $out_dir"
            pull_twrp_artifacts "$out_dir"
            return 0
        fi
        sleep 5
        elapsed=$((elapsed + 5))
        log "Waiting for device (${elapsed}/${max_sec}s)..."
    done
    log "TIMEOUT after ${max_sec}s: no ADB or TWRP recovery detected."
    return 1
}

arm_twrp() {
    local timeout_sec="${1:-65}"
    local st
    st="$(adb get-state 2>/dev/null | tr -d '\r' || true)"
    if [[ "$st" != "recovery" ]]; then
        log "ERROR: Device is not in TWRP recovery (state='${st:-none}')."
        return 2
    fi

    log "Device in TWRP. Pulling any pre-existing boot artifacts first..."
    pull_twrp_artifacts "$LOG_ROOT/c17_prev_boot_$(ts)"
    ensure_twrp_mounts

    if [[ -f "$ADB_PUB" ]]; then
        log "Installing $ADB_PUB -> /data/misc/adb/adb_keys..."
        adb shell "mkdir -p /data/misc/adb && chmod 0770 /data/misc/adb && chown 1000:2000 /data/misc/adb"
        adb push "$ADB_PUB" /data/misc/adb/adb_keys >>"$HOST_LOG" 2>&1
        adb shell "chmod 0640 /data/misc/adb/adb_keys && chown 1000:2000 /data/misc/adb/adb_keys && chcon u:object_r:adb_keys_file:s0 /data/misc/adb/adb_keys 2>/dev/null || true"
    fi

    local tmp_sh tmp_rc
    tmp_sh="$(mktemp)"
    tmp_rc="$(mktemp)"

    cat > "$tmp_sh" <<EOF
#!/system/bin/sh
# Auto-generated by c17_boot_watchdog.sh — runs on post-fs before mount_all --late /data
TIMEOUT=${timeout_sec}
DIAG_DIR="/cache/c17_boot_diag"
rm -rf "\$DIAG_DIR"
mkdir -p "\$DIAG_DIR"
chmod 0777 "\$DIAG_DIR"

# Enable early root ADB
if command -v resetprop >/dev/null 2>&1; then
    resetprop ro.debuggable 1 2>/dev/null || true
    resetprop ro.adb.secure 0 2>/dev/null || true
fi
setprop persist.sys.usb.config mtp,adb 2>/dev/null || true
setprop sys.usb.config mtp,adb 2>/dev/null || true
setprop ctl.start adbd 2>/dev/null || true

# Continuous background loggers
dmesg -w > "\$DIAG_DIR/dmesg_live.log" 2>&1 &
logcat -b all -v threadtime > "\$DIAG_DIR/logcat_live.log" 2>&1 &

# Timeline + auto-TWRP fail-safe watchdog
(
    elapsed=0
    while [ "\$elapsed" -lt "\$TIMEOUT" ]; do
        bc="\$(getprop sys.boot_completed 2>/dev/null)"
        {
            echo "=== t=\${elapsed}s ==="
            for p in sys.boot_completed ro.crypto.state vold.decrypt bpf.progs_loaded init.svc.bpfloader init.svc.vold init.svc.netd init.svc.zygote init.svc.surfaceflinger init.svc.bootanim init.svc.adbd; do
                echo "  \$p=\$(getprop \$p 2>/dev/null)"
            done
            echo "  mounts:"
            grep -E '(/data|/cache|/metadata|/system|/vendor)' /proc/mounts 2>/dev/null | sed 's/^/    /' || true
        } >> "\$DIAG_DIR/props_timeline.log" 2>&1
        if [ "\$bc" = "1" ]; then
            echo "BOOT_COMPLETED_OK at t=\${elapsed}s" >> "\$DIAG_DIR/props_timeline.log"
            ps -ef > "\$DIAG_DIR/ps_ok.log" 2>&1 || true
            exit 0
        fi
        sleep 5
        elapsed=\$((elapsed + 5))
    done

    echo "WATCHDOG_TIMEOUT at \${TIMEOUT}s — dumping final logs and rebooting to recovery..." >> "\$DIAG_DIR/props_timeline.log"
    getprop > "\$DIAG_DIR/getprop_final.log" 2>&1 || true
    ps -ef > "\$DIAG_DIR/ps_final.log" 2>&1 || true
    cat /proc/mounts > "\$DIAG_DIR/mounts_final.log" 2>&1 || true
    dmesg > "\$DIAG_DIR/dmesg_final.log" 2>&1 || true
    logcat -d -b all -v threadtime > "\$DIAG_DIR/logcat_final.log" 2>&1 || true
    grep -iE "mount_all|userdata|f2fs|fsck|vold|NetBpfLoad|bpfload|FATAL|SIGABRT|SIGSEGV|AndroidRuntime|zygote|system_server|avc: denied|selinux|keystore|apexd|failed|error" \
        "\$DIAG_DIR/logcat_final.log" "\$DIAG_DIR/dmesg_final.log" "\$DIAG_DIR/logcat_live.log" "\$DIAG_DIR/dmesg_live.log" 2>/dev/null \
        | head -n 200 > "\$DIAG_DIR/errors_summary.log" || true
    sync
    setprop sys.powerctl reboot,recovery 2>/dev/null || true
    sleep 2
    /system/bin/reboot recovery 2>/dev/null || reboot recovery 2>/dev/null || true
) </dev/null >/dev/null 2>&1 &
EOF

    cat > "$tmp_rc" <<'EOF'
service zz_c17_watchdog /system/bin/sh /vendor/bin/zz_c17_watchdog.sh
    class core
    user root
    group root
    seclabel u:r:init:s0
    oneshot
    disabled

on post-fs
    start zz_c17_watchdog
EOF

    log "Mounting /vendor rw in TWRP and installing zz_c17_watchdog..."
    adb shell '
        set -e
        umount /vendor 2>/dev/null || true
        umount /tmp/m_ven 2>/dev/null || true
        VDEV=$(readlink -f /dev/block/mapper/vendor)
        mkdir -p /tmp/m_ven
        mount -w "$VDEV" /tmp/m_ven
        FREE_KB=$(df -k /tmp/m_ven | awk "NR==2 {print \$4}")
        echo "vendor free_kb=$FREE_KB"
        test "${FREE_KB:-0}" -ge 16384
        test -s /tmp/m_ven/etc/vintf/manifest.xml
    ' | tee -a "$HOST_LOG"

    adb push "$tmp_sh" /tmp/m_ven/bin/zz_c17_watchdog.sh >>"$HOST_LOG" 2>&1
    adb push "$tmp_rc" /tmp/m_ven/etc/init/zz_c17_watchdog.rc >>"$HOST_LOG" 2>&1
    rm -f "$tmp_sh" "$tmp_rc"

    adb shell '
        set -e
        chmod 0755 /tmp/m_ven/bin/zz_c17_watchdog.sh
        chcon u:object_r:vendor_file:s0 /tmp/m_ven/bin/zz_c17_watchdog.sh
        chmod 0644 /tmp/m_ven/etc/init/zz_c17_watchdog.rc
        chcon u:object_r:vendor_configs_file:s0 /tmp/m_ven/etc/init/zz_c17_watchdog.rc
        ls -lZ /tmp/m_ven/bin/zz_c17_watchdog.sh /tmp/m_ven/etc/init/zz_c17_watchdog.rc
        sync
        umount /tmp/m_ven
    ' | tee -a "$HOST_LOG"

    log "Early /vendor watchdog armed (timeout=${timeout_sec}s). Rebooting into ColorOS 17..."
    adb reboot
    sleep 10
    wait_and_collect "$((timeout_sec + 70))"
}

disarm() {
    local st
    st="$(adb get-state 2>/dev/null | tr -d '\r' || true)"
    if [[ "$st" == "recovery" ]]; then
        ensure_twrp_mounts
        adb shell '
            set -e
            umount /vendor 2>/dev/null || true
            umount /tmp/m_ven 2>/dev/null || true
            VDEV=$(readlink -f /dev/block/mapper/vendor)
            mkdir -p /tmp/m_ven
            mount -w "$VDEV" /tmp/m_ven
            rm -f /tmp/m_ven/etc/init/zz_c17_watchdog.rc /tmp/m_ven/bin/zz_c17_watchdog.sh
            sync
            umount /tmp/m_ven
            rm -f /data/adb/post-fs-data.d/00_c17_watchdog.sh
        '
        log "Disarmed /vendor and /data watchdog from TWRP."
    elif [[ "$st" == "device" ]]; then
        adb shell "su -c 'rm -f /data/adb/post-fs-data.d/00_c17_watchdog.sh'" || true
        log "Removed /data/adb/post-fs-data.d/00_c17_watchdog.sh. Note: /vendor/etc/init/zz_c17_watchdog.rc requires TWRP to remove cleanly."
    else
        log "ERROR: Device not connected (state='${st:-none}')."
        return 2
    fi
}

case "${1:-}" in
    --arm-twrp)
        arm_twrp "${2:-65}"
        ;;
    --wait-and-collect)
        wait_and_collect "${2:-140}"
        ;;
    --disarm)
        disarm
        ;;
    -h|--help|"")
        usage
        ;;
    *)
        echo "Unknown mode: $1" >&2
        usage >&2
        exit 2
        ;;
esac
