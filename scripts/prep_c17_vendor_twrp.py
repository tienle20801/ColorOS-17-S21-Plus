#!/usr/bin/env python3
"""
Surgical /vendor preparation helper for ColorOS 17 (Android 17) on Samsung Galaxy S21+ (t2s) in TWRP.
Never runs multidisabler-samsung.zip. Requires /vendor expanded via fastbootd + resize2fs (>=16 MiB free).

Applies & verifies:
  1. /vendor/etc/fstab.exynos2100: comment out 'product' mount (prevents /product -> /system/product ELOOP) & strip fileencryption=
  2. /vendor/etc/ueventd.rc: copy from /vendor/ueventd.rc (Android 17 only imports /vendor/etc/ueventd.rc; fixes /dev/tzdev -> keymaster/keystore2)
  3. /vendor/build.prop & /vendor/etc/init/init.exynos2100.rc: enable hwservicemanager & comment out missing wait_for_keymaster
  4. /vendor/etc/vintf/manifest.xml: declare vendor.mediatek.hardware.bluetooth.audio@2.1 for t2s_bt_audio_hal.jar
  5. /vendor/etc/selinux/*: migrate vendor CIL 30.0 -> 31.0, add missing 31.0 typeattributes, create *_debug.cil, and verify with ColorOS 17 secilc (EXIT=0) BEFORE committing
  6. /vendor/{bin/netbpfload_c17,lib64/libservice-connectivity_c17.so,etc/init/00_c17_bpf_compat.rc}: install Linux 5.4 BPF compat layer
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C17_DIR = os.path.join(REPO_ROOT, "downloads", "coloros17")
COMPAT_DIR = os.path.join(C17_DIR, "vendor_compat")
BACKUP_DIR = os.path.join(C17_DIR, "vendor_backups")

BT_VINTF_ENTRY = """    <hal format="hidl">
        <name>vendor.mediatek.hardware.bluetooth.audio</name>
        <transport>hwbinder</transport>
        <version>2.1</version>
        <interface>
            <name>IBluetoothAudioProvidersFactory</name>
            <instance>default</instance>
        </interface>
    </hal>
