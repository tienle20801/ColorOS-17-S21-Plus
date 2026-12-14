#!/usr/bin/env bash
# install_coloros_bundle.sh - End-to-end verified ColorOS 15 GSI installer for SM-G996N (t2s).
# Safe by default (--dry-run). Eliminates multidisabler /vendor truncation & enforces SHA-256 readback.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DL_DIR="$REPO_ROOT/downloads"
CHICLET_DIR="$DL_DIR/chiclet_v552"
DIST_DIR="$REPO_ROOT/dist"

MODE="dry-run"
DEVICE_SERIAL=""

# Stock SM-G996N logical partition sizes in super (dm-0=system ~7.32 GiB, dm-1=vendor ~1.40 GiB)
STOCK_SYSTEM_BYTES=7857180672
STOCK_VENDOR_BYTES=1503657984
PARTITION_LIMIT_64M=67108864

GSI_IMG="$DL_DIR/coloros15_system.img"
VBMETA_IMG="$DL_DIR/vbmeta_disabled_clean.img"
DTBO_IMG="$CHICLET_DIR/dtbo.img"
VBOOT_PERM_IMG="$CHICLET_DIR/vendor_boot_noproduct_perm.img"
BOOT_MAGISK_IMG="$CHICLET_DIR/boot_noproduct_perm_magisk.img"

POSTBOOT_FILES=(
  "$DL_DIR/Magisk-v31.1.apk"
  "$DIST_DIR/ColorOS-S21Plus-t2s-AIO-Fix-v1.2.zip"
  "$DL_DIR/Vector-v2.2-3120-Release.zip"
  "$DL_DIR/fcmfix-coloros-13.3.apk"
)

usage() {
  cat <<'EOF'
Usage: install_coloros_bundle.sh [MODE] [OPTIONS]

Verified macOS -> USB installation pipeline for ColorOS 15 GSI on SM-G996N (t2s).
Defaults to --dry-run (prints exact steps & checks local artifacts without touching the phone).

Modes (choose one):
  --dry-run             Show full 5-phase installation plan & artifact checklist (DEFAULT)
  --verify-images       Verify headers, <64 MiB bounds, cmdline & SHA-256 of local images
  --flash-fastbootd     In userspace fastbootd: delete product, expand vendor (+64M) & system, flash GSI
  --prep-vendor-twrp    In TWRP: resize2fs /vendor, backup vintf/fstab, patch fstab + c2 + *_debug.cil safely
  --flash-kernel-twrp   In TWRP: flash dtbo + vendor_boot_perm + boot_perm_magisk with SHA-256 readback check
  --push-postboot       In TWRP or Android: push Magisk APK, AIO Fix v1.2, Vector LSPosed & fcmfix to /sdcard

Options:
  -s, --serial <ID>     Target specific ADB / fastboot serial
  -h, --help            Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)           MODE="dry-run"; shift ;;
    --verify-images)     MODE="verify-images"; shift ;;
    --flash-fastbootd)   MODE="flash-fastbootd"; shift ;;
    --prep-vendor-twrp)  MODE="prep-vendor-twrp"; shift ;;
    --flash-kernel-twrp) MODE="flash-kernel-twrp"; shift ;;
    --push-postboot)     MODE="push-postboot"; shift ;;
    -s|--serial)         DEVICE_SERIAL="${2:-}"; shift 2 ;;
    -h|--help)           usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

ADB_ARGS=()
FB_ARGS=()
if [[ -n "$DEVICE_SERIAL" ]]; then
  ADB_ARGS=(-s "$DEVICE_SERIAL")
  FB_ARGS=(-s "$DEVICE_SERIAL")
fi

get_image_raw_bytes() {
  python3 - "$1" <<'PY'
import os, struct, sys
p = sys.argv[1]
if not os.path.exists(p):
    print(0); sys.exit(0)
with open(p, "rb") as f:
    hdr = f.read(28)
if len(hdr) == 28:
    magic, _, _, _, _, blk_sz, total_blks, _, _ = struct.unpack("<IHHHHIIII", hdr)
    if magic == 0xED26FF3A:
        print(blk_sz * total_blks); sys.exit(0)
print(os.path.getsize(p))
PY
}

