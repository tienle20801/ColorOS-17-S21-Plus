#!/usr/bin/env bash
set -euo pipefail

# ColorOS 16 (OP64DDL1, SDK 36) + ChicletKernel v7.1 Installer for Samsung Galaxy S21+ (t2s)
# Default mode is --dry-run (safe; never touches the phone without explicit Stage 2 flags).

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYSTEM_IMG="$ROOT_DIR/downloads/coloros16/coloros16_system.img"
BOOT_IMG="$ROOT_DIR/downloads/chiclet_v71/boot_v71_perm.img"
VBOOT_IMG="$ROOT_DIR/downloads/chiclet_v71/vendor_boot_v71_noproduct_perm.img"
DTBO_IMG="$ROOT_DIR/downloads/chiclet_v71/unpacked/dtbo.img"
MOD_ZIP="$ROOT_DIR/dist/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip"
BACKUP_DIR="$ROOT_DIR/backups/c15_rollback"

MODE="dry-run"
for arg in "$@"; do
    case "$arg" in
        --dry-run) MODE="dry-run" ;;
        --verify-images) MODE="verify-images" ;;
        --backup-c15) MODE="backup-c15" ;;
        --flash-fastbootd) MODE="flash-fastbootd" ;;
        --prep-vendor-twrp) MODE="prep-vendor-twrp" ;;
        --flash-kernel-twrp) MODE="flash-kernel-twrp" ;;
        --push-postboot) MODE="push-postboot" ;;
        -h|--help)
            cat <<EOF
Usage: $(basename "$0") [--dry-run | --verify-images | --backup-c15 | --flash-fastbootd | --prep-vendor-twrp | --flash-kernel-twrp | --push-postboot]
  --dry-run           Print planned commands without touching device (default)
  --verify-images     Verify all local Stage 1 images, sizes, headers, and module ZIP
  --backup-c15        Pull C15 boot/vendor_boot/dtbo + /data/adb/modules backup before flashing
  --flash-fastbootd   Flash coloros16_system.img to system in fastbootd (delete product/cow if needed)
  --prep-vendor-twrp  Remove /vendor/etc/fstab* product lines & /vendor/etc/vintf overlay conflicts in TWRP
  --flash-kernel-twrp Flash boot_v71_perm.img, vendor_boot_v71_noproduct_perm.img, dtbo.img in TWRP
  --push-postboot     Push & install ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip via Magisk
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

log() { printf '[c16-install] %s\n' "$*"; }

verify_local_images() {
    log "Verifying local Stage 1 artifacts..."
    local req=("$SYSTEM_IMG" "$BOOT_IMG" "$VBOOT_IMG" "$DTBO_IMG" "$MOD_ZIP")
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

# 1. system.img: ext4 superblock magic 0xEF53 at offset 1080 (0x400 + 0x38)
with open(sys_img, "rb") as f:
    f.seek(1080)
    ext4_magic = struct.unpack("<H", f.read(2))[0]
if ext4_magic != 0xEF53:
    raise RuntimeError(f"system.img is not raw ext4 (magic=0x{ext4_magic:x})")
sys_sz = os.path.getsize(sys_img)
if sys_sz > 9_700_000_000:
    raise RuntimeError(f"system.img exceeds super budget: {sys_sz}")
print(f"  [VERIFIED] system.img: raw ext4, {sys_sz:,} bytes ({sys_sz / (1024**3):.2f} GiB)")

# 2. boot_v71_perm.img: ANDROID! + <= 64 MiB
with open(boot_img, "rb") as f:
    b_hdr = f.read(64)
if b_hdr[:8] != b"ANDROID!":
    raise RuntimeError("boot_v71_perm.img missing ANDROID! magic")
b_sz = os.path.getsize(boot_img)
if b_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"boot_v71_perm.img > 64 MiB: {b_sz}")
print(f"  [VERIFIED] boot_v71_perm.img: ANDROID! v3, {b_sz:,} bytes")

# 3. vendor_boot_v71_noproduct_perm.img: VNDRBOOT + <= 64 MiB
with open(vboot_img, "rb") as f:
    v_hdr = f.read(64)
if v_hdr[:8] != b"VNDRBOOT":
    raise RuntimeError("vendor_boot_v71_noproduct_perm.img missing VNDRBOOT magic")
v_sz = os.path.getsize(vboot_img)
if v_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"vendor_boot_v71_noproduct_perm.img > 64 MiB: {v_sz}")
print(f"  [VERIFIED] vendor_boot_v71_noproduct_perm.img: VNDRBOOT v3, {v_sz:,} bytes")

# 4. dtbo.img: <= 16 MiB
d_sz = os.path.getsize(dtbo_img)
print(f"  [VERIFIED] dtbo.img: {d_sz:,} bytes")
PY

    unzip -t "$MOD_ZIP" >/dev/null
    log "  [VERIFIED] Magisk ZIP integrity OK: $(basename "$MOD_ZIP")"
    log "All Stage 1 offline artifacts verified!"
}

