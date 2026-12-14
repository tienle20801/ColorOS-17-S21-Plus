#!/usr/bin/env python3
"""Offline inspector for ColorOS 16 MysticGSI system.img & ChicletKernel v7.1 on macOS."""

import argparse
import gzip
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C16_DIR = os.path.join(REPO_ROOT, "downloads", "coloros16")
V71_DIR = os.path.join(REPO_ROOT, "downloads", "chiclet_v71", "unpacked")
SUPER_SYSTEM_BUDGET_BYTES = 9_770_000_000  # ~9.1 GiB after expanded vendor + odm


def detect_img_format(path: str) -> tuple[str, int]:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(2048)
    if len(head) >= 28 and struct.unpack_from("<I", head, 0)[0] == 0xED26FF3A:
        _, _, _, _, _, blk_sz, total_blks, _, _ = struct.unpack_from("<IHHHHIIII", head, 0)
        return "sparse_ext4", blk_sz * total_blks
    if len(head) >= 1082 and struct.unpack_from("<H", head, 1080)[0] == 0xEF53:
        return "ext4", size
    if len(head) >= 1028 and struct.unpack_from("<I", head, 1024)[0] == 0xE0F5E1E2:
        return "erofs", size
    return "unknown", size


def run_7z_list(img_path: str) -> list[str]:
    out = subprocess.check_output(["7z", "l", "-ba", img_path], text=True, errors="replace")
    paths = []
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6:
            paths.append(parts[5])
    return paths