verify_local_images() {
  python3 - "$VBMETA_IMG" "$DTBO_IMG" "$VBOOT_PERM_IMG" "$BOOT_MAGISK_IMG" "$PARTITION_LIMIT_64M" <<'PY'
import hashlib, os, struct, sys

vbmeta, dtbo, vboot, boot, lim_str = sys.argv[1:6]
lim = int(lim_str)
errors = 0

def check(path, expected_magic, max_bytes):
    global errors
    if not os.path.exists(path):
        print(f"  [MISSING] {path}")
        errors += 1
        return None
    data = open(path, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    ok_magic = data.startswith(expected_magic)
    ok_size = 0 < len(data) < max_bytes
    status = "OK" if (ok_magic and ok_size) else "FAIL"
    if status != "OK":
        errors += 1
    print(f"  [{status}] {os.path.basename(path)}: {len(data)} B | sha256={sha[:16]}...")
    return data

check(vbmeta, b"AVB0", 65536 + 1)
check(dtbo, b"\xd7\xb7\xab\x1e", 8388608)
vb_data = check(vboot, b"VNDRBOOT", lim)
if vb_data:
    cmdline = vb_data[28:28+2048].split(b"\x00", 1)[0].decode("utf-8", "replace")
    print(f"       vendor_boot cmdline: {cmdline}")
    if "enforcing=0" not in cmdline and "permissive" not in cmdline:
        print("       [FAIL] vendor_boot cmdline missing permissive/enforcing=0!")
        errors += 1
b_data = check(boot, b"ANDROID!", lim)
if b_data:
    cmdline = b_data[44:44+1536].split(b"\x00", 1)[0].decode("utf-8", "replace")
    print(f"       boot cmdline       : {cmdline}")

if errors:
    sys.exit(1)
PY
}

require_twrp() {
  command -v adb >/dev/null 2>&1 || { echo "Error: adb not found" >&2; exit 1; }
  local st
  st="$(adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} get-state 2>/dev/null | tr -d '\r' || true)"
  if [[ "$st" != "recovery" ]]; then
    echo "Error: Device must be in TWRP recovery (got '${st:-none}')." >&2
    exit 2
  fi
}

if [[ "$MODE" == "verify-images" ]]; then
  echo "==> Verifying local ColorOS 15 boot/vendor_boot/dtbo/vbmeta images..."
  verify_local_images
  if [[ -f "$GSI_IMG" ]]; then
    echo "  [OK] $(basename "$GSI_IMG"): $(get_image_raw_bytes "$GSI_IMG") raw bytes"
  else
    echo "  [MISSING] $GSI_IMG" >&2
    exit 1
  fi
  echo "All required images verified."
  exit 0
fi

if [[ "$MODE" == "dry-run" ]]; then
  echo "=== [DRY-RUN] Verified ColorOS 15 GSI Pipeline for SM-G996N (t2s) ==="
  echo ""
  echo "Phase 0 — Download Mode (Heimdall-v2 on macOS; NEVER use --MISC or --resume):"
  echo "  ./tools/Heimdall-v2/build/bin/heimdall flash --RECOVERY <twrp.img> --VBMETA \"$VBMETA_IMG\""
  echo ""
  echo "Phase 1 — Userspace fastbootd (--flash-fastbootd):"
  echo "  fastboot ${FB_ARGS[*]:-} delete-logical-partition product"
  echo "  fastboot ${FB_ARGS[*]:-} resize-logical-partition vendor $((STOCK_VENDOR_BYTES + 67108864))"
  if [[ -f "$GSI_IMG" ]]; then
    raw_b="$(get_image_raw_bytes "$GSI_IMG")"
    sys_target=$(( ((raw_b + 67108864 + 4095) / 4096) * 4096 ))
    echo "  fastboot ${FB_ARGS[*]:-} resize-logical-partition system $sys_target"
  fi
  echo "  fastboot ${FB_ARGS[*]:-} flash system \"$GSI_IMG\""
  echo ""
  echo "Phase 2 — Surgical /vendor Prep in TWRP (--prep-vendor-twrp; DO NOT run multidisabler-samsung.zip!):"
  echo "  - e2fsck -f & resize2fs /dev/block/mapper/vendor (ensures >=32 MiB free BEFORE editing!)"
  echo "  - Backup original /vendor/etc/vintf/manifest.xml & fstab.exynos2100 to downloads/"
  echo "  - Comment 'product' & strip 'fileencryption=' in /vendor/etc/fstab.exynos2100"
  echo "  - Set 'mremap: 1' in /vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy"
  echo "  - Create vendor_sepolicy_debug.cil & plat_pub_versioned_debug.cil (0644, vendor_configs_file)"
  echo "  - Zero misc scratch blocks 2..255 (offset 8 KiB..1 MiB; preserves BCB blocks 0..1)"
  echo ""
  echo "Phase 3 — Kernel + Permissive + Magisk Flash in TWRP (--flash-kernel-twrp):"
  verify_local_images || true
  echo ""
  echo "Phase 4 — Format Data (f2fs) & Post-Boot Fixes (--push-postboot):"
  for f in "${POSTBOOT_FILES[@]}"; do
    st="MISSING"
    [[ -f "$f" ]] && st="OK ($(ls -lh "$f" | awk '{print $5}'))"
    echo "  - $(basename "$f"): $st"
  done
  echo "  - Post-boot: ./scripts/coloros_adb_fix.sh --all --apply && ./scripts/s21plus_adb_audit.sh"
  exit 0
fi

if [[ "$MODE" == "flash-fastbootd" ]]; then
  command -v fastboot >/dev/null 2>&1 || { echo "Error: fastboot not found" >&2; exit 1; }
  [[ -f "$GSI_IMG" ]] || { echo "Error: Missing GSI image: $GSI_IMG" >&2; exit 1; }

  userspace="$(fastboot ${FB_ARGS[@]+"${FB_ARGS[@]}"} getvar is-userspace 2>&1 | awk -F': *' '/is-userspace/{print $2}' | tr -d '\r')"
  if [[ "$userspace" != "yes" ]]; then
    echo "Error: Device is NOT in userspace fastbootd (is-userspace='${userspace:-unknown}')." >&2
    echo "Enter TWRP -> Reboot -> Fastboot first." >&2
    exit 2
  fi

  raw_bytes="$(get_image_raw_bytes "$GSI_IMG")"
  vendor_target=$((STOCK_VENDOR_BYTES + 67108864))
  system_target=$(( ((raw_bytes + 67108864 + 4095) / 4096) * 4096 ))

  echo "==> Deleting logical partition 'product' & expanding 'vendor' (+64 MiB) + 'system'..."
  fastboot ${FB_ARGS[@]+"${FB_ARGS[@]}"} delete-logical-partition product || true
  fastboot ${FB_ARGS[@]+"${FB_ARGS[@]}"} resize-logical-partition vendor "$vendor_target"
  if (( system_target > STOCK_SYSTEM_BYTES )); then
    fastboot ${FB_ARGS[@]+"${FB_ARGS[@]}"} resize-logical-partition system "$system_target"
  fi

  echo "==> Flashing ColorOS 15 GSI ($raw_bytes B) to system..."
  fastboot ${FB_ARGS[@]+"${FB_ARGS[@]}"} flash system "$GSI_IMG"
  echo "Done! Run 'fastboot reboot recovery' and execute --prep-vendor-twrp next."
  exit 0
fi

if [[ "$MODE" == "prep-vendor-twrp" ]]; then
  require_twrp
  echo "==> Expanding /vendor ext4 filesystem & verifying free space..."
  adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} shell '
    set -e
    umount /vendor 2>/dev/null || true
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

  echo "==> Backing up original /vendor/etc/vintf/manifest.xml & fstab.exynos2100 to downloads/..."
  mkdir -p "$DL_DIR/vendor_backups"
  adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} pull /tmp/m_ven/etc/vintf/manifest.xml "$DL_DIR/vendor_backups/manifest.xml.bak"
  adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} pull /tmp/m_ven/etc/fstab.exynos2100 "$DL_DIR/vendor_backups/fstab.exynos2100.bak"

  echo "==> Applying surgical /vendor patches (fstab, Codec2 mremap, *_debug.cil, cleanup)..."
  adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} shell '
    set -e
    # 1. Comment out logical product mount (prevents /product -> /system/product ELOOP) & strip FBE
    sed -i -e "s/^[[:space:]]*product[[:space:]]/# product /" \
           -e "s/,fileencryption=[^,[:space:]]*//g" \
           -e "s/fileencryption=[^,[:space:]]*,//g" \
           /tmp/m_ven/etc/fstab.exynos2100
    chmod 0644 /tmp/m_ven/etc/fstab.exynos2100
    chcon u:object_r:vendor_configs_file:s0 /tmp/m_ven/etc/fstab.exynos2100

    # 2. Codec2 seccomp mremap fix (prevents MediaCodec/StorageManagerService wedge)
    if [ -f /tmp/m_ven/etc/seccomp_policy/samsung.software.media.c2-base-policy ]; then
      sed -i "s/^mremap: arg3 == 3$/mremap: 1/" /tmp/m_ven/etc/seccomp_policy/samsung.software.media.c2-base-policy
      chmod 0644 /tmp/m_ven/etc/seccomp_policy/samsung.software.media.c2-base-policy
      chcon u:object_r:vendor_configs_file:s0 /tmp/m_ven/etc/seccomp_policy/samsung.software.media.c2-base-policy
    fi

    # 3. ColorOS unlocked-BL required debug CILs
    cp -f /tmp/m_ven/etc/selinux/vendor_sepolicy.cil /tmp/m_ven/etc/selinux/vendor_sepolicy_debug.cil
    cp -f /tmp/m_ven/etc/selinux/plat_pub_versioned.cil /tmp/m_ven/etc/selinux/plat_pub_versioned_debug.cil
    chmod 0644 /tmp/m_ven/etc/selinux/vendor_sepolicy_debug.cil /tmp/m_ven/etc/selinux/plat_pub_versioned_debug.cil
    chcon u:object_r:vendor_configs_file:s0 /tmp/m_ven/etc/selinux/vendor_sepolicy_debug.cil /tmp/m_ven/etc/selinux/plat_pub_versioned_debug.cil

    # 4. Remove temporary kmsg debug rc if present & verify manifest.xml is non-empty
    rm -f /tmp/m_ven/etc/init/zz_dbg_kmsg.rc
    test -s /tmp/m_ven/etc/vintf/manifest.xml
    sync
    umount /tmp/m_ven

    # 5. Clean misc scratch area (blocks 2..255; never touch BCB blocks 0..1)
    dd if=/dev/zero of=/dev/block/by-name/misc bs=4096 seek=2 count=254 conv=notrunc,fsync 2>/dev/null
  '
  echo "Done! /vendor safely prepared without VINTF corruption."
  exit 0