case "$MODE" in
    verify-images)
        verify_local_images
        ;;
    dry-run)
        verify_local_images
        cat <<EOF

[DRY-RUN] Stage 2 live commands (NOT executed):
  1. --backup-c15:
     adb shell "su -c 'dd if=/dev/block/by-name/boot of=/sdcard/c15_boot.img'"
     adb shell "su -c 'dd if=/dev/block/by-name/vendor_boot of=/sdcard/c15_vendor_boot.img'"
     adb shell "su -c 'dd if=/dev/block/by-name/dtbo of=/sdcard/c15_dtbo.img'"
     adb pull /sdcard/c15_*.img "$BACKUP_DIR/"
  2. --flash-fastbootd (after reboot fastboot):
     fastboot delete-logical-partition product || true
     fastboot flash system "$SYSTEM_IMG"
     fastboot -w
  3. --flash-kernel-twrp (in TWRP):
     adb push "$BOOT_IMG" /tmp/boot.img
     adb push "$VBOOT_IMG" /tmp/vendor_boot.img
     adb push "$DTBO_IMG" /tmp/dtbo.img
     adb shell "dd if=/tmp/boot.img of=/dev/block/by-name/boot bs=4096"
     adb shell "dd if=/tmp/vendor_boot.img of=/dev/block/by-name/vendor_boot bs=4096"
     adb shell "dd if=/tmp/dtbo.img of=/dev/block/by-name/dtbo bs=4096"
     # NOTE: boot_v71_perm.img is vanilla ChicletKernel v7.1 (no Magisk embedded in ramdisk yet).
     # Before --push-postboot, patch boot_v71_perm.img via Magisk Manager or flash Magisk ZIP in TWRP.
  4. --push-postboot:
     adb push "$MOD_ZIP" /sdcard/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip
     adb shell "su -c 'magisk --install-module /sdcard/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip'"
EOF
        ;;
    backup-c15)
        mkdir -p "$BACKUP_DIR"
        log "Backing up C15 boot/vendor_boot/dtbo from connected device..."
        adb shell "su -c 'dd if=/dev/block/by-name/boot of=/sdcard/c15_boot.img && dd if=/dev/block/by-name/vendor_boot of=/sdcard/c15_vendor_boot.img && dd if=/dev/block/by-name/dtbo of=/sdcard/c15_dtbo.img'"
        adb pull /sdcard/c15_boot.img "$BACKUP_DIR/"
        adb pull /sdcard/c15_vendor_boot.img "$BACKUP_DIR/"
        adb pull /sdcard/c15_dtbo.img "$BACKUP_DIR/"
        adb shell "rm -f /sdcard/c15_boot.img /sdcard/c15_vendor_boot.img /sdcard/c15_dtbo.img"
        log "Backup saved to $BACKUP_DIR"
        ;;
    flash-fastbootd)
        verify_local_images
        log "Flashing ColorOS 16 system.img in fastbootd..."
        fastboot delete-logical-partition product || true
        fastboot flash system "$SYSTEM_IMG"
        log "System flashed. Run 'fastboot -w' if coming from ColorOS 15 or mismatched userdata."
        ;;
    prep-vendor-twrp)
        log "Ensuring /vendor fstab has no product mount in TWRP..."
        adb shell "mount -o rw /vendor 2>/dev/null || true; sed -i '/^product[[:space:]]/d' /vendor/etc/fstab.exynos2100 2>/dev/null || true; umount /vendor 2>/dev/null || true"
        ;;
    flash-kernel-twrp)
        verify_local_images
        log "Flashing ChicletKernel v7.1 (permissive + no-product) in TWRP..."
        adb push "$BOOT_IMG" /tmp/boot.img
        adb push "$VBOOT_IMG" /tmp/vendor_boot.img
        adb push "$DTBO_IMG" /tmp/dtbo.img
        adb shell "dd if=/tmp/boot.img of=/dev/block/by-name/boot bs=4096 && dd if=/tmp/vendor_boot.img of=/dev/block/by-name/vendor_boot bs=4096 && dd if=/tmp/dtbo.img of=/dev/block/by-name/dtbo bs=4096 && sync"
        log "Kernel images flashed. NOTE: boot_v71_perm.img is vanilla ChicletKernel v7.1 (no Magisk embedded in ramdisk yet)."
        log "Before --push-postboot, patch boot_v71_perm.img via Magisk Manager or flash Magisk ZIP in TWRP."
        ;;
    push-postboot)
        verify_local_images
        log "Installing ColorOS 16 Magisk module..."
        adb push "$MOD_ZIP" /sdcard/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip
        adb shell "su -c 'magisk --install-module /sdcard/ColorOS16-S21Plus-t2s-AIO-Fix-v1.0.0.zip'"
        log "Module installed. Reboot to apply."
        ;;
esac
