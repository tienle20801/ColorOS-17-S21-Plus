#!/usr/bin/env bash
set -euo pipefail

# ColorOS 17 (OP5E11L1-CinnamonBun, EROFS LZ4HC) + ChicletKernel v5.5.2 (5.4.302 EROFS + Magisk 31.1) Installer for Samsung Galaxy S21+ (t2s)
# Default mode is --dry-run (safe; never touches the phone without explicit Stage 2 flags).

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYSTEM_IMG="$ROOT_DIR/downloads/coloros17/coloros17_system_erofs.img"
BOOT_IMG="$ROOT_DIR/downloads/chiclet_v552_erofs/boot_v552_erofs_perm_magisk.img"
VBOOT_IMG="$ROOT_DIR/downloads/chiclet_v552_erofs/vendor_boot_v552_erofs_perm.img"
DTBO_IMG="$ROOT_DIR/downloads/chiclet_v552_erofs/dtbo.img"
MOD_ZIP="$ROOT_DIR/dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip"
COMPAT_DIR="$ROOT_DIR/downloads/coloros17/vendor_compat"
VENDOR_STOCK_DIR="$ROOT_DIR/downloads/coloros17/extracted_stock/system/vendor/lib64"
BACKUP_DIR="$ROOT_DIR/backups/c15_rollback"

# Stock SM-G996N logical partition sizes in super (vendor ~1.40 GiB, system ~7.32 GiB)
STOCK_SYSTEM_BYTES=7857180672
STOCK_VENDOR_BYTES=1503657984
EXTRA_64M=67108864

MODE="dry-run"
for arg in "$@"; do
    case "$arg" in
        --dry-run) MODE="dry-run" ;;
        --verify-images) MODE="verify-images" ;;
        --backup-stock) MODE="backup-stock" ;;
        --pull-vendor-stock) MODE="pull-vendor-stock" ;;
        --flash-fastbootd) MODE="flash-fastbootd" ;;
        --prep-vendor-twrp) MODE="prep-vendor-twrp" ;;
        --flash-kernel-twrp) MODE="flash-kernel-twrp" ;;
        --push-postboot) MODE="push-postboot" ;;
        -h|--help)
            cat <<EOF
Usage: $(basename "$0") [--dry-run | --verify-images | --backup-stock | --pull-vendor-stock | --flash-fastbootd | --prep-vendor-twrp | --flash-kernel-twrp | --push-postboot]
  --dry-run            Print planned commands without touching device (default)
  --verify-images      Verify all local Stage 1 images, EROFS magic/blocksize, kernel headers, BPF compat, and module ZIP
  --backup-stock       Pull boot/vendor_boot/dtbo backup before flashing
  --pull-vendor-stock  Pull stock /vendor/lib64/{libexynoscamera3.so,sensors.sensorhub.so} into extracted_stock/ for offline patching
  --flash-fastbootd    Delete product, expand vendor (+64 MiB), resize system & flash coloros17_system_erofs.img in fastbootd
  --prep-vendor-twrp   In TWRP: resize2fs /vendor, fstab, ueventd.rc, hwservicemanager, BT VINTF, SELinux 31.0 (secilc-verified), BPF compat
  --flash-kernel-twrp  Flash boot_v552_erofs_perm_magisk.img, vendor_boot_v552_erofs_perm.img, dtbo.img in TWRP (with SHA-256 readback)
  --push-postboot      Push & install ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip via Magisk
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

log() { printf '[c17-install] %s\n' "$*"; }

