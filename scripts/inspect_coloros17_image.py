#!/usr/bin/env python3
"""Offline inspector & size-map builder for ColorOS 17 MysticGSI ext4 system.img on macOS."""

from collections import defaultdict
import os
import re
import struct
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C17_DIR = os.path.join(REPO_ROOT, "downloads", "coloros17")
IMG_PATH = os.path.join(C17_DIR, "coloros17_system_ext4.img")
STOCK_DIR = os.path.join(C17_DIR, "extracted_stock")
AUDIT_PATH = os.path.join(C17_DIR, "c17_offline_audit.txt")
SIZE_MAP_PATH = os.path.join(C17_DIR, "c17_size_map.txt")


def parse_7z_listing(img_path: str) -> list[tuple[int, str, str]]:
    """Return list of (size_bytes, attr, path) from 7z l -ba."""
    out = subprocess.check_output(["7z", "l", "-ba", img_path], text=True, errors="replace")
    entries = []
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6:
            attr = parts[2]
            try:
                sz = int(parts[3])
            except ValueError:
                sz = 0
            entries.append((sz, attr, parts[5]))
    return entries


def extract_7z_files(img_path: str, targets: list[str], out_dir: str) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    cmd = ["7z", "x", "-y", f"-o{out_dir}", img_path] + targets
    subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return [t for t in targets if os.path.isfile(os.path.join(out_dir, t))]


def main():
    assert os.path.isfile(IMG_PATH), f"Missing {IMG_PATH}"
    sz = os.path.getsize(IMG_PATH)
    with open(IMG_PATH, "rb") as f:
        f.seek(1080)
        magic = struct.unpack("<H", f.read(2))[0]
    assert magic == 0xEF53, f"Expected ext4, got 0x{magic:04x}"

    report = [f"=== COLOROS 17 OFFLINE AUDIT ===", f"Image: {IMG_PATH} ({sz:,} B = {sz / (1024**3):.2f} GiB, ext4)"]
    entries = parse_7z_listing(IMG_PATH)
    all_paths = {p for _, _, p in entries}
    report.append(f"Total 7z entries: {len(entries):,}")

    candidates = [
        "system/build.prop",
        "system/framework/services.jar",
        "system/framework/oplus-services.jar",
        "system/lib64/libbluetooth_jni.so",
        "system/lib64/oplus_performance_shared.so",
        "system/lib64/liboplusvideoboostservice.so",
        "system/system_ext/lib64/lib_inputflingerEx.so",
        "system/system_ext/lib64/libaudioclientextimpl.so",
        "system/system_ext/lib64/libcsextimpl.so",
        "system/system_ext/lib64/libged_sys.so",
        "system/system_ext/lib64/libcomposer_ext.so",
        "system/system_ext/bin/criticallog",
    ]
    targets = []
    for c in candidates:
        if c in all_paths:
            targets.append(c)
        elif c.startswith("system/") and c[7:] in all_paths:
            targets.append(c[7:])

    report.append(f"Matched {len(targets)}/{len(candidates)} stock targets:")
    for t in targets:
        report.append(f"  + {t}")
    missing = [c for c in candidates if c not in all_paths and c[7:] not in all_paths]
    for m in missing:
        report.append(f"  - [ABSENT] {m}")

    extracted = extract_7z_files(IMG_PATH, targets, STOCK_DIR)
    report.append(f"Extracted {len(extracted)} files to {STOCK_DIR}")

    # Inspect build.prop
    bp = os.path.join(STOCK_DIR, "system", "build.prop")
    if not os.path.isfile(bp):
        bp = os.path.join(STOCK_DIR, "build.prop")
    if os.path.isfile(bp):
        report.append("\n=== build.prop ===")
        keys = ("ro.build.version.sdk", "ro.build.version.codename", "ro.build.display.id", "ro.build.version.ota", "ro.build.fingerprint", "ro.product.system.")
        for ln in open(bp, errors="replace"):
            if ln.startswith(keys):
                report.append("  " + ln.strip())

    # Inspect libbluetooth_jni.so strings
    bt_jni = os.path.join(STOCK_DIR, "system", "lib64", "libbluetooth_jni.so")
    if not os.path.isfile(bt_jni):
        bt_jni = os.path.join(STOCK_DIR, "lib64", "libbluetooth_jni.so")
    if os.path.isfile(bt_jni):
        raw = open(bt_jni, "rb").read()
        bt_hits = sorted({
            m.decode("ascii", "replace")
            for m in re.findall(rb"(?:android\.hardware\.bluetooth\.audio|vendor\.(?:qti|mediatek)\.hardware\.bluetooth[^/\x00\"]*)[@A-Za-z0-9._:-]*", raw)
        })
        report.append("\n=== libbluetooth_jni.so BT Audio HAL refs ===")
        for h in bt_hits[:30]:
            report.append("  " + h)

    # Size breakdown map
    dir_sizes = defaultdict(int)
    big_files = []
    roots_of_interest = ("system/", "my_stock/", "my_heytap/", "my_preload/", "my_bigball/", "my_product/", "product/", "system_ext/")
    for fsz, attr, path in entries:
        if attr.startswith("D") or attr.startswith("l") or fsz == 0:
            continue
        parts = path.split("/")
        for depth in (2, 3, 4):
            if len(parts) > depth:
                prefix = "/".join(parts[:depth]) + "/"
                if prefix.startswith(roots_of_interest) or depth == 2:
                    dir_sizes[prefix] += fsz
        if fsz >= 25 * 1024 * 1024:
            big_files.append((fsz, path))

    size_lines = ["=== TOP 40 DIRECTORIES (depth 2..4) ==="]
    for d, b in sorted(dir_sizes.items(), key=lambda kv: kv[1], reverse=True)[:40]:
        size_lines.append(f"  {b / (1024**2):8.1f} MiB  {d}")
    size_lines.append("\n=== FILES >= 25 MiB ===")
    for b, p in sorted(big_files, reverse=True):
        size_lines.append(f"  {b / (1024**2):8.1f} MiB  {p}")

    open(SIZE_MAP_PATH, "w").write("\n".join(size_lines) + "\n")
    open(AUDIT_PATH, "w").write("\n".join(report) + "\n")
    print("\n".join(report))
    print(f"\nSaved size map -> {SIZE_MAP_PATH}")


if __name__ == "__main__":
    main()
