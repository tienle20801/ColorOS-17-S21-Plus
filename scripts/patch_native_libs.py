#!/usr/bin/env python3
"""Surgical ELF64 AArch64 binary patcher for ColorOS 15 S21+ (t2s) native HAL/MTK blockers."""

import argparse
import os
import shutil
import struct
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOD_ROOT = os.path.join(REPO_ROOT, "magisk-module-coloros-s21plus-t2s")

# Verified with `clang -target aarch64-linux-android -c` + `objdump -d`
INSN_RET = "c0035fd6"
INSN_RET_W0_ZERO = "e0031f2ac0035fd6"
INSN_RET_W0_ONE = "20008052c0035fd6"
INSN_RET_W0_MINUS1 = "00008012c0035fd6"
INSN_RET_X0_NULL = "e0031faac0035fd6"
INSN_RET_SHARED_X8_NULL = "1f7d00a9c0035fd6"
INSN_MOV_X0_XZR = "e0031faa"

# (rel_module_path, [(vaddr, expected_orig_hex, replacement_hex, symbol_desc), ...])
PATCH_SPECS: list[tuple[str, list[tuple[int, str, str, str]]]] = [
    (
        "system/system_ext/lib64/lib_inputflingerEx.so",
        [
            (0x48E0, "ff0303d1fd7b09a9", INSN_RET_W0_ZERO, "android::get_sau_mode_hidl"),
            (0x4A30, "ff0303d1fd7b08a9", INSN_RET_W0_ZERO, "android::get_sau_mode_aidl"),
            (0x4DB0, "fd7bbfa9fd030091", INSN_RET_W0_ZERO, "android::get_sau_mode"),
            (0x4DD0, "ff4302d1fd7b06a9", INSN_RET_SHARED_X8_NULL, "android::getStatbilityHalService"),
            (0x4FD0, "fd7bbba9fc0b00f9", INSN_RET, "android::saupwkIMInit"),
            (0x53F0, "ffc301d1fd7b04a9", INSN_RET, "android::saupwkProcessKey"),
        ],
    ),
    (
        "system/system_ext/lib64/libged_sys.so",
        [
            (0x8030, "fd7bbea9f30b00f9", INSN_RET_X0_NULL, "ged_create"),
            (0x80C0, "a00100b4080040b9", INSN_RET, "ged_destroy"),
            (0x9420, "fd7bbea9f30b00f9", INSN_RET_W0_MINUS1, "ged_bridge_open"),
            (0x94B0, "ff4301d1fd7b03a9", INSN_RET_W0_MINUS1, "ged_bridge_call"),
            (0x9590, "fd7bbea9f30b00f9", INSN_RET_W0_ONE, "get_bridge_client"),
            (0x95F0, "ff4301d1fd7b01a9", INSN_RET_W0_MINUS1, "ged_ge_alloc"),
            (0x9750, "ff0302d1fd7b02a9", INSN_RET_W0_MINUS1, "ged_ge_get"),
            (0x9910, "ffc301d1fd7b01a9", INSN_RET_W0_MINUS1, "ged_ge_set"),
            (0x9AC0, "ff4301d1fd7b02a9", INSN_RET_W0_MINUS1, "ged_ge_query"),
            (0x9BE0, "ff0301d1fd7b01a9", INSN_RET_W0_MINUS1, "ged_dmabuf_set_name"),
            # libgui GedKpiDebug checks `cbz w0, success` across buffer lifecycle hooks
            (0xBCD0, "e80f1bfcfdfb00a9", INSN_RET_W0_ZERO, "ged_kpi_create_sys"),
            (0xBF80, "fd7bbca9f70b00f9", INSN_RET, "ged_kpi_destroy_sys"),
            (0xC560, "ff8305d1fd7b11a9", INSN_RET_W0_ZERO, "ged_kpi_dequeue_buffer_tag_sys"),
            (0xC7D0, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_queue_buffer_tag_sys"),
            (0xC920, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_acquire_buffer_tag_sys"),
            (0xCA40, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_buffer_connect_sys"),
            (0xCB00, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_buffer_disconnect_sys"),
            (0xCBB0, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_target_FPS_hint_sys"),
            (0xCC10, "48000090080540b9", INSN_RET_W0_ZERO, "ged_kpi_hint_frame_info_sys"),
        ],
    ),
    (
        "system/lib64/oplus_performance_shared.so",
        [
            (0x10A30, "ffc302d1fd7b06a9", INSN_RET_W0_ZERO, "OplusPerformanceController::initHal"),
        ],
    ),
    (
        "system/lib64/liboplusvideoboostservice.so",
        [
            (0x1B7A0, "ffc302d1fd7b06a9", INSN_RET_W0_ZERO, "OplusPerformanceController::initHal"),
        ],
    ),
    (
        "system/system_ext/lib64/libaudioclientextimpl.so",
        [
            (0x1E3A0, "ffc302d1fd7b06a9", INSN_RET_W0_ZERO, "OplusPerformanceController::initHal"),
        ],
    ),
    (
        "system/system_ext/lib64/libcsextimpl.so",
        [
            (0x5F640, "ff8302d1fd7b06a9", INSN_RET_W0_ZERO, "android::sendExtRegister"),
        ],
    ),
    (
        "system/system_ext/bin/criticallog",
        [
            (0xBFB0, "00140094", INSN_MOV_X0_XZR, "writeTheiaNode skip AServiceManager_getService(IOplusProject)"),
            (0xC4BC, "bd120094", INSN_MOV_X0_XZR, "set_shutdown_detect skip AServiceManager_getService(IOplusProject)"),
        ],
    ),
]


def rx_vaddr_to_offset(data: bytes, vaddr: int) -> int:
    """Resolve an ELF64 executable segment virtual address to a file offset."""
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


def patch_elf(src_path: str, dst_path: str, entries: list[tuple[int, str, str, str]]) -> None:
    """Apply exact AArch64 prologue patches and verify output disassembly if objdump exists."""
    with open(src_path, "rb") as f:
        buf = bytearray(f.read())

    for vaddr, exp_hex, new_hex, sym in entries:
        exp = bytes.fromhex(exp_hex)
        rep = bytes.fromhex(new_hex)
        file_off = rx_vaddr_to_offset(buf, vaddr)
        got = bytes(buf[file_off : file_off + len(exp)])
        assert got == exp, f"{os.path.basename(src_path)} {sym} @ {vaddr:#x}: expected {exp.hex()}, got {got.hex()}"
        assert len(rep) <= len(exp), f"{sym}: replacement longer than checked prologue"
        buf[file_off : file_off + len(rep)] = rep
        print(f"Patched {os.path.basename(src_path)} {sym} @ {vaddr:#x} (file {file_off:#x})")

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    with open(dst_path, "wb") as f:
        f.write(buf)

    objdump = shutil.which("objdump")
    if objdump:
        for vaddr, _, new_hex, sym in entries:
            rep_len = len(bytes.fromhex(new_hex))
            dis = subprocess.check_output(
                [objdump, "-d", f"--start-address={vaddr:#x}", f"--stop-address={vaddr + rep_len:#x}", dst_path],
                text=True,
                errors="replace",
            )
            if new_hex == INSN_MOV_X0_XZR:
                assert "mov\tx0, xzr" in dis, f"Verification failed for {dst_path} {sym}: {dis}"
            else:
                assert "ret" in dis, f"Verification failed for {dst_path} {sym}: {dis}"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src-dir", default="/tmp/s21_diag/orig_libs", help="Directory containing stock pulled .so libs")
    p.add_argument("--out-dir", default="/tmp/s21_diag/patched_libs", help="Directory for patched .so outputs")
    p.add_argument(
        "--install-module",
        nargs="?",
        const=MOD_ROOT,
        default=None,
        help="Install patched .so/.bin files into Magisk module system/{lib64,system_ext/lib64,system_ext/bin}",
    )
    p.add_argument(
        "--only",
        action="append",
        default=[],
        help="Optional basename filter (e.g. --only criticallog) to patch only selected targets",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    only_set = set(args.only)
    for rel_path, entries in PATCH_SPECS:
        name = os.path.basename(rel_path)
        if only_set and name not in only_set:
            continue
        src_path = os.path.join(args.src_dir, name)
        out_path = os.path.join(args.out_dir, name)
        assert os.path.isfile(src_path), f"Missing stock binary: {src_path}"
        patch_elf(src_path, out_path, entries)
        if args.install_module:
            mod_dst = os.path.join(args.install_module, rel_path)
            os.makedirs(os.path.dirname(mod_dst), exist_ok=True)
            shutil.copy2(out_path, mod_dst)
            print(f"Installed -> {mod_dst}")


if __name__ == "__main__":
    main()
