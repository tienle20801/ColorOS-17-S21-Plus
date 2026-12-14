#!/usr/bin/env python3
"""
Reproducible, build-pinned ELF64 AArch64 patcher for Samsung Galaxy S21+ (t2s)
/vendor/lib64/sensors.sensorhub.so — UncalLightSensor (Sensor.TYPE_LIGHT, type 5)
ALS COPR-dead fallback (Formula F1, DEFAULT OFF / fail-open).

Design guardrails:
  - Patches ONLY UncalLightSensor::readEvents (type 5) at 0x20314 (`ucvtf s0, x8`).
  - LightSensor::readEvents (type 65601) is kept 100% byte-for-byte untouched for A/B control.
  - Default OFF: reads `vendor.t2s.als_copr_fix` via existing `property_get@plt` (0x30ef0);
    only active when value is exact "1". Any other value returns exact stock `(float)mcu_lux`.
  - Strict domain guard (fail-open to stock `(float)mcu_lux`):
    only active for mode0 (`atime == 16000 && again == 4096 && 0 <= b <= 55000 && c >= 0`).
  - Preserves full IEEE-754 float32 precision directly into `s0` (no integer truncation).
  - Fails closed if stock SHA-256, patch site instruction, PLT target, or RX cave mismatch.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK_DEFAULT = os.path.join(
    REPO_ROOT,
    "downloads/coloros17/extracted_stock/system/vendor/lib64/sensors.sensorhub.so",
)
BRIGHTNESS_PREVIEW_ZIP = os.path.join(
    REPO_ROOT, "dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0-brightness-preview.zip"
)
OUT_PREVIEW_ZIP = os.path.join(
    REPO_ROOT, "dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0-als-f2-preview.zip"
)
NFC_HAL_JAR = os.path.join(
    REPO_ROOT, "magisk-module-coloros17-s21plus-t2s/system/bin/t2s_nfc_hal.jar"
)

EXPECTED_STOCK_SHA256 = "5265aeb6c94994df3ce4001eef101e31a11ecca4bd868bdcc244b290687e2978"
HOOK_SITE_VADDR = 0x20314
EXPECTED_HOOK_INSN = bytes.fromhex("0001239e")  # ucvtf s0, x8
PROPERTY_GET_PLT = 0x30EF0
RX_SEG_VADDR = 0x19000
RX_SEG_ORIG_FILESZ = 0x18720
CAVE_VADDR = RX_SEG_VADDR + RX_SEG_ORIG_FILESZ  # 0x31720
CAVE_MAX_SIZE = 0x32000 - CAVE_VADDR  # 2272 bytes before .data.rel.ro
RW_SEG_VADDR = 0x35760
RW_SEG_ORIG_MEMSZ = 0x8988
STATE_VADDR = 0x3E100  # 32-byte zeroed .bss tail inside existing RW page 0x3e000..0x3f000
RW_SEG_NEW_MEMSZ = (STATE_VADDR + 0x20) - RW_SEG_VADDR  # 0x89c0
LIGHT_SENSOR_RANGE = (0x2C028, 0x2C304)  # type 65601 must remain byte-for-byte untouched

# Shared Formula F2-RGB C core (compiled identically into BOTH the AArch64 ELF cave
# and the native ARM64 offline replay harness — zero code drift).
EVAL_C_BODY = r"""
/*
 * Parse "<pct>,<sample_ms>" from vendor.t2s.als_roi_luma without libc calls.
 * Returns 1 if parsed cleanly (0 <= pct <= 100 && sample_ms > 0), else 0.
 */
static int t2s_parse_roi_prop(const char *s, int len, uint32_t *out_pct, uint64_t *out_ms) {
    if (len < 3 || len >= 92) return 0;
    int i = 0;
    uint32_t pct = 0;
    int digits = 0;
    while (i < len && s[i] >= '0' && s[i] <= '9') {
        pct = pct * 10u + (uint32_t)(s[i] - '0');
        if (pct > 100u) return 0;
        digits++;
        i++;
    }
    if (digits == 0 || i >= len || s[i] != ',') return 0;
    i++;
    uint64_t ms = 0;
    int ms_digits = 0;
    while (i < len && s[i] >= '0' && s[i] <= '9') {
        if (ms > 1000000000000ULL) return 0;
        ms = ms * 10ULL + (uint64_t)(s[i] - '0');
        ms_digits++;
        i++;
    }
    if (ms_digits == 0 || i != len || ms == 0ULL) return 0;
    *out_pct = pct;
    *out_ms = ms;
    return 1;
}

typedef struct {
    uint64_t dark_br_ms; /* CLOCK_BOOTTIME ms of most recent br <= 2 frame */
    int32_t  dark_b;     /* blue count at br <= 2 */
    int32_t  dark_c;     /* clear/IR count at br <= 2 */
} T2sWakeState;

/*
 * Formula F2-RGB (Soft-COPR + 600ms pre-commit wake-ramp bridge, fail-safe to F1):
 *   pkt layout (37-byte IIO buffer at caller [sp + 0x20] == [orig_x29 - 0x30]):
 *     +0x00: s32 mcu_lux   +0x04: s32 cct
 *     +0x08: s32 r         +0x0c: s32 g
 *     +0x10: s32 b         +0x14: s32 c
 *     +0x18: u16 again     +0x1a: u16 atime
 *     +0x1c: u8  br        +0x1d: u64 ts (CLOCK_BOOTTIME ns)
 */
