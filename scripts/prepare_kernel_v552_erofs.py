#!/usr/bin/env python3
"""
Build verified ChicletKernel v5.5.2 (5.4.302) EROFS-enabled boot, vendor_boot, and dtbo
for ColorOS 17 on Galaxy S21+ (SM-G996N / t2s) from the proven-booting c15_rollback backups.
"""

import gzip
import io
import lzma
import os
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAK_DIR = os.path.join(ROOT, "backups", "c15_rollback")
OUT_DIR = os.path.join(ROOT, "downloads", "chiclet_v552_erofs")
MAX_PART_BYTES = 64 * 1024 * 1024


def align_up(n: int, a: int) -> int:
    return (n + a - 1) & ~(a - 1)


def parse_cpio_newc(raw: bytes):
    entries = []
    pos = 0
    while pos < len(raw):
        if raw[pos:pos + 6] != b"070701":
            raise ValueError(f"Bad cpio magic at 0x{pos:x}: {raw[pos:pos+6]!r}")
        hdr = raw[pos:pos + 110]
        f = [int(hdr[6 + i * 8:14 + i * 8], 16) for i in range(13)]
        name_b = raw[pos + 110:pos + 110 + f[11]]
        ds = align_up(pos + 110 + f[11], 4)
        data_b = raw[ds:ds + f[6]]
        pos = align_up(ds + f[6], 4)
        if name_b.rstrip(b"\x00") == b"TRAILER!!!":
            break
        entries.append(({
            "ino": f[0], "mode": f[1], "uid": f[2], "gid": f[3],
            "nlink": f[4], "mtime": f[5],
            "devmajor": f[7], "devminor": f[8],
            "rdevmajor": f[9], "rdevminor": f[10], "check": f[12],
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
    tn = b"TRAILER!!!\x00"
    hdr = (
        f"070701{0:08x}{0:08x}{0:08x}{0:08x}{1:08x}{0:08x}{0:08x}"
        f"{0:08x}{0:08x}{0:08x}{0:08x}{len(tn):08x}{0:08x}"
    ).encode("ascii")
    out.extend(hdr)
    out.extend(tn)
    while len(out) % 512 != 0:
        out.append(0)
    return bytes(out)


def enable_erofs_in_fstab(text: str, label: str) -> str:
    lines = text.splitlines(keepends=True)
    out = []
    uncommented = 0
    active_erofs = 0
    active_product = 0
    for ln in lines:
        s = ln.strip()
        if s.startswith("#"):
            body = s.lstrip("#").strip()
            parts = body.split()
            if len(parts) >= 3 and parts[0] == "system" and parts[1] == "/system" and parts[2] == "erofs":
                out.append("system                                             /system             erofs      ro                                        wait,logical,first_stage_mount\n")
                uncommented += 1
                active_erofs += 1
                continue
        elif s:
            parts = s.split()
            if len(parts) >= 3 and parts[0] == "system" and parts[1] == "/system" and parts[2] == "erofs":
                active_erofs += 1
            if len(parts) >= 2 and (parts[0] == "product" or parts[1] == "/product"):
                active_product += 1
        out.append(ln)
    assert uncommented == 1 or active_erofs >= 1, f"{label}: failed to enable system erofs line"
    assert active_product == 0, f"{label}: found {active_product} active product lines"
    return "".join(out)


def verify_fstab(text: str, label: str):
    active_erofs = 0
    active_product = 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) >= 3 and parts[0] == "system" and parts[1] == "/system" and parts[2] == "erofs":
            active_erofs += 1
        if len(parts) >= 2 and (parts[0] == "product" or parts[1] == "/product"):
            active_product += 1
    assert active_erofs >= 1, f"{label}: missing active system erofs line"
    assert active_product == 0, f"{label}: unexpected active product line"


def gzip_bytes(raw: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(raw)
    return buf.getvalue()


def merge_cmdline(existing: str, required: tuple[str, ...]) -> str:
    tokens = existing.split()
    for tok in required:
        if tok not in tokens:
            tokens.append(tok)
    return " ".join(tokens)


def build_dtbo():
    src = os.path.join(BAK_DIR, "c15_dtbo.img")
    dst = os.path.join(OUT_DIR, "dtbo.img")
    raw = open(src, "rb").read()
    magic, total_sz, hdr_sz, ent_sz, cnt, ent_off, page_sz, ver = struct.unpack_from(">8I", raw, 0)
    assert magic == 0xD7B7AB1E, f"Bad DTBO magic: 0x{magic:x}"
    assert 0 < total_sz <= len(raw), f"Bad DTBO total_sz={total_sz}"
    trimmed = raw[:total_sz]
    open(dst, "wb").write(trimmed)
    print(f"[dtbo.img] wrote {dst} ({len(trimmed):,} B, cnt={cnt}, magic=0x{magic:x})")


def build_vendor_boot():
    src = os.path.join(BAK_DIR, "c15_vendor_boot.img")
    dst = os.path.join(OUT_DIR, "vendor_boot_v552_erofs_perm.img")
    raw = open(src, "rb").read()
    assert raw[:8] == b"VNDRBOOT", "Bad vendor_boot magic"
    hv, ps, ka, ra, rsz = struct.unpack_from("<5I", raw, 8)
    assert hv == 3, f"Expected vendor_boot v3, got v{hv}"
    cmdline = raw[28:28 + 2048].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    ta, nm, hsz, dsz, da = struct.unpack_from("<I16s2IQ", raw, 28 + 2048)

    hp = align_up(hsz, ps)
    rp = align_up(rsz, ps)
    rd_gz = raw[hp:hp + rsz]
    dtb_bytes = raw[hp + rp:hp + rp + dsz]

    entries = parse_cpio_newc(gzip.decompress(rd_gz))
    new_entries = []
    fstab_hits = 0
    for meta, name_b, data_b in entries:
        fn = name_b.rstrip(b"\x00").decode("utf-8", "replace")
        if fn in ("first_stage_ramdisk/fstab.exynos2100", "fstab.exynos2100"):
            txt = enable_erofs_in_fstab(data_b.decode("utf-8", "replace"), f"vendor_boot:{fn}")
            data_b = txt.encode("utf-8")
            fstab_hits += 1
        new_entries.append((meta, name_b, data_b))
    assert fstab_hits == 2, f"Expected 2 fstabs in vendor_boot, got {fstab_hits}"

    new_rd_gz = gzip_bytes(build_cpio_newc(new_entries))
    new_cmd = merge_cmdline(cmdline, (
        "androidboot.enforcing=0",
        "androidboot.selinux=permissive",
        "loop.max_part=7",
        "androidboot.init_fatal_reboot_target=recovery",
    )).encode("ascii")
    assert len(new_cmd) < 2048

    new_hdr = bytearray(raw[:hp])
    struct.pack_into("<I", new_hdr, 24, len(new_rd_gz))
    new_hdr[28:28 + 2048] = new_cmd.ljust(2048, b"\x00")

    out = bytearray()
    out.extend(new_hdr)
    out.extend(new_rd_gz)
    while len(out) % ps != 0:
        out.append(0)
    out.extend(dtb_bytes)
    while len(out) % ps != 0:
        out.append(0)
    assert len(out) <= MAX_PART_BYTES
    open(dst, "wb").write(out)

    # Round-trip verify
    v = open(dst, "rb").read()
    assert v[:8] == b"VNDRBOOT"
    vrsz = struct.unpack_from("<I", v, 24)[0]
    ventries = parse_cpio_newc(gzip.decompress(v[hp:hp + vrsz]))
    assert len(ventries) == len(entries)
    for _, nb, db in ventries:
        fn = nb.rstrip(b"\x00").decode("utf-8", "replace")
        if fn in ("first_stage_ramdisk/fstab.exynos2100", "fstab.exynos2100"):
            verify_fstab(db.decode("utf-8"), f"verify vendor_boot:{fn}")
    print(f"[vendor_boot] wrote {dst} ({len(out):,} B, rsz={vrsz:,} B, entries={len(ventries)}, cmd={new_cmd.decode()!r})")


def build_boot():
    src = os.path.join(BAK_DIR, "c15_boot.img")
    dst = os.path.join(OUT_DIR, "boot_v552_erofs_perm_magisk.img")
    raw = open(src, "rb").read()
    assert raw[:8] == b"ANDROID!", "Bad boot magic"
    k_sz, r_sz, os_ver, hdr_sz = struct.unpack_from("<4I", raw, 8)
    hv = struct.unpack_from("<I", raw, 40)[0]
    assert hv == 3, f"Expected boot v3, got v{hv}"
    cmdline = raw[44:44 + 1536].split(b"\x00", 1)[0].decode("ascii", "replace")

    rd_off = 4096 + align_up(k_sz, 4096)
    entries = parse_cpio_newc(gzip.decompress(raw[rd_off:rd_off + r_sz]))
    new_entries = []
    saw_fstab = False
    saw_bak = False
    for meta, name_b, data_b in entries:
        fn = name_b.rstrip(b"\x00").decode("utf-8", "replace")
        if fn == "fstab.exynos2100":
            data_b = enable_erofs_in_fstab(data_b.decode("utf-8", "replace"), "boot:fstab.exynos2100").encode("utf-8")
            saw_fstab = True
        elif fn == ".backup/fstab.exynos2100.xz":
            dec = lzma.decompress(data_b).decode("utf-8", "replace")
            patched = enable_erofs_in_fstab(dec, "boot:.backup/fstab.exynos2100.xz")
            data_b = lzma.compress(patched.encode("utf-8"), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32)
            saw_bak = True
        new_entries.append((meta, name_b, data_b))
    assert saw_fstab and saw_bak, f"Missing fstab ({saw_fstab}) or .backup fstab ({saw_bak})"

    new_rd_gz = gzip_bytes(build_cpio_newc(new_entries))
    new_cmd = merge_cmdline(cmdline, (
        "androidboot.selinux=permissive",
        "androidboot.enforcing=0",
        "loop.max_part=7",
        "androidboot.init_fatal_reboot_target=recovery",
    )).encode("ascii")
    assert len(new_cmd) < 1536

    out = bytearray(raw[:rd_off])
    struct.pack_into("<I", out, 12, len(new_rd_gz))
    out[44:44 + 1536] = new_cmd.ljust(1536, b"\x00")
    out.extend(new_rd_gz)
    while len(out) % 4096 != 0:
        out.append(0)
    assert len(out) <= MAX_PART_BYTES
    open(dst, "wb").write(out)

    # Round-trip verify
    v = open(dst, "rb").read()
    assert v[:8] == b"ANDROID!"
    vk, vr = struct.unpack_from("<2I", v, 8)
    assert vk == k_sz and vr > 0
    ventries = parse_cpio_newc(gzip.decompress(v[rd_off:rd_off + vr]))
    assert len(ventries) == len(entries)
    for _, nb, db in ventries:
        fn = nb.rstrip(b"\x00").decode("utf-8", "replace")
        if fn == "fstab.exynos2100":
            verify_fstab(db.decode("utf-8"), "verify boot:fstab.exynos2100")
        elif fn == ".backup/fstab.exynos2100.xz":
            verify_fstab(lzma.decompress(db).decode("utf-8"), "verify boot:.backup/fstab.exynos2100.xz")
    print(f"[boot] wrote {dst} ({len(out):,} B, rsz={vr:,} B, entries={len(ventries)}, cmd={new_cmd.decode()!r})")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    build_dtbo()
    build_vendor_boot()
    build_boot()
    print("\nCHICLETKERNEL V5.5.2 EROFS IMAGES PREPARED & VERIFIED.")


if __name__ == "__main__":
    main()
