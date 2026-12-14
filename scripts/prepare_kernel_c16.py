#!/usr/bin/env python3
"""
Patch ChicletKernel v7.1 (t2s) boot.img and vendor_boot.img offline on macOS for ColorOS 16:
1. boot.img (ANDROID! v3):
   - Patch sel_write_enforce cset opcodes (0x5bea6c & 0x5beb3c) to mov w8/w9, wzr (always permissive)
   - Append androidboot.selinux=permissive androidboot.enforcing=0 to cmdline
2. vendor_boot.img (VNDRBOOT v3):
   - Unpack gzip+cpio ramdisk, remove 'product' mount lines from fstab.exynos2100
   - Repack cpio+gzip, update header ramdisk_size, verify round-trip cpio
"""

import gzip
import io
import os
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNPACKED = os.path.join(ROOT, "downloads/chiclet_v71/unpacked")
OUT_DIR = os.path.join(ROOT, "downloads/chiclet_v71")

MAX_PART_BYTES = 64 * 1024 * 1024  # 64 MiB partition safety bound


def align_up(n: int, a: int) -> int:
    return (n + a - 1) & ~(a - 1)


def parse_cpio_newc(raw: bytes):
    """Parse SVR4 newc cpio archive into list of (header_dict, name_bytes, data_bytes)."""
    entries = []
    pos = 0
    while pos < len(raw):
        if raw[pos:pos + 6] != b"070701":
            raise ValueError(f"Bad cpio magic at 0x{pos:x}: {raw[pos:pos+6]!r}")
        hdr = raw[pos:pos + 110]
        fields = [int(hdr[6 + i * 8:14 + i * 8], 16) for i in range(13)]
        (
            ino, mode, uid, gid, nlink, mtime,
            filesize, devmajor, devminor, rdevmajor, rdevminor,
            namesize, check
        ) = fields
        name_start = pos + 110
        name_end = name_start + namesize
        name_b = raw[name_start:name_end]
        data_start = align_up(name_end, 4)
        data_end = data_start + filesize
        data_b = raw[data_start:data_end]
        pos = align_up(data_end, 4)
        if name_b.rstrip(b"\x00") == b"TRAILER!!!":
            break
        entries.append(({
            "ino": ino, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "mtime": mtime,
            "devmajor": devmajor, "devminor": devminor,
            "rdevmajor": rdevmajor, "rdevminor": rdevminor,
            "check": check,
        }, name_b, data_b))
    return entries


def build_cpio_newc(entries) -> bytes:
    out = bytearray()
    for meta, name_b, data_b in entries:
        hdr = (
            f"070701"
            f"{meta['ino']:08x}{meta['mode']:08x}{meta['uid']:08x}{meta['gid']:08x}"
            f"{meta['nlink']:08x}{meta['mtime']:08x}{len(data_b):08x}"
            f"{meta['devmajor']:08x}{meta['devminor']:08x}"
            f"{meta['rdevmajor']:08x}{meta['rdevminor']:08x}"
            f"{len(name_b):08x}{meta['check']:08x}"
        ).encode("ascii")
        out.extend(hdr)
        out.extend(name_b)
        while len(out) % 4 != 0:
            out.append(0)
        out.extend(data_b)
        while len(out) % 4 != 0:
            out.append(0)
    # TRAILER!!!
    trailer_name = b"TRAILER!!!\x00"
    hdr = (
        f"070701"
        f"{0:08x}{0:08x}{0:08x}{0:08x}"
        f"{1:08x}{0:08x}{0:08x}"
        f"{0:08x}{0:08x}{0:08x}{0:08x}"
        f"{len(trailer_name):08x}{0:08x}"
    ).encode("ascii")
    out.extend(hdr)
    out.extend(trailer_name)
    while len(out) % 512 != 0:
        out.append(0)
    return bytes(out)