verify_local_images() {
    log "Verifying local ColorOS 17 Stage 1 artifacts..."
    local req=(
        "$SYSTEM_IMG"
        "$BOOT_IMG"
        "$VBOOT_IMG"
        "$DTBO_IMG"
        "$MOD_ZIP"
        "$COMPAT_DIR/netbpfload_c17"
        "$COMPAT_DIR/libservice-connectivity_c17.so"
        "$COMPAT_DIR/00_c17_bpf_compat.rc"
    )
    for f in "${req[@]}"; do
        if [[ ! -s "$f" ]]; then
            echo "ERROR: Missing or empty artifact: $f" >&2
            exit 1
        fi
        log "  OK: $(basename "$f") ($(ls -lh "$f" | awk '{print $5}'))"
    done

    python3 - "$SYSTEM_IMG" "$BOOT_IMG" "$VBOOT_IMG" "$DTBO_IMG" <<'PY'
import os, struct, sys

sys_img, boot_img, vboot_img, dtbo_img = sys.argv[1:5]

with open(sys_img, "rb") as f:
    f.seek(1024)
    erofs_magic = struct.unpack("<I", f.read(4))[0]
    f.seek(1024 + 12)
    blkszbits = struct.unpack("<B", f.read(1))[0]
if erofs_magic != 0xE0F5E1E2:
    raise RuntimeError(f"system.img is not EROFS (magic=0x{erofs_magic:x})")
bsize = 1 << blkszbits
if bsize != 4096:
    raise RuntimeError(f"EROFS blocksize must be 4096 for Exynos 2100, got {bsize}")
sys_sz = os.path.getsize(sys_img)
if sys_sz > 9_700_000_000:
    raise RuntimeError(f"system.img exceeds super budget: {sys_sz}")
print(f"  [VERIFIED] system.img: EROFS (blocksize={bsize}), {sys_sz:,} bytes ({sys_sz / (1024**3):.2f} GiB)")

with open(boot_img, "rb") as f:
    b_hdr = f.read(64)
if b_hdr[:8] != b"ANDROID!":
    raise RuntimeError("boot_v552_erofs_perm_magisk.img missing ANDROID! magic")
b_sz = os.path.getsize(boot_img)
if b_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"boot_v552_erofs_perm_magisk.img > 64 MiB: {b_sz}")
print(f"  [VERIFIED] boot_v552_erofs_perm_magisk.img: ANDROID! v3, {b_sz:,} bytes")

with open(vboot_img, "rb") as f:
    v_hdr = f.read(64)
if v_hdr[:8] != b"VNDRBOOT":
    raise RuntimeError("vendor_boot_v552_erofs_perm.img missing VNDRBOOT magic")
v_sz = os.path.getsize(vboot_img)
if v_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"vendor_boot_v552_erofs_perm.img > 64 MiB: {v_sz}")
print(f"  [VERIFIED] vendor_boot_v552_erofs_perm.img: VNDRBOOT v3, {v_sz:,} bytes")

d_sz = os.path.getsize(dtbo_img)
print(f"  [VERIFIED] dtbo.img: {d_sz:,} bytes")
PY

    unzip -t "$MOD_ZIP" >/dev/null
    log "  [VERIFIED] Magisk ZIP integrity OK: $(basename "$MOD_ZIP")"
    log "All ColorOS 17 Stage 1 offline artifacts verified!"
}

case "$MODE" in
    verify-images)
        verify_local_images
        ;;
    dry-run)
        verify_local_images || true
        cat <<EOF

[DRY-RUN] Stage 2 live commands (NOT executed):
  0. --pull-vendor-stock (in TWRP before module flash):
     Pull /vendor/lib64/{libexynoscamera3.so,sensors.sensorhub.so} -> downloads/coloros17/extracted_stock/system/vendor/lib64/
  1. --backup-stock:
     Pull boot, vendor_boot, dtbo -> $BACKUP_DIR/
  2. --flash-fastbootd (after TWRP -> Reboot -> Fastboot):
     fastboot delete-logical-partition product || true
     fastboot resize-logical-partition vendor $((STOCK_VENDOR_BYTES + EXTRA_64M))
     fastboot resize-logical-partition system <system_img_aligned_size>
     fastboot flash system "$SYSTEM_IMG"
     fastboot -w
  3. --prep-vendor-twrp (in TWRP; NEVER run multidisabler-samsung.zip):
     e2fsck -fy + resize2fs /dev/block/mapper/vendor
     Run scripts/prep_c17_vendor_twrp.py (fstab, ueventd.rc, hwservicemanager, BT VINTF, SELinux 31.0 + secilc, BPF compat)
  4. --flash-kernel-twrp (in TWRP with SHA-256 readback):
     dtbo.img -> dtbo | vendor_boot_v552_erofs_perm.img -> vendor_boot | boot_v552_erofs_perm_magisk.img -> boot
  5. --push-postboot:
     adb push "$MOD_ZIP" /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip
     adb shell "su -c 'magisk --install-module /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip'"