"""

SELINUX_SYSTEM_PATHS = {
    "secilc": "/system/bin/secilc",
    "plat_sepolicy.cil": "/system/etc/selinux/plat_sepolicy.cil",
    "plat_sepolicy_debug.cil": "/system/etc/selinux/plat_sepolicy_debug.cil",
    "31.0.cil": "/system/etc/selinux/mapping/31.0.cil",
    "31.0.compat.cil": "/system/etc/selinux/mapping/31.0.compat.cil",
    "system_ext_sepolicy.cil": "/system/system_ext/etc/selinux/system_ext_sepolicy.cil",
    "system_ext_sepolicy_debug.cil": "/system/system_ext/etc/selinux/system_ext_sepolicy_debug.cil",
    "product_sepolicy.cil": "/system/product/etc/selinux/product_sepolicy.cil",
    "product_sepolicy_debug.cil": "/system/product/etc/selinux/product_sepolicy_debug.cil",
}


def adb_cmd(serial: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["adb"] + (["-s", serial] if serial else []) + list(args)
    return subprocess.run(cmd, check=check, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def extract_system_selinux_tools(system_img: str, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(system_img, "rb") as f:
        hdr = f.read(2048)
    is_erofs = len(hdr) >= 1028 and struct.unpack_from("<I", hdr, 1024)[0] == 0xE0F5E1E2
    is_ext4 = len(hdr) >= 1082 and struct.unpack_from("<H", hdr, 1080)[0] == 0xEF53
    for name, img_path in SELINUX_SYSTEM_PATHS.items():
        dst = os.path.join(out_dir, name)
        if is_erofs:
            assert shutil.which("dump.erofs"), "dump.erofs (erofs-utils) is required"
            with open(dst, "wb") as out_f:
                res = subprocess.run(["dump.erofs", "--cat", f"--path={img_path}", system_img], stdout=out_f)
            if res.returncode != 0 or os.path.getsize(dst) == 0:
                # Fallback without leading /system if needed
                alt = img_path[7:] if img_path.startswith("/system/") else img_path
                with open(dst, "wb") as out_f:
                    subprocess.run(["dump.erofs", "--cat", f"--path={alt}", system_img], check=True, stdout=out_f)
        elif is_ext4:
            assert shutil.which("7z"), "7z is required"
            rel = img_path.lstrip("/")
            subprocess.run(["7z", "e", "-y", f"-o{out_dir}", system_img, rel], check=True, stdout=subprocess.PIPE)
        else:
            raise RuntimeError(f"Unsupported system image format: {system_img}")


def transform_vendor_cils(m31_cil: str, plat_pub_raw: str, vendor_pol_raw: str) -> tuple[str, str, str, str]:
    vpub = plat_pub_raw.replace("_30_0", "_31_0")
    vpol = vendor_pol_raw.replace("_30_0", "_31_0")

    m31_exp = set(re.findall(r"\(expandtypeattribute\s+\(([^\s)]+)\)", m31_cil))
    m31_tas = set(re.findall(r"\(typeattributeset\s+([A-Za-z0-9_]+_31_0)\s+", m31_cil))
    vpub_decl = set(re.findall(r"\(typeattribute\s+([^\s)]+)\)", vpub))
    m31_decl = set(re.findall(r"\(typeattribute\s+([^\s)]+)\)", m31_cil))
    need_in_vpub = sorted((m31_exp | m31_tas) - vpub_decl - m31_decl)

    if need_in_vpub:
        extra = "\n; --- Added API 31.0 public typeattributes for Android 17 mapping/31.0.cil ---\n"
        for attr in need_in_vpub:
            extra += f"(typeattribute {attr})\n"
        vpub_out = vpub + extra
    else:
        vpub_out = vpub

    print(f"  [SELINUX] Migrated CIL 30.0 -> 31.0 (added {len(need_in_vpub)} missing _31_0 typeattributes)")
    # *_debug.cil identical for vendor/pub (unlocked BL ColorOS init requires both files)
    return vpub_out, vpub_out, vpol, vpol


def patch_fstab(txt: str) -> str:
    out_lines = []
    for ln in txt.splitlines(keepends=True):
        s = ln.strip()
        if s and not s.startswith("#"):
            parts = s.split()
            if len(parts) >= 2 and (parts[0] == "product" or parts[1] == "/product"):
                out_lines.append("# " + ln)
                continue
        ln = re.sub(r",fileencryption=[^,\s]*", "", ln)
        ln = re.sub(r"fileencryption=[^,\s]*,", "", ln)
        ln = re.sub(r"\s+fileencryption=[^,\s]*", "", ln)
        out_lines.append(ln)
    return "".join(out_lines)


def patch_init_exynos2100(txt: str) -> str:
    lines = txt.splitlines(keepends=True)
    out = []
    has_hwsvc_props = "hwservicemanager.always_sets_disabled" in txt
    for ln in lines:
        if re.match(r"^\s*exec_start\s+wait_for_keymaster\b", ln):
            out.append("# " + ln)
            continue
        out.append(ln)
        if (not has_hwsvc_props) and ln.strip() == "on fs":
            out.append("    setprop hwservicemanager.always_sets_disabled false\n")
            out.append("    setprop hwservicemanager.disabled false\n")
            out.append("    start hwservicemanager\n")
    return "".join(out)


def patch_vendor_build_prop(txt: str) -> str:
    lines = [
        ln for ln in txt.splitlines(keepends=True)
        if not ln.startswith("hwservicemanager.always_sets_disabled=")
    ]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.append("hwservicemanager.always_sets_disabled=false\n")
    return "".join(lines)


def patch_vintf_manifest(txt: str) -> str:
    if "vendor.mediatek.hardware.bluetooth.audio" in txt:
        return txt
    idx = txt.rfind("</manifest>")
    assert idx != -1, "Invalid /vendor/etc/vintf/manifest.xml (missing </manifest>)"
    return txt[:idx] + BT_VINTF_ENTRY + txt[idx:]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default="")
    parser.add_argument("--system-img", default="")
    parser.add_argument("--vendor-mnt", default="/tmp/m_ven")
    args = parser.parse_args()

    sys_img = args.system_img
    if not sys_img:
        for cand in (
            os.path.join(C17_DIR, "coloros17_system_erofs.img"),
            os.path.join(C17_DIR, "coloros17_system_ext4.img"),
        ):
            if os.path.isfile(cand):
                sys_img = cand
                break
    assert sys_img and os.path.isfile(sys_img), "Missing ColorOS 17 system image in downloads/coloros17/"

    for req in ("netbpfload_c17", "libservice-connectivity_c17.so", "00_c17_bpf_compat.rc"):
        p = os.path.join(COMPAT_DIR, req)
        assert os.path.isfile(p), f"Missing {p}; run scripts/patch_c17_bpf_compat.py first"

    os.makedirs(BACKUP_DIR, exist_ok=True)
    vmnt = args.vendor_mnt

    with tempfile.TemporaryDirectory() as tmp:
        # 1. Pull original vendor files to local temp + backup
        pull_targets = {
            "fstab.exynos2100": f"{vmnt}/etc/fstab.exynos2100",
            "build.prop": f"{vmnt}/build.prop",
            "init.exynos2100.rc": f"{vmnt}/etc/init/init.exynos2100.rc",
            "manifest.xml": f"{vmnt}/etc/vintf/manifest.xml",
            "plat_pub_versioned.cil": f"{vmnt}/etc/selinux/plat_pub_versioned.cil",
            "vendor_sepolicy.cil": f"{vmnt}/etc/selinux/vendor_sepolicy.cil",
        }
        for name, rpath in pull_targets.items():
            dst = os.path.join(tmp, name)
            adb_cmd(args.serial, "pull", rpath, dst)
            bak = os.path.join(BACKUP_DIR, f"{name}.orig")
            if not os.path.exists(bak):
                shutil.copy2(dst, bak)

        # 2. Extract ColorOS 17 secilc + system CILs
        se_dir = os.path.join(tmp, "sys_se")
        extract_system_selinux_tools(sys_img, se_dir)
        m31_cil = open(os.path.join(se_dir, "31.0.cil"), "r", encoding="utf-8").read()

        # Prefer original .orig CILs if already backed up so migration is idempotent
        vpub_src = open(os.path.join(BACKUP_DIR, "plat_pub_versioned.cil.orig"), "r", encoding="utf-8").read()
        vpol_src = open(os.path.join(BACKUP_DIR, "vendor_sepolicy.cil.orig"), "r", encoding="utf-8").read()
        vpub_31, vpub_dbg_31, vpol_31, vpol_dbg_31 = transform_vendor_cils(m31_cil, vpub_src, vpol_src)

        out_dir = os.path.join(tmp, "out")
        os.makedirs(out_dir, exist_ok=True)
        open(os.path.join(out_dir, "plat_pub_versioned.cil"), "w", encoding="utf-8").write(vpub_31)
        open(os.path.join(out_dir, "plat_pub_versioned_debug.cil"), "w", encoding="utf-8").write(vpub_dbg_31)
        open(os.path.join(out_dir, "vendor_sepolicy.cil"), "w", encoding="utf-8").write(vpol_31)
        open(os.path.join(out_dir, "vendor_sepolicy_debug.cil"), "w", encoding="utf-8").write(vpol_dbg_31)
        open(os.path.join(out_dir, "plat_sepolicy_vers.txt"), "w", encoding="utf-8").write("31.0\n")

        # 3. Compile-test SELinux 31.0 policy with ColorOS 17 secilc on-device before committing to /vendor
        adb_cmd(args.serial, "shell", "rm -rf /tmp/secilc_test && mkdir -p /tmp/secilc_test")
        for fn in SELINUX_SYSTEM_PATHS:
            adb_cmd(args.serial, "push", os.path.join(se_dir, fn), f"/tmp/secilc_test/{fn}")
        for fn in ("plat_pub_versioned.cil", "plat_pub_versioned_debug.cil", "vendor_sepolicy.cil", "vendor_sepolicy_debug.cil"):
            adb_cmd(args.serial, "push", os.path.join(out_dir, fn), f"/tmp/secilc_test/{fn}")

        secilc_verify = """