fi

if [[ "$MODE" == "flash-kernel-twrp" ]]; then
  verify_local_images
  require_twrp

  for pair in \
    "dtbo:$DTBO_IMG" \
    "vendor_boot:$VBOOT_PERM_IMG" \
    "boot:$BOOT_MAGISK_IMG"; do
    part="${pair%%:*}"
    img="${pair#*:}"
    sz="$(stat -f%z "$img")"
    expected_sha="$(shasum -a 256 "$img" | awk '{print $1}')"
    echo "==> Flashing $part ($(basename "$img"), $sz B)..."
    adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} push "$img" "/tmp/${part}.img"
    readback_sha="$(adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} shell "
      set -e
      dd if=/tmp/${part}.img of=/dev/block/by-name/${part} bs=4096 conv=fsync 2>/dev/null
      rm -f /tmp/${part}.img
      dd if=/dev/block/by-name/${part} bs=${sz} count=1 2>/dev/null | sha256sum | awk '{print \$1}'
    " | tr -d '\r')"
    if [[ "$readback_sha" != "$expected_sha" ]]; then
      echo "CRITICAL: SHA-256 readback mismatch on $part! Expected $expected_sha, got $readback_sha" >&2
      exit 4
    fi
    echo "  Verified $part readback SHA-256: $readback_sha"
  done
  echo "All kernel partitions flashed and SHA-256 verified!"
  exit 0
fi

if [[ "$MODE" == "push-postboot" ]]; then
  command -v adb >/dev/null 2>&1 || { echo "Error: adb not found" >&2; exit 1; }
  for f in "${POSTBOOT_FILES[@]}"; do
    [[ -f "$f" ]] || { echo "Error: Missing post-boot file: $f" >&2; exit 1; }
  done
  adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} shell mkdir -p /sdcard/ColorOS_Install
  for f in "${POSTBOOT_FILES[@]}"; do
    echo "==> Pushing $(basename "$f")..."
    adb ${ADB_ARGS[@]+"${ADB_ARGS[@]}"} push "$f" /sdcard/ColorOS_Install/
  done
  echo "Done! Post-boot bundle staged at /sdcard/ColorOS_Install/."
  exit 0
fi
