#!/usr/bin/env python3
"""
Extract and patch ColorOS 17 (Android 17) Tethering APEX BPF binaries for Exynos 2100 Linux 5.4:
  1. netbpfload: bypass Android 25Q4 (5.10+) hard exit at 0xb050 (b.hi -> unconditional b)
  2. libservice-connectivity.so: stub LoopbackEventHandler::Start/Stop to return 0
     (avoids BPF_MAP_TYPE_RINGBUF abort() on kernel < 5.8)
  3. Copy 00_c17_bpf_compat.rc into downloads/coloros17/vendor_compat/
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C17_DIR = os.path.join(REPO_ROOT, "downloads", "coloros17")
DEFAULT_OUT_DIR = os.path.join(C17_DIR, "vendor_compat")
DEFAULT_RC = os.path.join(
    REPO_ROOT, "magisk-module-coloros17-s21plus-t2s", "vendor-compat", "00_c17_bpf_compat.rc"
)

NETBPFLOAD_PATCH_OFF = 0xB050
NETBPFLOAD_STOCK_INSN = 0x54000128   # b.hi +0x24 (0xb074)
NETBPFLOAD_PATCH_INSN = 0x14000016   # b    +0x58 (0xb0a8)

SYM_START = "_ZN7android3net12eventpolling20LoopbackEventHandler5StartEv"
SYM_STOP = "_ZN7android3net12eventpolling20LoopbackEventHandler4StopEv"
INSN_MOV_W0_0_RET = struct.pack("<II", 0x52800000, 0xD65F03C0)


def rx_vaddr_to_offset(data: bytes, vaddr: int) -> int:
    assert data[:4] == b"\x7fELF" and data[4] == 2, "Expected ELF64 binary"
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    for i in range(e_phnum):
        p_type, p_flags, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from(
            "<IIQQQQQQ", data, e_phoff + i * e_phentsize
        )
        if p_type == 1 and (p_flags & 1) and p_vaddr <= vaddr < p_vaddr + p_filesz:
            return p_offset + (vaddr - p_vaddr)
    raise ValueError(f"vaddr {vaddr:#x} not inside any RX PT_LOAD segment")


def parse_dynsym(data: bytes) -> dict[str, tuple[int, int]]:
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    secs = [struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr = secs[e_shstrndx]

    def sname(tbl: tuple, off: int) -> str:
        end = data.find(b"\x00", tbl[4] + off)
        return data[tbl[4] + off : end].decode("utf-8", "replace")

    dynsym = dynstr = None
    for s in secs:
        n = sname(shstr, s[0])
        if n == ".dynsym":
            dynsym = s
        elif n == ".dynstr":
            dynstr = s
    assert dynsym and dynstr, "Missing .dynsym/.dynstr"
    res: dict[str, tuple[int, int]] = {}
    for pos in range(dynsym[4], dynsym[4] + dynsym[5], dynsym[9]):
        st_name, st_info, _, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", data, pos)
        if st_shndx != 0 and st_size > 0 and (st_info & 0xF) == 2:
            res[sname(dynstr, st_name)] = (st_value, st_size)
    return res


def extract_tethering_binaries(system_img: str, tmp_dir: str) -> tuple[str, str]:
    apex_path = os.path.join(tmp_dir, "com.android.tethering.apex")
    with open(system_img, "rb") as f:
        hdr = f.read(2048)
    if len(hdr) >= 1028 and struct.unpack_from("<I", hdr, 1024)[0] == 0xE0F5E1E2:
        # EROFS system image
        assert shutil.which("dump.erofs"), "erofs-utils (dump.erofs) is required"
        for apex_cand in ("/system/apex/com.android.tethering.apex", "/apex/com.android.tethering.apex"):
            res = subprocess.run(
                ["dump.erofs", "--cat", f"--path={apex_cand}", system_img],
                stdout=open(apex_path, "wb"),
                stderr=subprocess.PIPE,
            )
            if res.returncode == 0 and os.path.getsize(apex_path) > 0:
                break
        else:
            raise RuntimeError(f"Failed to extract com.android.tethering.apex from EROFS {system_img}")
    elif len(hdr) >= 1082 and struct.unpack_from("<H", hdr, 1080)[0] == 0xEF53:
        # ext4 system image via 7z
        assert shutil.which("7z"), "7z is required to extract from ext4 image"
        subprocess.run(
            ["7z", "e", "-y", f"-o{tmp_dir}", system_img, "system/apex/com.android.tethering.apex"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    else:
        raise RuntimeError(f"Unrecognized filesystem in {system_img} (expected EROFS or ext4)")

    payload_path = os.path.join(tmp_dir, "apex_payload.img")
    with zipfile.ZipFile(apex_path, "r") as zf:
        with zf.open("apex_payload.img") as src, open(payload_path, "wb") as dst:
            shutil.copyfileobj(src, dst)

    assert shutil.which("dump.erofs"), "erofs-utils (dump.erofs) is required to read apex_payload.img"
    nb_raw = os.path.join(tmp_dir, "netbpfload")
    sc_raw = os.path.join(tmp_dir, "libservice-connectivity.so")
    for inner, out_p in (("/bin/netbpfload", nb_raw), ("/lib64/libservice-connectivity.so", sc_raw)):
        with open(out_p, "wb") as out_f:
            subprocess.run(["dump.erofs", "--cat", f"--path={inner}", payload_path], check=True, stdout=out_f)
    return nb_raw, sc_raw


def patch_netbpfload(src: str, dst: str) -> str:
    data = bytearray(open(src, "rb").read())
    orig = struct.unpack_from("<I", data, NETBPFLOAD_PATCH_OFF)[0]
    assert orig == NETBPFLOAD_STOCK_INSN, (
        f"Unexpected instruction at 0x{NETBPFLOAD_PATCH_OFF:x}: 0x{orig:08x} "
        f"(expected 0x{NETBPFLOAD_STOCK_INSN:08x})"
    )
    struct.pack_into("<I", data, NETBPFLOAD_PATCH_OFF, NETBPFLOAD_PATCH_INSN)
    open(dst, "wb").write(data)
    os.chmod(dst, 0o755)
    return hashlib.sha256(data).hexdigest()


def patch_libservice_connectivity(src: str, dst: str) -> str:
    data = bytearray(open(src, "rb").read())
    syms = parse_dynsym(data)
    for sym_name in (SYM_START, SYM_STOP):
        assert sym_name in syms, f"Missing symbol {sym_name} in {src}"
        vaddr, sz = syms[sym_name]
        assert sz >= len(INSN_MOV_W0_0_RET), f"{sym_name} too small ({sz}B)"
        off = rx_vaddr_to_offset(data, vaddr)
        data[off : off + len(INSN_MOV_W0_0_RET)] = INSN_MOV_W0_0_RET
        print(f"  [PATCH] {os.path.basename(src)} {sym_name} @ 0x{vaddr:x} (off 0x{off:x}) -> mov w0,#0; ret")
    open(dst, "wb").write(data)
    os.chmod(dst, 0o644)
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--system-img",
        default="",
        help="Path to coloros17_system_erofs.img or coloros17_system_ext4.img",
    )
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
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
    assert sys_img and os.path.isfile(sys_img), (
        "Missing ColorOS 17 system image (pass --system-img or place in downloads/coloros17/)"
    )

    os.makedirs(args.out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        nb_raw, sc_raw = extract_tethering_binaries(sys_img, tmp)
        nb_out = os.path.join(args.out_dir, "netbpfload_c17")
        sc_out = os.path.join(args.out_dir, "libservice-connectivity_c17.so")
        nb_sha = patch_netbpfload(nb_raw, nb_out)
        print(f"  [PATCH] netbpfload @ 0x{NETBPFLOAD_PATCH_OFF:x}: 0x{NETBPFLOAD_STOCK_INSN:08x} -> 0x{NETBPFLOAD_PATCH_INSN:08x}")
        print(f"  [OUT] {nb_out} (sha256={nb_sha})")
        sc_sha = patch_libservice_connectivity(sc_raw, sc_out)
        print(f"  [OUT] {sc_out} (sha256={sc_sha})")

    if os.path.isfile(DEFAULT_RC):
        rc_out = os.path.join(args.out_dir, "00_c17_bpf_compat.rc")
        shutil.copy2(DEFAULT_RC, rc_out)
        os.chmod(rc_out, 0o644)
        print(f"  [COPY] {rc_out}")


if __name__ == "__main__":
    main()
