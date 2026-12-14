#!/usr/bin/env python3
"""Dynamic symbol-driven ELF64 AArch64 binary patcher for ColorOS 17 S21+ (t2s)."""

import argparse
import os
import re
import shutil
import struct
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK_DEFAULT = os.path.join(REPO_ROOT, "downloads", "coloros17", "extracted_stock")
MOD_ROOT = os.path.join(REPO_ROOT, "magisk-module-coloros17-s21plus-t2s")

INSN_RET = bytes.fromhex("c0035fd6")
INSN_RET_W0_ZERO = bytes.fromhex("e0031f2ac0035fd6")
INSN_RET_W0_ONE = bytes.fromhex("20008052c0035fd6")
INSN_RET_W0_MINUS1 = bytes.fromhex("00008012c0035fd6")
INSN_RET_W0_MINUS22 = bytes.fromhex("a0028012c0035fd6")
INSN_RET_X0_NULL = bytes.fromhex("e0031faac0035fd6")
INSN_RET_SHARED_X8_NULL = bytes.fromhex("1f7d00a9c0035fd6")
INSN_MOV_X0_XZR = bytes.fromhex("e0031faa")

# (rel_path, [(symbol_substring, replacement_bytes, exact_match), ...])
SYMBOL_PATCHES: list[tuple[str, list[tuple[str, bytes, bool]]]] = [
    (
        "system/system_ext/lib64/lib_inputflingerEx.so",
        [
            ("_ZN7android17get_sau_mode_hidlEv", INSN_RET_W0_ZERO, False),
            ("_ZN7android17get_sau_mode_aidlEv", INSN_RET_W0_ZERO, False),
            ("_ZN7android12get_sau_modeEv", INSN_RET_W0_ZERO, False),
            ("_ZN7android23getStatbilityHalServiceEv", INSN_RET_SHARED_X8_NULL, False),
            ("_ZN7android12saupwkIMInitEv", INSN_RET, False),
            ("_ZN7android16saupwkProcessKeyEib", INSN_RET, False),
        ],
    ),
    (
        "system/system_ext/lib64/libged_sys.so",
        [
            ("ged_create", INSN_RET_X0_NULL, True),
            ("ged_destroy", INSN_RET, True),
            ("ged_bridge_open", INSN_RET_W0_MINUS1, True),
            ("ged_bridge_call", INSN_RET_W0_MINUS1, True),
            ("get_bridge_client", INSN_RET_W0_ONE, False),
            ("ged_ge_alloc", INSN_RET_W0_MINUS1, True),
            ("ged_ge_get", INSN_RET_W0_MINUS1, True),
            ("ged_ge_set", INSN_RET_W0_MINUS1, True),
            ("ged_ge_query", INSN_RET_W0_MINUS1, True),
            ("ged_dmabuf_set_name", INSN_RET_W0_MINUS1, True),
            ("ged_kpi_create_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_destroy_sys", INSN_RET, False),
            ("ged_kpi_dequeue_buffer_tag_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_queue_buffer_tag_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_acquire_buffer_tag_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_buffer_connect_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_buffer_disconnect_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_target_FPS_hint_sys", INSN_RET_W0_ZERO, False),
            ("ged_kpi_hint_frame_info_sys", INSN_RET_W0_ZERO, False),
        ],
    ),
    (
        "system/lib64/oplus_performance_shared.so",
        [("OplusPerformanceController7initHalEv", INSN_RET_W0_ZERO, False)],
    ),
    (
        "system/lib64/liboplusvideoboostservice.so",
        [("OplusPerformanceController7initHalEv", INSN_RET_W0_ZERO, False)],
    ),
    (
        "system/system_ext/lib64/libaudioclientextimpl.so",
        [("OplusPerformanceController7initHalEv", INSN_RET_W0_ZERO, False)],
    ),
    (
        "system/system_ext/lib64/libcsextimpl.so",
        [("_ZN7android15sendExtRegisterEPNS_20CameraServiceExtImplE", INSN_RET_W0_ZERO, False)],
    ),
    (
        "system/system_ext/lib64/libcomposer_ext.so",
        [
            ("_ZN11ComposerExt13isAidlSupportEv", INSN_RET_W0_ZERO, True),
            ("_ZN11ComposerExt10ClientImpl4InitE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl6DeInitEv", INSN_RET_W0_ZERO, True),
            ("_ZN11ComposerExt10ClientImpl16isMSyncSupportedE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl17getDispDumpEnableE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl11getDispDumpE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl14msyncSetEnableE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl18msyncSetParamTableE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl25msyncGetDefaultParamTableE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl19setNextDisplayUsageE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl11setAutoModeE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl7getCtIdE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl18isFeatureSupportedE", INSN_RET_W0_MINUS22, False),
            ("_ZN11ComposerExt10ClientImpl20enableHWCLogWithPropEv", INSN_RET_W0_ZERO, True),
            ("_ZN11ComposerExt10ClientImpl15setScenarioHintE", INSN_RET_W0_ZERO, False),
            ("_ZN11ComposerExt10ClientImpl8kickIdleE", INSN_RET_W0_ZERO, False),
            ("14ClientImplAidl4InitE", INSN_RET_W0_MINUS1, False),
        ],
    ),
]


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