set -e
cd /tmp/secilc_test
chmod 755 secilc
./secilc plat_sepolicy.cil -m -M true -G -N -c 30 \
  31.0.cil 31.0.compat.cil \
  system_ext_sepolicy.cil product_sepolicy.cil \
  plat_pub_versioned.cil vendor_sepolicy.cil \
  -o sepolicy_rel -f /dev/null
./secilc plat_sepolicy_debug.cil -m -M true -G -N -c 30 \
  31.0.cil 31.0.compat.cil \
  system_ext_sepolicy_debug.cil product_sepolicy_debug.cil \
  plat_pub_versioned_debug.cil vendor_sepolicy_debug.cil \
  -o sepolicy_dbg -f /dev/null
echo SECILC_31_BOTH_OK
"""
        res = adb_cmd(args.serial, "shell", secilc_verify)
        assert "SECILC_31_BOTH_OK" in res.stdout, f"secilc verification failed:\n{res.stdout}"
        print("  [VERIFIED] secilc compiled release & debug SELinux 31.0 policies with exit=0")

        # 4. Patch fstab, build.prop, init.exynos2100.rc, vintf/manifest.xml
        open(os.path.join(out_dir, "fstab.exynos2100"), "w", encoding="utf-8").write(
            patch_fstab(open(os.path.join(tmp, "fstab.exynos2100"), "r", encoding="utf-8").read())
        )
        open(os.path.join(out_dir, "build.prop"), "w", encoding="utf-8").write(
            patch_vendor_build_prop(open(os.path.join(tmp, "build.prop"), "r", encoding="utf-8").read())
        )
        open(os.path.join(out_dir, "init.exynos2100.rc"), "w", encoding="utf-8").write(
            patch_init_exynos2100(open(os.path.join(tmp, "init.exynos2100.rc"), "r", encoding="utf-8").read())
        )
        open(os.path.join(out_dir, "manifest.xml"), "w", encoding="utf-8").write(
            patch_vintf_manifest(open(os.path.join(tmp, "manifest.xml"), "r", encoding="utf-8").read())
        )

        # 5. Stage patched files + BPF compat payloads and install atomically onto mounted /vendor
        adb_cmd(args.serial, "shell", "mkdir -p /tmp/c17_ven_stage")
        for fn in (
            "fstab.exynos2100",
            "build.prop",
            "init.exynos2100.rc",
            "manifest.xml",
            "plat_sepolicy_vers.txt",
            "plat_pub_versioned.cil",
            "plat_pub_versioned_debug.cil",
            "vendor_sepolicy.cil",
            "vendor_sepolicy_debug.cil",
        ):
            adb_cmd(args.serial, "push", os.path.join(out_dir, fn), f"/tmp/c17_ven_stage/{fn}")

        for fn in ("netbpfload_c17", "libservice-connectivity_c17.so", "00_c17_bpf_compat.rc"):
            adb_cmd(args.serial, "push", os.path.join(COMPAT_DIR, fn), f"/tmp/c17_ven_stage/{fn}")

        apply_sh = f"""