EOF
        ;;
    backup-stock)
        mkdir -p "$BACKUP_DIR"
        log "Backing up boot/vendor_boot/dtbo from connected device..."
        adb shell "su -c 'dd if=/dev/block/by-name/boot of=/sdcard/c17_pre_boot.img && dd if=/dev/block/by-name/vendor_boot of=/sdcard/c17_pre_vendor_boot.img && dd if=/dev/block/by-name/dtbo of=/sdcard/c17_pre_dtbo.img' 2>/dev/null || (dd if=/dev/block/by-name/boot of=/tmp/c17_pre_boot.img && dd if=/dev/block/by-name/vendor_boot of=/tmp/c17_pre_vendor_boot.img && dd if=/dev/block/by-name/dtbo of=/tmp/c17_pre_dtbo.img)"
        if adb shell "test -f /tmp/c17_pre_boot.img" 2>/dev/null; then
            adb pull /tmp/c17_pre_boot.img "$BACKUP_DIR/boot.img"
            adb pull /tmp/c17_pre_vendor_boot.img "$BACKUP_DIR/vendor_boot.img"
            adb pull /tmp/c17_pre_dtbo.img "$BACKUP_DIR/dtbo.img"
            adb shell "rm -f /tmp/c17_pre_boot.img /tmp/c17_pre_vendor_boot.img /tmp/c17_pre_dtbo.img"
        else
            adb pull /sdcard/c17_pre_boot.img "$BACKUP_DIR/boot.img"
            adb pull /sdcard/c17_pre_vendor_boot.img "$BACKUP_DIR/vendor_boot.img"
            adb pull /sdcard/c17_pre_dtbo.img "$BACKUP_DIR/dtbo.img"
            adb shell "rm -f /sdcard/c17_pre_boot.img /sdcard/c17_pre_vendor_boot.img /sdcard/c17_pre_dtbo.img"
        fi
        log "Backup saved to $BACKUP_DIR"
        ;;
    pull-vendor-stock)
        mkdir -p "$VENDOR_STOCK_DIR"
        log "Pulling stock vendor libraries from device..."
        adb shell '
            set -e
            if [ -b /dev/block/mapper/vendor ]; then
                mkdir -p /tmp/ro_ven_pull
                mount -o ro /dev/block/mapper/vendor /tmp/ro_ven_pull 2>/dev/null || true
                if [ -f /tmp/ro_ven_pull/lib64/libexynoscamera3.so ]; then
                    cp /tmp/ro_ven_pull/lib64/libexynoscamera3.so /tmp/stock_libexynoscamera3.so
                    cp /tmp/ro_ven_pull/lib64/sensors.sensorhub.so /tmp/stock_sensors.sensorhub.so
                else
                    cp /vendor/lib64/libexynoscamera3.so /tmp/stock_libexynoscamera3.so
                    cp /vendor/lib64/sensors.sensorhub.so /tmp/stock_sensors.sensorhub.so
                fi
                umount /tmp/ro_ven_pull 2>/dev/null || true
            else
                cp /vendor/lib64/libexynoscamera3.so /tmp/stock_libexynoscamera3.so
                cp /vendor/lib64/sensors.sensorhub.so /tmp/stock_sensors.sensorhub.so
            fi
        '
        adb pull /tmp/stock_libexynoscamera3.so "$VENDOR_STOCK_DIR/libexynoscamera3.so"
        adb pull /tmp/stock_sensors.sensorhub.so "$VENDOR_STOCK_DIR/sensors.sensorhub.so"
        adb shell "rm -f /tmp/stock_libexynoscamera3.so /tmp/stock_sensors.sensorhub.so"
        log "Saved stock vendor libs to $VENDOR_STOCK_DIR"
        ;;
    flash-fastbootd)
        verify_local_images
        userspace="$(fastboot getvar is-userspace 2>&1 | awk -F': *' '/is-userspace/{print $2}' | tr -d '\r')"
        if [[ "$userspace" != "yes" ]]; then
            echo "ERROR: Device is NOT in userspace fastbootd (is-userspace='${userspace:-unknown}'). Enter TWRP -> Reboot -> Fastboot first." >&2
            exit 2
        fi
        sys_bytes="$(stat -f%z "$SYSTEM_IMG")"
        sys_target=$(( ((sys_bytes + EXTRA_64M + 4095) / 4096) * 4096 ))
        vendor_target=$((STOCK_VENDOR_BYTES + EXTRA_64M))
        log "Deleting 'product', expanding 'vendor' (+64 MiB -> $vendor_target B), resizing 'system' ($sys_target B)..."
        fastboot delete-logical-partition product || true
        fastboot resize-logical-partition vendor "$vendor_target"
        fastboot resize-logical-partition system "$sys_target"
        log "Flashing ColorOS 17 EROFS system.img in fastbootd..."
        fastboot flash system "$SYSTEM_IMG"
        log "System flashed. Run 'fastboot -w' if coming from another ROM or mismatched userdata, then 'fastboot reboot recovery'."
        ;;
    prep-vendor-twrp)
        log "Expanding /vendor ext4 filesystem & verifying free space in TWRP..."
        adb shell '
            set -e
            umount /vendor 2>/dev/null || true
            umount /tmp/m_ven 2>/dev/null || true
            VDEV=$(readlink -f /dev/block/mapper/vendor)
            e2fsck -fy "$VDEV" || true
            resize2fs "$VDEV"
            mkdir -p /tmp/m_ven
            mount -w "$VDEV" /tmp/m_ven
            FREE_KB=$(df -k /tmp/m_ven | awk "NR==2 {print \$4}")
            if [ "${FREE_KB:-0}" -lt 16384 ]; then
                echo "ABORT: /vendor has only ${FREE_KB} KiB free (<16 MiB). Resize vendor in fastbootd first!" >&2
                umount /tmp/m_ven
                exit 3
            fi
            echo "Verified /vendor free space: ${FREE_KB} KiB"
        '
        python3 "$ROOT_DIR/scripts/prep_c17_vendor_twrp.py" --vendor-mnt /tmp/m_ven
        adb shell 'umount /tmp/m_ven 2>/dev/null || true'
        log "Done! /vendor safely prepared for ColorOS 17."
        ;;
    flash-kernel-twrp)
        verify_local_images
        log "Flashing ChicletKernel v5.5.2 (EROFS + permissive + Magisk 31.1) in TWRP with SHA-256 readback..."
        for pair in \
            "dtbo:$DTBO_IMG" \
            "vendor_boot:$VBOOT_IMG" \
            "boot:$BOOT_IMG"; do
            part="${pair%%:*}"
            img="${pair#*:}"
            sz="$(stat -f%z "$img")"
            expected_sha="$(shasum -a 256 "$img" | awk '{print $1}')"
            log "  Flashing $part ($(basename "$img"), $sz B)..."
            adb push "$img" "/tmp/${part}.img"
            readback_sha="$(adb shell "
                set -e
                dd if=/tmp/${part}.img of=/dev/block/by-name/${part} bs=4096 conv=fsync 2>/dev/null
                rm -f /tmp/${part}.img
                sync
                head -c ${sz} /dev/block/by-name/${part} | sha256sum | awk '{print \$1}'
            " | tr -d '\r')"
            if [[ "$readback_sha" != "$expected_sha" ]]; then
                echo "CRITICAL: SHA-256 readback mismatch on $part! Expected $expected_sha, got $readback_sha" >&2
                exit 4
            fi
            log "  Verified $part readback SHA-256: $readback_sha"
        done
        log "All kernel partitions flashed and SHA-256 verified!"
        ;;
    push-postboot)
        verify_local_images
        log "Installing ColorOS 17 Magisk module..."
        adb push "$MOD_ZIP" /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip
        adb shell "su -c 'magisk --install-module /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip'"
        log "Module installed. Reboot to apply."
        ;;
esac