float t2s_als_f1_eval(const uint8_t *pkt, uint64_t mcu_lux, T2sWakeState *st) {
    char prop[96]; /* >= PROP_VALUE_MAX (92) */
    int len = t2s_read_optin_prop(prop);
    if (len != 1 || prop[0] != '1') {
        return (float)mcu_lux;
    }

    int32_t b;
    int32_t c;
    uint16_t again;
    uint16_t atime;
    uint8_t br;
    uint64_t ts_ns;
    __builtin_memcpy(&b, pkt + 0x10, 4);
    __builtin_memcpy(&c, pkt + 0x14, 4);
    __builtin_memcpy(&again, pkt + 0x18, 2);
    __builtin_memcpy(&atime, pkt + 0x1a, 2);
    br = pkt[0x1c];
    __builtin_memcpy(&ts_ns, pkt + 0x1d, 8);

    /* Fail-open to stock MCU outside verified mode0 (atime=16000, again=4096) window */
    if (atime != 16000u || again != 4096u || b < 0 || b > 55000 || c < 0) {
        return (float)mcu_lux;
    }

    uint64_t ts_ms = ts_ns / 1000000ULL;

    /* Valid zero-count covered-dark frame (meta_event already filtered by caller) */
    if (b == 0 && c == 0) {
        if (st && br <= 2u) {
            st->dark_br_ms = ts_ms;
            st->dark_b = 0;
            st->dark_c = 0;
        }
        return 0.0f;
    }

    if (st && br <= 2u) {
        st->dark_br_ms = ts_ms;
        st->dark_b = b;
        st->dark_c = c;
    }

    float fb = (float)b;
    float fc = (float)c;
    float fbr = (float)br;

    /* Component 1: spectral OLED-nulling projection (k = 0.105 > max OLED primary 0.104) */
    float z = fc - 0.105f * fb;
    float lux_z = (z > 0.0f) ? (z * (15.0f / 51.0f)) : 0.0f;

    /* Read live 8x8 RGB Soft-COPR ROI scale ("<pct>,<boottime_ms>"); default fail-safe 1.0f */
    float s_sf = 1.0f;
    int roi_fresh = 0;
    int rlen = t2s_read_roi_prop(prop);
    uint32_t pct = 100u;
    uint64_t sample_ms = 0ULL;
    if (t2s_parse_roi_prop(prop, rlen, &pct, &sample_ms)) {
        int64_t age_ms = (int64_t)ts_ms - (int64_t)sample_ms;
        if (age_ms >= -250LL && age_ms <= 1200LL) {
            s_sf = (float)pct * 0.01f;
            roi_fresh = 1;
            if (st && br > 2u) {
                /* Soft-COPR is live; permanently close wake-ramp bridge for this session */
                st->dark_br_ms = 0ULL;
            }
        }
    }

    /* Component 2: 2-channel raw estimate minus Soft-COPR RGB-scaled OLED upper envelope. */
    float raw_lux = 0.0365f * fb - 0.086f * fc;
    if (raw_lux < 0.0f) raw_lux = 0.0f;
    float l_oled = (br > 2u) ? (0.00028f * fbr * fbr + 0.105f * fbr + 1.0f) : 0.0f;

    /* Pre-commit 600ms wake-ramp bridge: if br just jumped <=2 -> >2 before SF committed frame 0
     * AND (b,c) barely moved (|db|<=35, |dc|<=12, anchor_b>0), subtract observed db + 0.5 lux margin.
     * Immediately aborts to fail-safe s_sf=1.0 on dark room (anchor_b==0), hand cover, white flash,
     * or >600ms elapsed. */
    float lux_env;
    if (br > 2u && !roi_fresh && st && st->dark_br_ms > 0ULL && st->dark_b > 0) {
        int64_t since_dark = (int64_t)ts_ms - (int64_t)st->dark_br_ms;
        int32_t db = b - st->dark_b;
        int32_t dc = c - st->dark_c;
        if (since_dark >= 0LL && since_dark <= 600LL &&
            db >= -35 && db <= 35 && dc >= -12 && dc <= 12) {
            float obs_oled = (db > 0) ? (0.0365f * (float)db) : 0.0f;
            lux_env = raw_lux - obs_oled - 0.5f;
        } else {
            st->dark_br_ms = 0ULL;
            lux_env = raw_lux - s_sf * l_oled;
        }
    } else {
        lux_env = raw_lux - s_sf * l_oled;
    }
    if (lux_env < 0.0f) lux_env = 0.0f;

    return (lux_z > lux_env) ? lux_z : lux_env;
}
"""

# Pure C + deterministic top-level AAPCS64 ASM (zero .rodata/.data/.bss relocations,
# zero inline-asm register allocation hazards).
HOOK_C_SOURCE = r"""
#include <stdint.h>

extern int t2s_read_optin_prop(char *buf);
extern int t2s_read_roi_prop(char *buf);
""" + EVAL_C_BODY + r"""
/*
 * Tail-call property_get("vendor.t2s.als_copr_fix", buf, "0") and
 * property_get("vendor.t2s.als_roi_luma", buf, "100,0") with PC-relative literals in .text.
 */
__asm__(
    ".section .text, \"ax\", @progbits\n\t"
    ".balign 4\n\t"
    "t2s_read_optin_prop:\n\t"
    "mov x1, x0\n\t"
    "adr x0, .Lt2s_prop_key\n\t"
    "adr x2, .Lt2s_prop_def\n\t"
    "b property_get\n\t"
    ".balign 4\n\t"
    "t2s_read_roi_prop:\n\t"
    "mov x1, x0\n\t"
    "adr x0, .Lt2s_roi_key\n\t"
    "adr x2, .Lt2s_roi_def\n\t"
    "b property_get\n\t"
    ".Lt2s_prop_key:\n\t"
    ".asciz \"vendor.t2s.als_copr_fix\"\n\t"
    ".Lt2s_prop_def:\n\t"
    ".asciz \"0\"\n\t"
    ".Lt2s_roi_key:\n\t"
    ".asciz \"vendor.t2s.als_roi_luma\"\n\t"
    ".Lt2s_roi_def:\n\t"
    ".asciz \"100,0\"\n\t"
    ".balign 4\n\t"
);