def patch_boot_img():
    src = os.path.join(UNPACKED, "boot.img")
    dst = os.path.join(OUT_DIR, "boot_v71_perm.img")
    data = bytearray(open(src, "rb").read())

    magic = data[:8]
    if magic != b"ANDROID!":
        raise RuntimeError(f"Unexpected boot.img magic: {magic!r}")
    kernel_size, ramdisk_size, os_version, header_size = struct.unpack_from("<4I", data, 8)
    header_version = struct.unpack_from("<I", data, 40)[0]
    if header_version != 3:
        raise RuntimeError(f"Expected boot header v3, got v{header_version}")
    cmdline_raw = data[44:44 + 1536]
    cmdline = cmdline_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    print(f"[boot.img] v{header_version} k_sz={kernel_size} r_sz={ramdisk_size} hdr_sz={header_size}")
    print(f"[boot.img] old cmdline: {cmdline!r}")

    # Patch sel_write_enforce in uncompressed kernel (starts at offset 4096)
    k_off = 4096
    patches = [
        (
            0x5bea6c,
            bytes.fromhex("8103005497bf00d0e80340b91f010071e8079f1ae95242b93f010071f4079f1a"),
            0x10,
            bytes.fromhex("e8079f1a"),  # cset w8, ne
            bytes.fromhex("e8031f2a"),  # mov w8, wzr
            "sel_write_enforce #1 (cset w8, ne -> mov w8, wzr)",
        ),
        (
            0x5beb3c,
            bytes.fromhex("072f47b92cc6ee97e80340b91f010071e9079f1ae95202b9a8000034600a40f9"),
            0x10,
            bytes.fromhex("e9079f1a"),  # cset w9, ne
            bytes.fromhex("e9031f2a"),  # mov w9, wzr
            "sel_write_enforce #2 (cset w9, ne -> mov w9, wzr)",
        ),
    ]
    for instr_off, ctx, ctx_rel, old_op, new_op, desc in patches:
        abs_ctx = k_off + instr_off - ctx_rel
        actual_ctx = bytes(data[abs_ctx:abs_ctx + len(ctx)])
        if actual_ctx != ctx:
            raise RuntimeError(f"{desc}: context mismatch at 0x{instr_off:x}: {actual_ctx.hex()}")
        abs_op = k_off + instr_off
        if bytes(data[abs_op:abs_op + 4]) != old_op:
            raise RuntimeError(f"{desc}: opcode mismatch")
        data[abs_op:abs_op + 4] = new_op
        print(f"  [PATCHED] {desc} @ kernel+0x{instr_off:x}")

    # Update cmdline
    tokens = cmdline.split()
    for tok in ("androidboot.selinux=permissive", "androidboot.enforcing=0"):
        if tok not in tokens:
            tokens.append(tok)
    new_cmdline = " ".join(tokens).encode("ascii")
    if len(new_cmdline) >= 1536:
        raise RuntimeError("boot cmdline too long")
    data[44:44 + 1536] = new_cmdline.ljust(1536, b"\x00")
    print(f"[boot.img] new cmdline: {new_cmdline.decode()!r}")

    if len(data) > MAX_PART_BYTES:
        raise RuntimeError(f"boot_v71_perm.img exceeds 64 MiB: {len(data)}")
    open(dst, "wb").write(data)
    print(f"[boot.img] wrote {dst} ({len(data):,} bytes)")