def parse_dynsym(data: bytes) -> list[tuple[str, int, int]]:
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
    res = []
    for pos in range(dynsym[4], dynsym[4] + dynsym[5], dynsym[9]):
        st_name, st_info, _, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", data, pos)
        if st_shndx != 0 and st_size > 0 and (st_info & 0xF) == 2:
            res.append((sname(dynstr, st_name), st_value, st_size))
    return res


def patch_symbols(src_path: str, dst_path: str, specs: list[tuple[str, bytes, bool]], verify: bool) -> None:
    buf = bytearray(open(src_path, "rb").read())
    syms = parse_dynsym(buf)
    for key, rep, exact in specs:
        if exact:
            matches = [(nm, val, sz) for nm, val, sz in syms if nm == key]
        else:
            matches = [(nm, val, sz) for nm, val, sz in syms if key in nm]
        assert matches, f"{os.path.basename(src_path)}: symbol '{key}' not found"
        for nm, val, sz in matches:
            assert sz >= len(rep), f"{nm}: size {sz} < patch {len(rep)}"
            off = rx_vaddr_to_offset(buf, val)
            buf[off : off + len(rep)] = rep
            print(f"  [PATCH] {os.path.basename(src_path)} {nm} @ {val:#x} (+{len(rep)}B)")
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    open(dst_path, "wb").write(buf)
    if verify and shutil.which("objdump"):
        out = subprocess.check_output(["objdump", "-d", dst_path], text=True, errors="replace")
        assert len(out) > 0


def patch_criticallog(src_path: str, dst_path: str, verify: bool) -> None:
    buf = bytearray(open(src_path, "rb").read())
    dis = subprocess.check_output(["objdump", "-d", src_path], text=True, errors="replace")
    hits = []
    for line in dis.splitlines():
        if "AServiceManager_getService@plt" in line and "\tbl\t" in line:
            m = re.match(r"^\s*([0-9a-fA-F]+):", line)
            if m:
                hits.append(int(m.group(1), 16))
    assert hits, "criticallog: no AServiceManager_getService@plt calls found"
    for vaddr in hits:
        off = rx_vaddr_to_offset(buf, vaddr)
        buf[off : off + 4] = INSN_MOV_X0_XZR
        print(f"  [PATCH] criticallog AServiceManager_getService @ {vaddr:#x} -> mov x0, xzr")
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    open(dst_path, "wb").write(buf)
    if verify:
        out = subprocess.check_output(["objdump", "-d", dst_path], text=True, errors="replace")
        assert "AServiceManager_getService@plt" not in out or "bl\t" not in "\n".join(
            l for l in out.splitlines() if "AServiceManager_getService@plt" in l
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-dir", default=STOCK_DEFAULT)
    parser.add_argument("--out-dir", default=MOD_ROOT)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    for rel, specs in SYMBOL_PATCHES:
        src = os.path.join(args.stock_dir, rel)
        if not os.path.isfile(src):
            print(f"  [SKIP] {rel} (not present in ColorOS 17)")
            continue
        patch_symbols(src, os.path.join(args.out_dir, rel), specs, args.verify)

    crit_src = os.path.join(args.stock_dir, "system/system_ext/bin/criticallog")
    if os.path.isfile(crit_src):
        patch_criticallog(crit_src, os.path.join(args.out_dir, "system/system_ext/bin/criticallog"), args.verify)

    # Samsung vendor Camera HAL: stub ExynosCamera::m_vplPreloadThreadFunc (fixes libvpl.so SIGSEGV on session close)
    cam_rel = "system/vendor/lib64/libexynoscamera3.so"
    cam_candidates = [
        os.path.join(args.stock_dir, cam_rel),
        os.path.join(REPO_ROOT, "downloads/coloros17/libexynoscamera3.so.pre-vpl-fix.bak"),
    ]
    cam_src = next((p for p in cam_candidates if os.path.isfile(p)), None)
    if cam_src:
        cam_dst = os.path.join(args.out_dir, cam_rel)
        patch_symbols(
            cam_src,
            cam_dst,
            [("_ZN7android12ExynosCamera22m_vplPreloadThreadFuncEv", INSN_RET_W0_ZERO, True)],
            args.verify,
        )
    else:
        print(f"  [SKIP] {cam_rel} (stock vendor lib not found; run install_coloros17_bundle.sh --pull-vendor-stock)")
    print("Native ELF64 C17 patching complete.")


if __name__ == "__main__":
    main()