/*
 * Trampoline entered via `bl 0x31720` replacing `0x20314: ucvtf s0, x8`.
 * Preserves live caller-saved `x1` (&mPendingEvent) + `x29`/`x30`.
 * Caller frame has `sp = orig_x29 - 0x50`, so IIO packet `[sp + 0x20]` == `[orig_x29 - 0x30]`.
 */
__asm__(
    ".section .text.entry, \"ax\", @progbits\n\t"
    ".global t2s_als_f1_trampoline\n\t"
    ".balign 4\n\t"
    "t2s_als_f1_trampoline:\n\t"
    "sub sp, sp, #0x20\n\t"
    "stp x29, x30, [sp]\n\t"
    "str x1, [sp, #0x10]\n\t"
    "sub x0, x29, #0x30\n\t"
    "mov x1, x8\n\t"
    "adrp x2, t2s_wake_state_sym\n\t"
    "add x2, x2, :lo12:t2s_wake_state_sym\n\t"
    "bl t2s_als_f1_eval\n\t"
    "ldr x1, [sp, #0x10]\n\t"
    "ldp x29, x30, [sp]\n\t"
    "add sp, sp, #0x20\n\t"
    "ret\n\t"
);
"""


def encode_bl(from_vaddr: int, to_vaddr: int) -> bytes:
    delta = to_vaddr - from_vaddr
    assert delta % 4 == 0, f"Unaligned BL delta {delta}"
    imm26 = delta >> 2
    assert -(1 << 25) <= imm26 < (1 << 25), f"BL target out of range: {delta:#x}"
    insn = 0x94000000 | (imm26 & 0x03FFFFFF)
    return struct.pack("<I", insn)


def compile_and_link_cave(cave_vaddr: int, prop_get_vaddr: int) -> bytes:
    """Compile HOOK_C_SOURCE with clang --target=aarch64-none-elf and resolve relocations."""
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "hook.c")
        obj = os.path.join(td, "hook.o")
        with open(src, "w") as f:
            f.write(HOOK_C_SOURCE)
        cmd = [
            "clang",
            "--target=aarch64-none-elf",
            "-O2",
            "-ffreestanding",
            "-fno-stack-protector",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-fno-jump-tables",
            "-fPIC",
            "-mcpu=generic",
            "-c",
            src,
            "-o",
            obj,
        ]
        subprocess.check_call(cmd)
        raw = open(obj, "rb").read()

    # Parse ELF64 sections, symbols, and relocations from hook.o
    e_shoff = struct.unpack_from("<Q", raw, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw, 58)
    secs = []
    for i in range(e_shnum):
        sh = struct.unpack_from("<IIQQQQIIQQ", raw, e_shoff + i * e_shentsize)
        secs.append(sh)
    shstr_off = secs[e_shstrndx][4]

    def get_str(tbl_off: int, idx: int) -> str:
        end = raw.index(b"\x00", tbl_off + idx)
        return raw[tbl_off + idx : end].decode("utf-8", "replace")

    by_name = {get_str(shstr_off, s[0]): (i, s) for i, s in enumerate(secs)}

    # Reject any unexpected allocatable data/rodata/bss sections
    allowed_alloc = {".text.entry", ".text"}
    for name, (_, s) in by_name.items():
        sh_flags, sh_size = s[2], s[5]
        if (sh_flags & 0x2) and sh_size > 0 and name not in allowed_alloc:
            raise RuntimeError(f"Unexpected alloc section {name} ({sh_size}B) in hook.o")

    # Concatenate .text.entry (at offset 0) + .text (4-byte aligned)
    entry_idx, entry_s = by_name[".text.entry"]
    text_idx, text_s = by_name[".text"]
    entry_bytes = raw[entry_s[4] : entry_s[4] + entry_s[5]]
    text_bytes = raw[text_s[4] : text_s[4] + text_s[5]]
    text_base_off = (len(entry_bytes) + 3) & ~3
    blob = bytearray(entry_bytes.ljust(text_base_off, b"\x00") + text_bytes)
    while len(blob) % 4 != 0:
        blob.append(0)

    sec_vaddr = {
        entry_idx: cave_vaddr,
        text_idx: cave_vaddr + text_base_off,
    }

    # Parse symtab
    _, sym_s = by_name[".symtab"]
    _, str_s = by_name[".strtab"]
    syms = []
    for pos in range(sym_s[4], sym_s[4] + sym_s[5], sym_s[9]):
        st_name, st_info, _, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", raw, pos)
        syms.append((get_str(str_s[4], st_name), st_shndx, st_value))

    # Apply RELA relocations for .text.entry and .text
    prop_calls = 0
    for rname, target_sec_idx in [(".rela.text.entry", entry_idx), (".rela.text", text_idx)]:
        if rname not in by_name:
            continue
        _, rs = by_name[rname]
        base_off = sec_vaddr[target_sec_idx] - cave_vaddr
        for pos in range(rs[4], rs[4] + rs[5], rs[9]):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", raw, pos)
            r_sym = r_info >> 32
            r_type = r_info & 0xFFFFFFFF
            sname, st_shndx, st_value = syms[r_sym]
            patch_off = base_off + r_offset
            patch_vaddr = cave_vaddr + patch_off

            if sname == "property_get" and st_shndx == 0:
                target_vaddr = prop_get_vaddr + r_addend
                prop_calls += 1
            elif sname == "t2s_wake_state_sym" and st_shndx == 0:
                target_vaddr = STATE_VADDR + r_addend
            elif st_shndx in sec_vaddr:
                target_vaddr = sec_vaddr[st_shndx] + st_value + r_addend
            else:
                raise RuntimeError(f"Unresolved relocation {rname}: sym={sname!r} shndx={st_shndx} type={r_type}")

            if r_type in (283, 282):  # R_AARCH64_CALL26 / R_AARCH64_JUMP26
                insn = struct.unpack_from("<I", blob, patch_off)[0]
                op = insn & 0xFC000000
                delta = target_vaddr - patch_vaddr
                assert delta % 4 == 0
                imm26 = (delta >> 2) & 0x03FFFFFF
                struct.pack_into("<I", blob, patch_off, op | imm26)
            elif r_type == 275:  # R_AARCH64_ADR_PREL_PG_HI21
                insn = struct.unpack_from("<I", blob, patch_off)[0]
                page_delta = ((target_vaddr & ~0xFFF) - (patch_vaddr & ~0xFFF)) >> 12
                immlo = page_delta & 0x3
                immhi = (page_delta >> 2) & 0x7FFFF
                insn = (insn & 0x9F00001F) | (immlo << 29) | (immhi << 5)
                struct.pack_into("<I", blob, patch_off, insn)
            elif r_type == 277:  # R_AARCH64_ADD_ABS_LO12_NC
                insn = struct.unpack_from("<I", blob, patch_off)[0]
                imm12 = target_vaddr & 0xFFF
                insn = (insn & 0xFFC003FF) | (imm12 << 10)
                struct.pack_into("<I", blob, patch_off, insn)
            else:
                raise RuntimeError(f"Unsupported relocation type {r_type} for {sname}")

    assert prop_calls == 2, f"Expected exactly 2 property_get calls, got {prop_calls}"
    assert len(blob) <= CAVE_MAX_SIZE, f"Cave too large: {len(blob)} > {CAVE_MAX_SIZE}"
    return bytes(blob)


def patch_sensorhub(src_path: str, dst_path: str, verify: bool) -> dict:
    orig = open(src_path, "rb").read()
    sha = hashlib.sha256(orig).hexdigest()
    if sha != EXPECTED_STOCK_SHA256:
        raise RuntimeError(f"Stock SHA-256 mismatch: {sha} != {EXPECTED_STOCK_SHA256} (refusing to patch!)")

    buf = bytearray(orig)
    assert buf[:4] == b"\x7fELF" and buf[4] == 2, "Not ELF64"

    # Verify RX and RW PT_LOAD headers
    e_phoff = struct.unpack_from("<Q", buf, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", buf, 54)
    rx_ph_off = None
    rw_ph_off = None
    for i in range(e_phnum):
        po = e_phoff + i * e_phentsize
        p_type, p_flags, p_off, p_vaddr, _, p_filesz, p_memsz, _ = struct.unpack_from("<IIQQQQQQ", buf, po)
        if p_type == 1 and p_flags == 5 and p_vaddr == RX_SEG_VADDR:
            assert p_off == RX_SEG_VADDR and p_filesz == RX_SEG_ORIG_FILESZ and p_memsz == RX_SEG_ORIG_FILESZ
            rx_ph_off = po
        elif p_type == 1 and p_flags == 6 and p_vaddr == RW_SEG_VADDR:
            assert p_memsz == RW_SEG_ORIG_MEMSZ
            rw_ph_off = po
    assert rx_ph_off is not None, "Expected RX PT_LOAD segment not found"
    assert rw_ph_off is not None, "Expected RW PT_LOAD segment not found"

    # Verify hook site instruction & zero tail cave
    assert buf[HOOK_SITE_VADDR : HOOK_SITE_VADDR + 4] == EXPECTED_HOOK_INSN, (
        f"Unexpected instruction at {HOOK_SITE_VADDR:#x}: {buf[HOOK_SITE_VADDR:HOOK_SITE_VADDR+4].hex()}"
    )
    cave = compile_and_link_cave(CAVE_VADDR, PROPERTY_GET_PLT)
    assert all(b == 0 for b in buf[CAVE_VADDR : CAVE_VADDR + len(cave)]), "RX tail cave not zero!"

    # Apply surgical patch: 1 BL + cave + RX p_filesz/p_memsz bump + RW p_memsz +32B .bss tail
    buf[HOOK_SITE_VADDR : HOOK_SITE_VADDR + 4] = encode_bl(HOOK_SITE_VADDR, CAVE_VADDR)
    buf[CAVE_VADDR : CAVE_VADDR + len(cave)] = cave
    new_filesz = RX_SEG_ORIG_FILESZ + len(cave)
    struct.pack_into("<Q", buf, rx_ph_off + 32, new_filesz)  # RX p_filesz
    struct.pack_into("<Q", buf, rx_ph_off + 40, new_filesz)  # RX p_memsz
    struct.pack_into("<Q", buf, rw_ph_off + 40, RW_SEG_NEW_MEMSZ)  # RW p_memsz (.bss tail @ 0x3e100)

    # Verify LightSensor::readEvents (type 65601) is 100% untouched
    ls_s, ls_e = LIGHT_SENSOR_RANGE
    assert buf[ls_s:ls_e] == orig[ls_s:ls_e], "LightSensor (65601) was modified!"

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    open(dst_path, "wb").write(buf)

    if verify:
        dis_hook = subprocess.check_output(
            ["objdump", "-d", f"--start-address={HOOK_SITE_VADDR-12:#x}", f"--stop-address={HOOK_SITE_VADDR+24:#x}", dst_path],
            text=True,
        )
        assert f"bl\t{CAVE_VADDR:#x}" in dis_hook or f"bl\t0x{CAVE_VADDR:x}" in dis_hook, dis_hook
        # Disassemble exact cave bytes at CAVE_VADDR via a minimal ELF64 AArch64 wrapper
        # (macOS LLVM objdump does not support GNU `-b binary`).
        with tempfile.TemporaryDirectory() as td:
            celf = os.path.join(td, "cave.elf")
            shstr = b"\x00.text\x00.shstrtab\x00"
            code_off = 64
            shstr_off = code_off + len(cave)
            sh_off = (shstr_off + len(shstr) + 7) & ~7
            ehdr = struct.pack(
                "<16sHHIQQQIHHHHHH",
                b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
                2, 183, 1, CAVE_VADDR, 0, sh_off, 0, 64, 0, 0, 64, 3, 2,
            )
            sh0 = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
            sh1 = struct.pack("<IIQQQQIIQQ", 1, 1, 6, CAVE_VADDR, code_off, len(cave), 0, 0, 4, 0)
            sh2 = struct.pack("<IIQQQQIIQQ", 7, 3, 0, 0, shstr_off, len(shstr), 0, 0, 1, 0)
            elf_blob = ehdr + bytes(cave) + shstr
            elf_blob = elf_blob.ljust(sh_off, b"\x00") + sh0 + sh1 + sh2
            open(celf, "wb").write(elf_blob)
            dis_cave = subprocess.check_output(["objdump", "-d", celf], text=True)
        assert re.search(rf"\b(b|bl)\s+0x{PROPERTY_GET_PLT:x}\b", dis_cave), dis_cave
        assert re.search(rf"adrp\s+x2,\s+0x{STATE_VADDR & ~0xfff:x}\b", dis_cave), dis_cave
        assert re.search(rf"add\s+x2,\s+x2,\s+#0x{STATE_VADDR & 0xfff:x}\b", dis_cave), dis_cave
        print("=== Verified hook site disassembly ===")
        print(dis_hook.strip())
        print(f"=== Verified cave ({len(cave)} bytes @ {CAVE_VADDR:#x}..{CAVE_VADDR+len(cave):#x}) ===")
        print(dis_cave.strip())

    out_sha = hashlib.sha256(buf).hexdigest()
    return {
        "stock_sha256": sha,
        "patched_sha256": out_sha,
        "cave_vaddr": hex(CAVE_VADDR),
        "cave_bytes": len(cave),
        "size": len(buf),
    }


def run_native_arm64_replay(log_paths: list[tuple[str, str]]) -> None:
    """Compile & run the EXACT C implementation natively on ARM64 host against all 184 samples + edge cases."""
    harness_c = r"""
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