def patch_vendor_boot_img():
    src = os.path.join(UNPACKED, "vendor_boot.img")
    dst = os.path.join(OUT_DIR, "vendor_boot_v71_noproduct_perm.img")
    raw = open(src, "rb").read()

    if raw[:8] != b"VNDRBOOT":
        raise RuntimeError(f"Unexpected vendor_boot magic: {raw[:8]!r}")
    header_version, page_size, kernel_addr, ramdisk_addr, ramdisk_size = struct.unpack_from("<5I", raw, 8)
    if header_version != 3:
        raise RuntimeError(f"Expected vendor_boot v3, got v{header_version}")
    cmdline = raw[28:28 + 2048].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    tags_addr, name_raw, header_size, dtb_size, dtb_addr = struct.unpack_from("<I16s2IQ", raw, 28 + 2048)
    print(f"\n[vendor_boot.img] v{header_version} page={page_size} ramdisk_sz={ramdisk_size} hdr_sz={header_size} dtb_sz={dtb_size}")
    print(f"[vendor_boot.img] cmdline: {cmdline!r}")

    hdr_pages = align_up(header_size, page_size)
    ramdisk_pages = align_up(ramdisk_size, page_size)
    ramdisk_gz = raw[hdr_pages:hdr_pages + ramdisk_size]
    dtb_bytes = raw[hdr_pages + ramdisk_pages:hdr_pages + ramdisk_pages + dtb_size]

    ramdisk_cpio = gzip.decompress(ramdisk_gz)
    entries = parse_cpio_newc(ramdisk_cpio)
    print(f"[vendor_boot.img] parsed {len(entries)} cpio entries ({len(ramdisk_cpio):,} bytes)")

    patched_fstab = False
    new_entries = []
    for meta, name_b, data_b in entries:
        fname = name_b.rstrip(b"\x00").decode("utf-8", errors="replace")
        if "fstab.exynos2100" in fname:
            lines = data_b.decode("utf-8", errors="replace").splitlines(keepends=True)
            kept = []
            removed = 0
            for ln in lines:
                stripped = ln.strip()
                if stripped and not stripped.startswith("#"):
                    parts = stripped.split()
                    if len(parts) >= 2 and (parts[0] == "product" or parts[1] == "/product"):
                        removed += 1
                        print(f"  [REMOVED fstab] {stripped}")
                        continue
                kept.append(ln)
            if removed == 0:
                raise RuntimeError("Expected product lines in fstab.exynos2100, found 0")
            data_b = "".join(kept).encode("utf-8")
            patched_fstab = True
        new_entries.append((meta, name_b, data_b))

    if not patched_fstab:
        raise RuntimeError("fstab.exynos2100 not found in vendor_boot ramdisk")

    new_cpio = build_cpio_newc(new_entries)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(new_cpio)
    new_ramdisk_gz = buf.getvalue()

    # Round-trip verification
    rt_entries = parse_cpio_newc(gzip.decompress(new_ramdisk_gz))
    assert len(rt_entries) == len(new_entries), "Round-trip cpio count mismatch"
    print(f"  [VERIFIED] round-trip gzip+cpio OK ({len(rt_entries)} entries, {len(new_ramdisk_gz):,} bytes gz)")

    # Update header cmdline & ramdisk_size
    new_hdr = bytearray(raw[:hdr_pages])
    struct.pack_into("<I", new_hdr, 24, len(new_ramdisk_gz))
    tokens = cmdline.split()
    for tok in ("androidboot.selinux=permissive", "androidboot.enforcing=0"):
        if tok not in tokens:
            tokens.append(tok)
    new_cmd = " ".join(tokens).encode("ascii")
    if len(new_cmd) >= 2048:
        raise RuntimeError("vendor_boot cmdline too long")
    new_hdr[28:28 + 2048] = new_cmd.ljust(2048, b"\x00")
    print(f"[vendor_boot.img] new cmdline: {new_cmd.decode()!r}")

    out = bytearray()
    out.extend(new_hdr)
    out.extend(new_ramdisk_gz)
    while len(out) % page_size != 0:
        out.append(0)
    out.extend(dtb_bytes)
    while len(out) % page_size != 0:
        out.append(0)

    if len(out) > MAX_PART_BYTES:
        raise RuntimeError(f"vendor_boot_v71_noproduct_perm.img exceeds 64 MiB: {len(out)}")
    open(dst, "wb").write(out)
    print(f"[vendor_boot.img] wrote {dst} ({len(out):,} bytes)")


def main():
    patch_boot_img()
    patch_vendor_boot_img()
    print("\nCHICLETKERNEL V7.1 IMAGES PREPARED & VERIFIED.")


if __name__ == "__main__":
    main()