def extract_7z_files(img_path: str, targets: list[str], out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    cmd = ["7z", "x", "-y", f"-o{out_dir}", img_path] + targets
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    extracted = []
    for t in targets:
        p = os.path.join(out_dir, t)
        if os.path.isfile(p):
            extracted.append(t)
    if proc.returncode not in (0, 1) and not extracted:
        print(f"7z extract warning ({proc.returncode}): {proc.stdout[-400:]}")
    return extracted


def find_existing_paths(all_paths: set[str], candidates: list[str]) -> list[str]:
    found = []
    for c in candidates:
        if c in all_paths:
            found.append(c)
        elif f"system/{c}" in all_paths:
            found.append(f"system/{c}")
        elif c.startswith("system/") and c[7:] in all_paths:
            found.append(c[7:])
    return found


def inspect_kernel_v71(report: list[str]) -> None:
    report.append("=== CHICLET KERNEL v7.1 INSPECTION ===")
    for name in ["boot.img", "vendor_boot.img", "dtbo.img"]:
        p = os.path.join(V71_DIR, name)
        if not os.path.isfile(p):
            report.append(f"  [MISSING] {p}")
            continue
        sz = os.path.getsize(p)
        data = open(p, "rb").read()
        magic = data[:8]
        report.append(f"  {name}: {sz} B ({sz / 1048576:.2f} MiB), magic={magic!r}")
        if name == "vendor_boot.img" and data.startswith(b"VNDRBOOT"):
            hdr_ver = struct.unpack_from("<I", data, 8)[0]
            page_sz = struct.unpack_from("<I", data, 12)[0]
            cmdline = data[28 : 28 + 2048].split(b"\x00", 1)[0].decode("utf-8", "replace")
            report.append(f"    hdr_ver={hdr_ver}, page_sz={page_sz}, cmdline={cmdline!r}")
            # Find lz4 compressed ramdisk inside vendor_boot
            lz4_off = data.find(b"\x02\x21\x4c\x18")
            if lz4_off != -1:
                report.append(f"    ramdisk lz4 magic at offset {lz4_off:#x}")
                tmp_lz4 = "/tmp/c16_vboot_rd.lz4"
                tmp_cpio = "/tmp/c16_vboot_rd.cpio"
                open(tmp_lz4, "wb").write(data[lz4_off:])
                res = subprocess.run(["lz4", "-d", "-f", tmp_lz4, tmp_cpio], capture_output=True)
                if os.path.isfile(tmp_cpio):
                    cpio_data = open(tmp_cpio, "rb").read()
                    has_product = b"/product" in cpio_data or b"product\t" in cpio_data
                    report.append(f"    ramdisk cpio decompressed ({len(cpio_data)} B), contains 'product' fstab ref={has_product}")
                    os.remove(tmp_cpio)
                if os.path.isfile(tmp_lz4):
                    os.remove(tmp_lz4)
        elif name == "boot.img" and data.startswith(b"ANDROID!"):
            hdr_ver = struct.unpack_from("<I", data, 40)[0]
            k_sz = struct.unpack_from("<I", data, 8)[0]
            r_sz = struct.unpack_from("<I", data, 16)[0]
            report.append(f"    hdr_ver={hdr_ver}, kernel_sz={k_sz}, ramdisk_sz={r_sz}")
            # Kernel starts at page 4096 in v3
            k_blob = data[4096 : 4096 + k_sz]
            if k_blob[:4] == b"\x02\x21\x4c\x18":
                tmp_klz4 = "/tmp/c16_k.lz4"
                tmp_k = "/tmp/c16_k.img"
                open(tmp_klz4, "wb").write(k_blob)
                subprocess.run(["lz4", "-d", "-f", tmp_klz4, tmp_k], capture_output=True)
                if os.path.isfile(tmp_k):
                    k_raw = open(tmp_k, "rb").read()
                    os.remove(tmp_k)
                else:
                    k_raw = b""
                if os.path.isfile(tmp_klz4):
                    os.remove(tmp_klz4)
            elif k_blob[:2] == b"\x1f\x8b":
                k_raw = gzip.decompress(k_blob)
            else:
                k_raw = k_blob
            if k_raw:
                m = re.search(rb"Linux version 5\.4\.[^\x00\n]+", k_raw)
                report.append(f"    kernel raw={len(k_raw)} B, version={m.group(0).decode('ascii', 'replace') if m else 'unknown'}")
                # Check sel_write_enforce pattern
                hits = [m.start() for m in re.finditer(re.escape(bytes.fromhex("e8079f1a")), k_raw)]
                report.append(f"    sel_write_enforce candidate opcode e8079f1a hits={len(hits)}: {[hex(h) for h in hits[:10]]}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--img", default=os.path.join(C16_DIR, "coloros16_system.img"))
    parser.add_argument("--out-dir", default=os.path.join(C16_DIR, "extracted_stock"))
    parser.add_argument("--report", default=os.path.join(C16_DIR, "c16_offline_audit.txt"))
    args = parser.parse_args()

    report: list[str] = []
    inspect_kernel_v71(report)
    report.append("")
    report.append("=== COLOROS 16 SYSTEM IMAGE INSPECTION ===")

    if not os.path.isfile(args.img):
        report.append(f"  [ERROR] Image not found: {args.img}")
        txt = "\n".join(report)
        print(txt)
        open(args.report, "w").write(txt + "\n")
        sys.exit(1)

    fmt, raw_sz = detect_img_format(args.img)
    report.append(f"  Image: {args.img}")
    report.append(f"  Format: {fmt} | Raw size: {raw_sz} B ({raw_sz / (1024**3):.2f} GiB)")
    report.append(f"  Fits super (~9.1 GiB budget): {raw_sz <= SUPER_SYSTEM_BUDGET_BYTES}")

    if fmt == "sparse_ext4":
        raw_img = args.img + ".raw"
        report.append(f"  Converting sparse -> raw ({raw_img})...")
        subprocess.check_call(["simg2img", args.img, raw_img])
        args.img = raw_img
        fmt, raw_sz = detect_img_format(args.img)
        report.append(f"  Converted format: {fmt} ({raw_sz / (1024**3):.2f} GiB)")

    all_paths_list = run_7z_list(args.img)
    all_paths = set(all_paths_list)
    report.append(f"  7z indexed entries: {len(all_paths_list)}")

    top_entries = sorted({p.split("/")[0] for p in all_paths_list if "/" in p or p in all_paths})[:30]
    report.append(f"  Top-level entries: {', '.join(top_entries)}")

    targets = [
        "system/build.prop",
        "system/my_manifest/build.prop",
        "my_manifest/build.prop",
        "system/bin/init",
        "system/framework/services.jar",
        "system/framework/oplus-services.jar",
        "system/lib64/libbluetooth_jni.so",
        "system/system_ext/lib64/lib_inputflingerEx.so",
        "system/system_ext/lib64/libinputflingerextimpl.so",
        "system/system_ext/lib64/libcomposer_ext.so",
        "system/system_ext/lib64/libaudioclientextimpl.so",
        "system/system_ext/lib64/libcsextimpl.so",
        "system/system_ext/lib64/libged_sys.so",
        "system/lib64/oplus_performance_shared.so",
        "system/lib64/liboplusvideoboostservice.so",
        "system/system_ext/bin/criticallog",
        "system/system_ext/app/OTA/OTA.apk",
        "my_product/etc/extension/com.oplus.oplus-feature.xml",
        "my_product/etc/extension/com.oplus.app-features.xml",
        "my_product/vendor/etc/multimedia_display_brightness_config.xml",
        "my_product/etc/permissions/oplus_google_cn_gms_features.xml",
        "my_product/vendor/etc/display_apollo_list.xml",
    ]
    # Also find any Bluetooth APEX / APK / JNI
    bt_paths = [p for p in all_paths_list if re.search(r"(libbluetooth_jni\.so|com\.android\.bt.*\.(apex|capex)|Bluetooth\.apk)", p, re.I)]
    report.append(f"  Bluetooth artifacts in image: {bt_paths[:15]}")

    to_extract = find_existing_paths(all_paths, targets) + [p for p in bt_paths if p not in targets]
    to_extract = sorted(set(to_extract))
    extracted = extract_7z_files(args.img, to_extract, args.out_dir)
    report.append(f"  Extracted {len(extracted)}/{len(to_extract)} target files into {args.out_dir}")

    # Inspect build.prop
    for bp in ["system/build.prop", "system/my_manifest/build.prop", "my_manifest/build.prop"]:
        fp = os.path.join(args.out_dir, bp)
        if os.path.isfile(fp):
            report.append(f"  --- {bp} ---")
            for line in open(fp, errors="replace"):
                if any(k in line for k in ("ro.build.version.", "ro.build.display.id", "ro.build.fingerprint", "ro.vndk.version", "ro.product.model", "ro.oplus.version")):
                    report.append("    " + line.strip())

    # Inspect init
    init_p = os.path.join(args.out_dir, "system/bin/init")
    if not os.path.isfile(init_p):
        init_p = os.path.join(args.out_dir, "bin/init")
    if os.path.isfile(init_p):
        init_data = open(init_p, "rb").read()
        report.append(f"  init size={len(init_data)} B, mentions vendor_sepolicy_debug.cil={b'vendor_sepolicy_debug.cil' in init_data}, plat_pub_versioned_debug.cil={b'plat_pub_versioned_debug.cil' in init_data}")

    # Inspect JAR dex counts
    for jar_rel in ["system/framework/services.jar", "system/framework/oplus-services.jar", "framework/services.jar", "framework/oplus-services.jar"]:
        jp = os.path.join(args.out_dir, jar_rel)
        if os.path.isfile(jp):
            with zipfile.ZipFile(jp) as zf:
                dexes = [n for n in zf.namelist() if n.endswith(".dex")]
            report.append(f"  {jar_rel}: {os.path.getsize(jp)} B, dex_files={dexes}")

    # Unpack Bluetooth APEX if present and inspect libbluetooth_jni.so
    bt_jni = None
    for cand in ["system/lib64/libbluetooth_jni.so", "lib64/libbluetooth_jni.so"]:
        p = os.path.join(args.out_dir, cand)
        if os.path.isfile(p):
            bt_jni = p
            break
    if not bt_jni:
        for bp in bt_paths:
            if bp.endswith((".apex", ".capex")):
                ap = os.path.join(args.out_dir, bp)
                if os.path.isfile(ap):
                    apex_dir = os.path.join(args.out_dir, "_bt_apex")
                    os.makedirs(apex_dir, exist_ok=True)
                    subprocess.run(["7z", "x", "-y", f"-o{apex_dir}", ap], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    payload = os.path.join(apex_dir, "apex_payload.img")
                    if os.path.isfile(payload):
                        payload_dir = os.path.join(apex_dir, "payload")
                        subprocess.run(["7z", "x", "-y", f"-o{payload_dir}", payload, "lib64/libbluetooth_jni.so", "app/Bluetooth/lib/arm64/libbluetooth_jni.so"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        for sub in ["lib64/libbluetooth_jni.so", "app/Bluetooth/lib/arm64/libbluetooth_jni.so"]:
                            sp = os.path.join(payload_dir, sub)
                            if os.path.isfile(sp):
                                bt_jni = sp
                                break
    if bt_jni and os.path.isfile(bt_jni):
        bdata = open(bt_jni, "rb").read()
        hal_strs = sorted(set(m.group(0).decode("ascii", "replace") for m in re.finditer(rb"(?:android|vendor\.[a-z0-9_]+)\.hardware\.bluetooth\.audio[^\x00]{0,60}", bdata)))
        hal_mgr = sorted(set(m.group(0).decode("ascii", "replace") for m in re.finditer(rb"HalVersionManager[^\x00]{0,60}", bdata)))
        report.append(f"  BT JNI ({bt_jni}, {len(bdata)} B):")
        report.append(f"    HalVersionManager strings: {hal_mgr[:15]}")
        report.append(f"    bluetooth.audio strings ({len(hal_strs)}): {hal_strs[:25]}")
    else:
        report.append("  BT JNI: NOT FOUND in extracted paths")

    # Report native libs presence
    report.append("  --- Native Libs Presence ---")
    for rel in [
        "system/system_ext/lib64/lib_inputflingerEx.so",
        "system/system_ext/lib64/libinputflingerextimpl.so",
        "system/system_ext/lib64/libcomposer_ext.so",
        "system/system_ext/lib64/libaudioclientextimpl.so",
        "system/system_ext/lib64/libcsextimpl.so",
        "system/system_ext/lib64/libged_sys.so",
        "system/lib64/oplus_performance_shared.so",
        "system/lib64/liboplusvideoboostservice.so",
        "system/system_ext/bin/criticallog",
    ]:
        p = os.path.join(args.out_dir, rel)
        alt = os.path.join(args.out_dir, rel[7:])
        real = p if os.path.isfile(p) else (alt if os.path.isfile(alt) else None)
        report.append(f"    {rel}: {'OK (' + str(os.path.getsize(real)) + ' B)' if real else 'MISSING'}")

    txt = "\n".join(report)
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.report, "w") as f:
        f.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