static char g_optin_val[96] = "0";
static char g_roi_val[96] = "100,0";

int property_get(const char *key, char *value, const char *default_value) {
    const char *src = default_value;
    if (strcmp(key, "vendor.t2s.als_copr_fix") == 0 && g_optin_val[0] != '\0') {
        src = g_optin_val;
    } else if (strcmp(key, "vendor.t2s.als_roi_luma") == 0 && g_roi_val[0] != '\0') {
        src = g_roi_val;
    }
    strncpy(value, src, 91);
    value[91] = '\0';
    return (int)strlen(value);
}

static int t2s_read_optin_prop(char *buf) {
    return property_get("vendor.t2s.als_copr_fix", buf, "0");
}
static int t2s_read_roi_prop(char *buf) {
    return property_get("vendor.t2s.als_roi_luma", buf, "100,0");
}
""" + EVAL_C_BODY + r"""
int main(void) {
    char optin_in[32], roi_in[64];
    int32_t b, c;
    unsigned again, atime, br, reset_st;
    unsigned long long mcu_lux, ts_ms;
    T2sWakeState st;
    memset(&st, 0, sizeof(st));
    while (scanf("%u %31s %63s %d %d %u %u %u %llu %llu",
                 &reset_st, optin_in, roi_in, &b, &c, &again, &atime, &br, &mcu_lux, &ts_ms) == 10) {
        if (reset_st) memset(&st, 0, sizeof(st));
        if (strcmp(optin_in, "UNSET") == 0) g_optin_val[0] = '\0';
        else strncpy(g_optin_val, optin_in, sizeof(g_optin_val) - 1);
        if (strcmp(roi_in, "UNSET") == 0) g_roi_val[0] = '\0';
        else strncpy(g_roi_val, roi_in, sizeof(g_roi_val) - 1);
        uint8_t pkt[37];
        memset(pkt, 0, sizeof(pkt));
        uint16_t ag16 = (uint16_t)again;
        uint16_t at16 = (uint16_t)atime;
        uint64_t ts_ns = (uint64_t)ts_ms * 1000000ULL;
        memcpy(pkt + 0x10, &b, 4);
        memcpy(pkt + 0x14, &c, 4);
        memcpy(pkt + 0x18, &ag16, 2);
        memcpy(pkt + 0x1a, &at16, 2);
        pkt[0x1c] = (uint8_t)br;
        memcpy(pkt + 0x1d, &ts_ns, 8);
        float out = t2s_als_f1_eval(pkt, (uint64_t)mcu_lux, &st);
        printf("%.6f\n", out);
    }
    return 0;
}
"""
    CELL_PCT = {
        "BLACK_LOW": 0, "BLACK_LOW_END": 0, "BLACK_MID": 0, "BLACK_HIGH": 0,
        "GRAY_MID": 27, "GRAY_HIGH": 27,
        "WHITE_LOW": 100, "WHITE_MID": 100, "WHITE_HIGH": 100, "WHITE_MAX": 100,
        "RED_MID": 55, "RED_HIGH": 55,
        "GREEN_MID": 58, "GREEN_HIGH": 58,
        "BLUE_MID": 14, "BLUE_HIGH": 14,
    }
    with tempfile.TemporaryDirectory() as td:
        hc = os.path.join(td, "harness.c")
        hb = os.path.join(td, "harness")
        open(hc, "w").write(harness_c)
        subprocess.check_call(["clang", "-O2", hc, "-o", hb])

        def eval_batch(rows, stateful=False):
            inp = "\n".join(
                f"{0 if (stateful and idx > 0) else 1} {op} {rp} {b} {c} {ag} {at} {br} {ml} {ts}"
                for idx, (op, rp, b, c, ag, at, br, ml, ts) in enumerate(rows)
            ) + "\n"
            out = subprocess.check_output([hb], input=inp, text=True).splitlines()
            return [float(x) for x in out]

        # 1. Synthetic unit tests with explicit pass/fail assertions
        synth = [
            # (optin, roi, b, c, again, atime, br, mcu_lux, ts_ms, desc, lo, hi)
            ("UNSET", "0,50000",   704, 125, 4096, 16000, 77,  1,    50100, "OFF_UNSET_passthrough", 1.0, 1.0),
            ("0",     "0,50000",   704, 125, 4096, 16000, 77,  1,    50100, "OFF_ZERO_passthrough", 1.0, 1.0),
            ("2",     "0,50000",   704, 125, 4096, 16000, 77,  1,    50100, "OFF_BADVAL_passthrough", 1.0, 1.0),
            ("10",    "0,50000",   704, 125, 4096, 16000, 77,  1,    50100, "OFF_LEN2_passthrough", 1.0, 1.0),
            ("1",     "0,50000",   704, 125, 2048, 350,   145, 15,   50100, "ON_MODE1_passthrough", 15.0, 15.0),
            ("1",     "0,50000",   704, 125, 2048, 16000, 145, 120,  50100, "ON_GAIN2048_passthrough", 120.0, 120.0),
            ("1",     "0,50000",   55001, 6000, 4096, 16000, 182, 1800, 50100, "ON_B_SAT_passthrough", 1800.0, 1800.0),
            ("1",     "0,50000",   -1,  100, 4096, 16000, 77,  42,   50100, "ON_NEG_B_passthrough", 42.0, 42.0),
            ("1",     "0,50000",   500, -1,  4096, 16000, 77,  42,   50100, "ON_NEG_C_passthrough", 42.0, 42.0),
            ("1",     "0,50000",   0,   0,   4096, 16000, 182, 2,    50100, "ON_ZERO_DARK_returns_0", 0.0, 0.0),
            ("1",     "100,50000", 1141, 131, 4096, 16000, 182, 2,   50100, "ON_FLOAT32_B2_TR1_3p29", 3.25, 3.35),
            ("1",     "2,50000",   392, 46,  4096, 16000, 94,  1,    50100, "ON_LIVE_10LUX_COOL_LED_LOCKSCREEN", 9.5, 10.5),
            ("1",     "0,50000",   396, 38,  4096, 16000, 97,  1,    50100, "ON_LIVE_T3_POLL1_PURE_LED_CB0096", 10.8, 11.5),
            ("1",     "7,50000",   437, 43,  4096, 16000, 97,  1,    50100, "ON_LIVE_T3_POLL6_PURE_LED_CB0098", 10.8, 11.7),
            ("1",     "96,50000",  715, 70,  4096, 16000, 82,  1,    50100, "ON_LIVE_WHITE_96PCT_PURE_LED", 8.5, 10.0),
            ("1",     "2,50200",   392, 46,  4096, 16000, 94,  1,    50100, "ON_SLIGHT_FUTURE_100MS_OK", 9.5, 10.5),
            ("1",     "2,48500",   392, 46,  4096, 16000, 94,  1,    50100, "ON_STALE_1600MS_FAILSAFE_F1", 1.3, 1.6),
            ("1",     "2,50450",   392, 46,  4096, 16000, 94,  1,    50100, "ON_FUTURE_350MS_FAILSAFE_F1", 1.3, 1.6),
            ("1",     "100,0",     392, 46,  4096, 16000, 94,  1,    50100, "ON_PROTECTED_OR_OFF_FAILSAFE_F1", 1.3, 1.6),
            ("1",     "UNSET",     392, 46,  4096, 16000, 94,  1,    50100, "ON_ROI_UNSET_FAILSAFE_F1", 1.3, 1.6),
            ("1",     "bad,val",   392, 46,  4096, 16000, 94,  1,    50100, "ON_ROI_MALFORMED_FAILSAFE_F1", 1.3, 1.6),
            ("1",     "100,50000", 1538, 157, 4096, 16000, 255, 4,   50100, "ON_DARK_WHITE_MAX_PLUS2", 0.0, 0.2),
            ("1",     "55,50000",  510, 56,  4096, 16000, 182, 1,    50100, "ON_DARK_RED_HIGH_PLUS2", 0.0, 1.0),
            ("1",     "58,50000",  520, 48,  4096, 16000, 182, 1,    50100, "ON_DARK_GREEN_HIGH_PLUS2", 0.0, 0.2),
            ("1",     "14,50000",  123, 13,  4096, 16000, 182, 0,    50100, "ON_DARK_BLUE_HIGH_PLUS2", 0.0, 0.2),
        ]
        res = eval_batch([x[:9] for x in synth])
        print("\n=== Native ARM64 Synthetic, Freshness & Fail-Safe Tests ===")
        for row, val in zip(synth, res):
            desc, lo, hi = row[9], row[10], row[11]
            print(f"  {desc:40s} -> {val:.4f}  (expect {lo:.2f}..{hi:.2f})")
            assert lo <= val <= hi, f"{desc}: got {val}, expected {lo}..{hi}"

        # Stateful multi-frame wake-ramp bridge tests
        seq_lit_wake = eval_batch([
            ("1", "100,0",   490, 49, 4096, 16000, 0,   14, 60000),  # br=0 pure ambient -> 13.67
            ("1", "100,0",   494, 49, 4096, 16000, 104, 1,  60120),  # +120ms pre-commit br=104 -> bridged (~13.17!)
            ("1", "15,60220",520, 52, 4096, 16000, 104, 1,  60250),  # +250ms Soft-COPR live -> ~12.2
            ("1", "100,0",   494, 49, 4096, 16000, 104, 1,  60400),  # protected/cleared after handoff -> fail-safe 0.0!
        ], stateful=True)
        assert seq_lit_wake[0] > 13.0 and seq_lit_wake[1] > 12.5 and seq_lit_wake[2] > 11.5 and seq_lit_wake[3] < 0.5, seq_lit_wake
        seq_dark_white = eval_batch([
            ("1", "100,0", 0,   0,  4096, 16000, 0,   0, 70000),     # pitch black br=0 -> 0.0
            ("1", "100,0", 450, 44, 4096, 16000, 104, 1, 70120),     # white lockscreen -> MUST stay 0.0!
        ], stateful=True)
        assert seq_dark_white[0] == 0.0 and seq_dark_white[1] == 0.0, seq_dark_white
        seq_hand_cover = eval_batch([
            ("1", "100,0", 490, 49, 4096, 16000, 0,   14, 80000),    # lit br=0 -> 13.67
            ("1", "100,0", 100, 10, 4096, 16000, 104, 1,  80120),    # hand covers sensor (db=-390) -> aborts to 0.0!
        ], stateful=True)
        assert seq_hand_cover[0] > 13.0 and seq_hand_cover[1] == 0.0, seq_hand_cover
        seq_timeout = eval_batch([
            ("1", "100,0", 490, 49, 4096, 16000, 0,   14, 90000),    # lit br=0 -> 13.67
            ("1", "100,0", 494, 49, 4096, 16000, 104, 1,  90700),    # +700ms > 600ms -> expires to fail-safe 0.0!
        ], stateful=True)
        assert seq_timeout[0] > 13.0 and seq_timeout[1] < 0.5, seq_timeout
        print(f"  [WAKE BRIDGE PASS] lit_wake={[round(x,2) for x in seq_lit_wake]} dark_white={seq_dark_white} hand_cover={[round(x,2) for x in seq_hand_cover]} timeout={[round(x,2) for x in seq_timeout]}")

        # Boundary smoothness check: b=400, br=118, s_sf=0, c=40..50 (perfectly linear, zero cliff!)
        b_rows = [("1", "0,50000", 400, c, 4096, 16000, 118, 1, 50100) for c in range(40, 51)]
        b_vals = eval_batch(b_rows)
        max_step = max(abs(b_vals[i + 1] - b_vals[i]) for i in range(len(b_vals) - 1))
        print(f"  [BOUNDARY SMOOTHNESS] b=400 br=118 c=40..50 max_1count_step={max_step:.3f} (< 0.2)")
        assert max_step < 0.2, f"Unexpected step: {max_step} vals={b_vals}"

        # 2. Replay ALL 184 real measured samples (must NOT silently skip missing files!)
        total_real = 0
        dark_max = 0.0
        b2_min = 999.0
        for tag, path in log_paths:
            if not os.path.isfile(path):
                raise FileNotFoundError(f"Required measured log missing: {path}")
            rows_on, rows_lag1, rows_off, meta = [], [], [], []
            cur_cell = ""
            with open(path) as f:
                for line in f:
                    m = re.match(r"CELL=(\S+)", line)
                    if m:
                        cur_cell = m.group(1)
                        continue
                    m = re.match(r"\s+(TR\d|S\d)\s+(?:t=\d+\s+)?pbr=(\d+)\s+(?:abr=\d+\s+)?raw=([-\d,]+)\s+ev5=\[(.*?)\]", line)
                    if m:
                        pbr = int(m.group(2))
                        r, g, b, c, atime, again = [int(x) for x in m.group(3).split(",")]
                        em = re.search(r"v0=([-\d.]+)", m.group(4))
                        ev5 = int(round(float(em.group(1)))) if em else 0
                        pct = CELL_PCT[cur_cell]
                        rows_on.append(("1", f"{pct},50000", b, c, again, atime, pbr, ev5, 50100))
                        rows_lag1.append(("1", "100,50000", b, c, again, atime, pbr, ev5, 50100))
                        rows_off.append(("0", f"{pct},50000", b, c, again, atime, pbr, ev5, 50100))
                        meta.append((cur_cell, m.group(1), ev5))
            assert len(rows_on) >= 30, f"Too few samples parsed from {tag}: {len(rows_on)}"
            vals_on = eval_batch(rows_on)
            vals_lag1 = eval_batch(rows_lag1)
            vals_off = eval_batch(rows_off)
            for (_, _, ev5), vo in zip(meta, vals_off):
                assert vo == float(ev5), f"OFF mismatch on {tag}: {vo} != {ev5}"
            total_real += len(vals_on)
            if "DARK" in tag:
                mx, mxl1 = max(vals_on), max(vals_lag1)
                dark_max = max(dark_max, mx)
                assert mx <= 0.15 and mxl1 <= 0.15, f"{tag} dark max too high: {mx}/{mxl1}"
                print(f"  [REPLAY PASS] {tag:15s} n={len(vals_on):2d} OFF=exact ON_max={mx:.4f} failsafe_F1_max={mxl1:.4f} (all <= 2.0)")
            elif tag == "B2_7LUX":
                mn, mnl1 = min(vals_on), min(vals_lag1)
                b2_min = min(b2_min, mn)
                assert mn > 3.0 and mnl1 > 3.0 and max(vals_on) <= 9.0, f"{tag} out of range: {mn}..{max(vals_on)}"
                print(f"  [REPLAY PASS] {tag:15s} n={len(vals_on):2d} OFF=exact ON={mn:.2f}..{max(vals_on):.2f} failsafe_F1_min={mnl1:.2f} (> 3.0)")
            elif tag == "P1_LIT_15LUX":
                assert 13.5 <= min(vals_on) and max(vals_on) <= 16.5, f"{tag} out of range: {min(vals_on)}..{max(vals_on)}"
                print(f"  [REPLAY PASS] {tag:15s} n={len(vals_on):2d} OFF=exact ON={min(vals_on):.2f}..{max(vals_on):.2f} (15-lux target)")
            elif tag == "P3B_BRIGHT_LED":
                assert 270.0 <= min(vals_on) and max(vals_on) <= 750.0, f"{tag} out of range: {min(vals_on)}..{max(vals_on)}"
                print(f"  [REPLAY PASS] {tag:15s} n={len(vals_on):2d} OFF=exact ON={min(vals_on):.2f}..{max(vals_on):.2f} (bright cool LED)")
        assert total_real == 184, f"Expected 184 real samples, got {total_real}"
        print(f"=== ALL {total_real} REAL SAMPLES + {len(synth)} SYNTHETIC + BOUNDARY TESTS PASSED (dark_max={dark_max:.4f}, b2_min={b2_min:.4f}) ===")


def build_preview_zip(patched_so: str, base_zip: str, out_zip: str, nfc_hal_jar: str | None = None) -> str:
    assert os.path.isfile(base_zip), f"Missing base preview ZIP: {base_zip}"
    target_arc = "system/vendor/lib64/sensors.sensorhub.so"
    nfc_arc = "system/bin/t2s_nfc_hal.jar"
    with tempfile.NamedTemporaryFile(delete=False, suffix=".zip", dir=os.path.dirname(out_zip)) as tf:
        tmp_zip = tf.name
    try:
        with zipfile.ZipFile(base_zip, "r") as zin, zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == target_arc or (nfc_hal_jar and item.filename == nfc_arc):
                    continue
                data = zin.read(item.filename)
                if item.filename == "customize.sh":
                    text = data.decode("utf-8")
                    old_line = 'set_perm "$MODPATH/system/vendor/lib64/libexynoscamera3.so" 0 0 0644 u:object_r:vendor_file:s0'
                    new_lines = (
                        'for _vlib in "$MODPATH/system/vendor/lib64/"*.so; do\n'
                        '  [ -f "$_vlib" ] && set_perm "$_vlib" 0 0 0644 u:object_r:vendor_file:s0\n'
                        'done'
                    )
                    assert old_line in text, "Expected vendor lib set_perm line not found in customize.sh"
                    data = text.replace(old_line, new_lines, 1).encode("utf-8")
                zout.writestr(item, data)
            for arc, fpath in [(target_arc, patched_so)] + ([(nfc_arc, nfc_hal_jar)] if nfc_hal_jar else []):
                zi = zipfile.ZipInfo(arc)
                zi.external_attr = (0o100644 << 16)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, open(fpath, "rb").read())
        os.replace(tmp_zip, out_zip)
    except Exception:
        if os.path.exists(tmp_zip):
            os.remove(tmp_zip)
        raise
    return hashlib.sha256(open(out_zip, "rb").read()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", default=STOCK_DEFAULT)
    parser.add_argument("--out-so", default="/tmp/t2s_als_inspect/sensors.sensorhub.f1.so")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--replay-dir",
        default=os.environ.get("T2S_ALS_REPLAY_DIR", ""),
        help="Optional directory containing task-1258.log..task-1364.log for native ARM64 replay",
    )
    parser.add_argument("--build-preview-zip", action="store_true")
    parser.add_argument("--base-zip", default=BRIGHTNESS_PREVIEW_ZIP)
    parser.add_argument("--out-zip", default=OUT_PREVIEW_ZIP)
    args = parser.parse_args()

    info = patch_sensorhub(args.stock, args.out_so, args.verify)
    print(f"Patched sensors.sensorhub.so: {info}")

    if args.verify:
        conv_tasks = args.replay_dir
        if not conv_tasks or not os.path.isdir(conv_tasks):
            print("Skipping native ARM64 log replay: pass --replay-dir or set T2S_ALS_REPLAY_DIR")
        else:
            run_native_arm64_replay([
                ("P1_LIT_15LUX",   f"{conv_tasks}/task-1258.log"),
                ("P2_DARK_W",      f"{conv_tasks}/task-1271.log"),
                ("P3A_DARK_RGBW",  f"{conv_tasks}/task-1295.log"),
                ("P3B_BRIGHT_LED", f"{conv_tasks}/task-1308.log"),
                ("B2_7LUX",        f"{conv_tasks}/task-1364.log"),
            ])

    if args.build_preview_zip:
        nfc_jar = NFC_HAL_JAR if os.path.isfile(NFC_HAL_JAR) else None
        zsha = build_preview_zip(args.out_so, args.base_zip, args.out_zip, nfc_jar)
        print(f"Built preview ZIP (DEFAULT OFF, rollback untouched): {args.out_zip}")
        print(f"ZIP SHA-256: {zsha}")


if __name__ == "__main__":
    main()
