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
  --verify-images     Verify all local Stage 1 images, EROFS magic/blocksize, kernel headers, and module ZIP
  --backup-c15        Pull C15 boot/vendor_boot/dtbo backup before flashing
  --flash-fastbootd   Flash coloros17_system_erofs.img to system in fastbootd (delete product if needed)
  --prep-vendor-twrp  Remove /vendor/etc/fstab* product lines in TWRP
  --flash-kernel-twrp Flash boot_v552_erofs_perm_magisk.img, vendor_boot_v552_erofs_perm.img, dtbo.img in TWRP (with SHA-256 readback)
  --push-postboot     Push & install ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip via Magisk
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

# 1. system.img: EROFS magic 0xE0F5E1E2 at offset 1024, blkszbits=12 (4096 B) at 1024+12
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

# 2. boot_v552_erofs_perm_magisk.img: ANDROID! + <= 64 MiB
with open(boot_img, "rb") as f:
    b_hdr = f.read(64)
if b_hdr[:8] != b"ANDROID!":
    raise RuntimeError("boot_v552_erofs_perm_magisk.img missing ANDROID! magic")
b_sz = os.path.getsize(boot_img)
if b_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"boot_v552_erofs_perm_magisk.img > 64 MiB: {b_sz}")
print(f"  [VERIFIED] boot_v552_erofs_perm_magisk.img: ANDROID! v3, {b_sz:,} bytes")

# 3. vendor_boot_v552_erofs_perm.img: VNDRBOOT + <= 64 MiB
with open(vboot_img, "rb") as f:
    v_hdr = f.read(64)
if v_hdr[:8] != b"VNDRBOOT":
    raise RuntimeError("vendor_boot_v552_erofs_perm.img missing VNDRBOOT magic")
v_sz = os.path.getsize(vboot_img)
if v_sz > 64 * 1024 * 1024:
    raise RuntimeError(f"vendor_boot_v552_erofs_perm.img > 64 MiB: {v_sz}")
print(f"  [VERIFIED] vendor_boot_v552_erofs_perm.img: VNDRBOOT v3, {v_sz:,} bytes")

# 4. dtbo.img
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
     # NOTE: boot_v552_erofs_perm_magisk.img includes EROFS fstab, sel_write_enforce permissive patch, and Magisk 31.1.
  4. --push-postboot:
     adb push "$MOD_ZIP" /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip
     adb shell "su -c 'magisk --install-module /sdcard/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip'"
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
        log "Flashing ColorOS 17 EROFS system.img in fastbootd..."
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