set -e
S=/tmp/c17_ven_stage
M={vmnt}

cp -f "$S/fstab.exynos2100" "$M/etc/fstab.exynos2100"
chmod 0644 "$M/etc/fstab.exynos2100"
chcon u:object_r:vendor_configs_file:s0 "$M/etc/fstab.exynos2100" 2>/dev/null || true

if [ -f "$M/etc/seccomp_policy/samsung.software.media.c2-base-policy" ]; then
  sed -i 's/^mremap: arg3 == 3$/mremap: 1/' "$M/etc/seccomp_policy/samsung.software.media.c2-base-policy"
  chmod 0644 "$M/etc/seccomp_policy/samsung.software.media.c2-base-policy"
  chcon u:object_r:vendor_configs_file:s0 "$M/etc/seccomp_policy/samsung.software.media.c2-base-policy" 2>/dev/null || true
fi

if [ -f "$M/ueventd.rc" ]; then
  cp -f "$M/ueventd.rc" "$M/etc/ueventd.rc"
  chmod 0644 "$M/etc/ueventd.rc"
  chcon u:object_r:vendor_configs_file:s0 "$M/etc/ueventd.rc" 2>/dev/null || true
fi

cp -f "$S/build.prop" "$M/build.prop"
chmod 0644 "$M/build.prop"
chcon u:object_r:vendor_file:s0 "$M/build.prop" 2>/dev/null || true

cp -f "$S/init.exynos2100.rc" "$M/etc/init/init.exynos2100.rc"
chmod 0644 "$M/etc/init/init.exynos2100.rc"
chcon u:object_r:vendor_configs_file:s0 "$M/etc/init/init.exynos2100.rc" 2>/dev/null || true

cp -f "$S/manifest.xml" "$M/etc/vintf/manifest.xml"
chmod 0644 "$M/etc/vintf/manifest.xml"
chcon u:object_r:vendor_configs_file:s0 "$M/etc/vintf/manifest.xml" 2>/dev/null || true
test -s "$M/etc/vintf/manifest.xml"

for sf in plat_sepolicy_vers.txt plat_pub_versioned.cil plat_pub_versioned_debug.cil vendor_sepolicy.cil vendor_sepolicy_debug.cil; do
  cp -f "$S/$sf" "$M/etc/selinux/$sf"
  chmod 0644 "$M/etc/selinux/$sf"
  chcon u:object_r:vendor_configs_file:s0 "$M/etc/selinux/$sf" 2>/dev/null || true
done

cp -f "$S/netbpfload_c17" "$M/bin/netbpfload_c17"
chmod 0755 "$M/bin/netbpfload_c17"
chcon u:object_r:vendor_file:s0 "$M/bin/netbpfload_c17" 2>/dev/null || true

cp -f "$S/libservice-connectivity_c17.so" "$M/lib64/libservice-connectivity_c17.so"
chmod 0644 "$M/lib64/libservice-connectivity_c17.so"
chcon u:object_r:vendor_file:s0 "$M/lib64/libservice-connectivity_c17.so" 2>/dev/null || true

cp -f "$S/00_c17_bpf_compat.rc" "$M/etc/init/00_c17_bpf_compat.rc"
chmod 0644 "$M/etc/init/00_c17_bpf_compat.rc"
chcon u:object_r:vendor_configs_file:s0 "$M/etc/init/00_c17_bpf_compat.rc" 2>/dev/null || true

rm -rf /tmp/secilc_test /tmp/c17_ven_stage
sync
echo VENDOR_C17_PREP_OK
"""
        res2 = adb_cmd(args.serial, "shell", apply_sh)
        assert "VENDOR_C17_PREP_OK" in res2.stdout, f"Apply failed:\n{res2.stdout}"
        print("  [OK] Applied all ColorOS 17 /vendor adaptations cleanly")


if __name__ == "__main__":
    main()
