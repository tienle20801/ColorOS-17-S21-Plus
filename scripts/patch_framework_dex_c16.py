#!/usr/bin/env python3
from __future__ import annotations
"""
Surgical bytecode patcher for ColorOS 16 (OP64DDL1, Android 16 / SDK 36)
services.jar & oplus-services.jar for Samsung Galaxy S21+ (t2s).
Patches ONLY SYSTEMSERVERCLASSPATH JARs — NEVER BOOTCLASSPATH.
"""

import glob
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK_FW = os.path.join(REPO_ROOT, "downloads/coloros16/extracted_stock/system/framework")
OUT_FW = os.path.join(REPO_ROOT, "magisk-module-coloros16-s21plus-t2s/system/framework")


def find_sdk_tools():
    sdk = os.environ.get("ANDROID_HOME") or os.path.expanduser("~/Library/Android/sdk")
    bt_dirs = sorted(glob.glob(os.path.join(sdk, "build-tools/*")))
    if not bt_dirs:
        raise FileNotFoundError(f"No build-tools found under {sdk}")
    bt = bt_dirs[-1]
    plats = sorted(glob.glob(os.path.join(sdk, "platforms/android-*/android.jar")))
    if not plats:
        raise FileNotFoundError(f"No android.jar found under {sdk}/platforms")
    return {
        "zipalign": os.path.join(bt, "zipalign"),
        "dexdump": os.path.join(bt, "dexdump"),
        "d8": os.path.join(bt, "d8"),
        "android_jar": plats[-1],
    }


def find_java_env():
    env = os.environ.copy()
    java_home = env.get("JAVA_HOME") or "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"
    if os.path.isdir(java_home):
        env["JAVA_HOME"] = java_home
        javac = os.path.join(java_home, "bin", "javac")
        if os.access(javac, os.X_OK):
            return javac, env
    javac = shutil.which("javac") or ""
    assert javac, "javac not found; install OpenJDK 17+"
    return javac, env


def _read_uleb128(data: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return val, pos
        shift += 7


def _dex_string(dex: bytes, string_ids_off: int, idx: int) -> str:
    str_data_off = struct.unpack_from("<I", dex, string_ids_off + idx * 4)[0]
    byte_len, start = _read_uleb128(dex, str_data_off)
    raw = dex[start:start + byte_len]
    end = dex.find(b"\x00", start)
    if end != -1:
        raw = dex[start:end]
    return raw.decode("utf-8", errors="replace")


def find_dex_method_idx(dex: bytes, class_desc: str, method_name: str, ret_desc: str, param_descs: list[str]) -> int:
    string_ids_size, string_ids_off, _, type_ids_off, _, proto_ids_off = struct.unpack_from("<6I", dex, 56)
    _, _, method_ids_size, method_ids_off = struct.unpack_from("<4I", dex, 80)

    def type_str(tidx: int) -> str:
        sidx = struct.unpack_from("<I", dex, type_ids_off + tidx * 4)[0]
        return _dex_string(dex, string_ids_off, sidx)

    for midx in range(method_ids_size):
        cls_idx, proto_idx, name_idx = struct.unpack_from("<HHI", dex, method_ids_off + midx * 8)
        if _dex_string(dex, string_ids_off, name_idx) != method_name:
            continue
        if type_str(cls_idx) != class_desc:
            continue
        _, ret_idx, params_off = struct.unpack_from("<3I", dex, proto_ids_off + proto_idx * 12)
        if type_str(ret_idx) != ret_desc:
            continue
        if params_off == 0:
            p_types = []
        else:
            p_cnt = struct.unpack_from("<I", dex, params_off)[0]
            p_types = [type_str(struct.unpack_from("<H", dex, params_off + 4 + i * 2)[0]) for i in range(p_cnt)]
        if p_types == param_descs:
            return midx
    raise KeyError(f"Method not found in DEX: {class_desc}->{method_name}")


def fix_dex_headers(dex_bytes: bytearray) -> bytes:
    sha1 = hashlib.sha1(dex_bytes[32:]).digest()
    dex_bytes[12:32] = sha1
    chk = zlib.adler32(dex_bytes[12:]) & 0xFFFFFFFF
    struct.pack_into("<I", dex_bytes, 8, chk)
    return bytes(dex_bytes)


def replace_exact(buf: bytearray, offset: int, expected_hex: str, new_hex: str, label: str) -> None:
    exp = bytes.fromhex(expected_hex)
    rep = bytes.fromhex(new_hex)
    assert len(exp) == len(rep), f"{label}: length mismatch ({len(exp)} vs {len(rep)})"
    actual = bytes(buf[offset:offset + len(exp)])
    assert actual == exp, f"{label} @ 0x{offset:x}: expected {exp.hex()}, got {actual.hex()}"
    buf[offset:offset + len(rep)] = rep
    print(f"  [PATCHED] {label} @ 0x{offset:x} ({len(rep)} bytes)")


def overwrite_method_linear(buf: bytearray, offset: int, units: int, start_hex: str, end_hex: str, tail_hex: str, label: str) -> None:
    total_bytes = units * 2
    start_b = bytes.fromhex(start_hex)
    end_b = bytes.fromhex(end_hex)
    tail_b = bytes.fromhex(tail_hex)
    assert bytes(buf[offset:offset + len(start_b)]) == start_b, (
        f"{label} start @ 0x{offset:x}: expected {start_hex}, got {buf[offset:offset + len(start_b)].hex()}"
    )
    assert bytes(buf[offset + total_bytes - len(end_b):offset + total_bytes]) == end_b, (
        f"{label} end @ 0x{offset + total_bytes - len(end_b):x}: expected {end_hex}, got {buf[offset + total_bytes - len(end_b):offset + total_bytes].hex()}"
    )
    assert len(tail_b) <= total_bytes
    buf[offset:offset + total_bytes] = (b"\x00\x00" * ((total_bytes - len(tail_b)) // 2)) + tail_b
    print(f"  [PATCHED] {label} @ 0x{offset:x} ({total_bytes} bytes)")


def inject_face_preview_bridge(dex: bytes, d8: str, dexdump: str, android_jar: str) -> tuple[bytes, bytes | None]:
    bridge_src = os.path.join(REPO_ROOT, "tools/face_hal/bridge/com/t2s/face/PreviewBridge.java")
    stub_src = os.path.join(REPO_ROOT, "tools/face_hal/stubs/android/os/ServiceManager.java")
    assert os.path.isfile(bridge_src), f"Missing {bridge_src}"
    assert os.path.isfile(stub_src), f"Missing {stub_src}"

    javac, env = find_java_env()
    with tempfile.TemporaryDirectory() as tmp:
        stub_cls = os.path.join(tmp, "stub_cls")
        bridge_cls = os.path.join(tmp, "bridge_cls")
        d8_out = os.path.join(tmp, "d8_out")
        in_dex = os.path.join(tmp, "in.dex")
        pb_java = os.path.join(tmp, "PreviewBridge.java")
        os.makedirs(stub_cls)
        os.makedirs(bridge_cls)
        os.makedirs(d8_out)
        with open(in_dex, "wb") as f:
            f.write(dex)
        with open(bridge_src, "r", encoding="utf-8") as f:
            pb_src = f.read().replace(
                "package com.t2s.face;",
                "package com.android.server.biometrics.sensors.face.aidl;",
            )
        with open(pb_java, "w", encoding="utf-8") as f:
            f.write(pb_src)

        subprocess.check_call([javac, "--release", "11", "-cp", android_jar, "-d", stub_cls, stub_src], env=env)
        subprocess.check_call([javac, "--release", "11", "-cp", f"{android_jar}:{stub_cls}", "-d", bridge_cls, pb_java], env=env)
        bridge_class_file = os.path.join(bridge_cls, "com/android/server/biometrics/sensors/face/aidl/PreviewBridge.class")
        subprocess.check_call([d8, "--min-api", "35", "--lib", android_jar, "--output", d8_out, in_dex, bridge_class_file], env=env)

        merged_path = os.path.join(d8_out, "classes.dex")
        overflow_path = os.path.join(d8_out, "classes2.dex")
        assert os.path.isfile(merged_path), "Missing merged classes.dex from d8"
        assert not os.path.exists(os.path.join(d8_out, "classes3.dex")), "Unexpected classes3.dex split from d8"
        buf = bytearray(open(merged_path, "rb").read())
        overflow_dex = open(overflow_path, "rb").read() if os.path.isfile(overflow_path) else None

    send_mid = find_dex_method_idx(
        bytes(buf),
        "Lcom/android/server/biometrics/sensors/face/aidl/PreviewBridge;",
        "send",
        "V",
        ["Landroid/view/Surface;"],
    )

    with tempfile.NamedTemporaryFile(suffix=".dex", delete=False) as tf:
        tf.write(buf)
        tmp_dex = tf.name
    try:
        disasm = subprocess.check_output([dexdump, "-d", tmp_dex], text=True, errors="replace")
    finally:
        os.remove(tmp_dex)

    marker = "com.android.server.biometrics.sensors.face.aidl.FaceEnrollClient.obtainSurfaceHandlesIfNeeded:()V"
    idx = disasm.find(marker)
    assert idx != -1, f"Missing method in merged classes.dex: {marker}"
    bracket_end = disasm.rfind("]", 0, idx)
    bracket_start = disasm.rfind("[", 0, bracket_end)
    code_off = int(disasm[bracket_start + 1:bracket_end], 16)
    insns_off = code_off + 0x10

    iget_preview = bytes(buf[insns_off + 4:insns_off + 8])
    assert iget_preview[:2] == b"\x54\x31", f"Unexpected opcode at obtainSurfaceHandlesIfNeeded+0x02: {iget_preview.hex()}"

    patch_off = insns_off + 0x2C
    slog_block = bytes(buf[patch_off:patch_off + 10])
    assert slog_block[0:2] == b"\x1a\x01" and slog_block[4:6] == b"\x71\x20" and slog_block[8:10] == b"\x10\x00", (
        f"Unexpected Slog.v block at 0x{patch_off:x}: {slog_block.hex()}"
    )
    buf[patch_off:patch_off + 10] = iget_preview + struct.pack("<HHH", 0x1071, send_mid, 0x0001)
    print(f"  [PATCHED] FaceEnrollClient.obtainSurfaceHandlesIfNeeded -> PreviewBridge.send (method@0x{send_mid:04x}) @ 0x{patch_off:x}")
    return fix_dex_headers(buf), overflow_dex


def patch_services_classes(dex: bytes, d8: str, dexdump: str, android_jar: str) -> tuple[bytes, bytes | None]:
    buf = bytearray(dex)
    replace_exact(buf, 0x4224C6, "71307d463500", "000000000000", "ProcessList.startProcess skip addTaskTrackPid")
    replace_exact(buf, 0x56F178, "5430688138000800543068817210e1d50000281a", "0000" * 10, "FaceResetLockoutClient.startHalOperation bypass ColorOS ext")
    replace_exact(
        buf,
        0x571F64,
        "5493c0815296c28112271208160400007406ecd803000e00",
        "5491c081160200006e30e9d821030e000000000000000000",
        "HidlToAidlSessionAdapter.revokeChallenge -> onChallengeRevoked(0)",
    )
    patched = fix_dex_headers(buf)
    return inject_face_preview_bridge(patched, d8, dexdump, android_jar)


def patch_services_classes2(dex: bytes) -> bytes:
    buf = bytearray(dex)
    replace_exact(buf, 0x20D2DA, "12116e20813a1000", "12016e20813a1000", "LocalDisplayDevice.loadDisplayDeviceConfig forceSurfaceControl=false")
    replace_exact(buf, 0x313BC0, "7110ca7100000a0039001600", "7110ca7100000a0028160000", "LightsService$LightImpl.setBrightness -> AOSP brightnessFloatToInt")
    replace_exact(buf, 0x1FD1EC, "1602fa006e3010002803", "160250006e3010002803", "DisplayPowerController mColorFadeOnAnimator 250 -> 80ms")
    return fix_dex_headers(buf)


def patch_services_classes3(dex: bytes) -> bytes:
    buf = bytearray(dex)
    replace_exact(buf, 0x2ADB50, "160096001000", "160050001000", "TwoKeysCombinationRule.getKeyInterceptDelayMs 150 -> 80ms")
    replace_exact(buf, 0x2AE1AE, "16039600", "16035000", "KeyCombinationManager.getKeyInterceptTimeout cap 150 -> 80ms")
    replace_exact(buf, 0x2EBED8, "7100461400000a01", "1201000000000000", "ThermalManagerService.onTemperatureChanged getEngVersion -> 0")
    replace_exact(buf, 0x4C375A, "39021500", "28150000", "ATMS.showSystemReadyErrorDialogsIfNeeded skip build consistency popup")
    return fix_dex_headers(buf)


def patch_oplus_services_classes(dex: bytes) -> bytes:
    buf = bytearray(dex)
    overwrite_method_linear(buf, 0x1C97D8, 26, "52206006", "0e00", "0e00", "OplusBatteryService.getBroadcastDataFromHal -> return-void")
    overwrite_method_linear(buf, 0x1C67C8, 15, "5410a306", "12100f00", "12000f00", "OplusBatteryServiceFeature.ensureConnect -> false")
    replace_exact(buf, 0x1C32EC, "12f00f00", "12000f00", "IOplusBatteryServiceFeature.getPsyBatteryNotify -> 0")
    replace_exact(buf, 0x1C6F90, "1b00c90e01007120e60d010012f00f00", ("0000" * 6) + "12000f00", "OplusBatteryServiceFeature.getPsyBatteryNotify -> 0")
    replace_exact(buf, 0x239802, "71200a0910000c00", "1200000000000000", "OplusActivityManagerServiceEnhance.onTransact readUxTaskTrack -> null")
    replace_exact(buf, 0x23981A, "7130fc080202", "000000000000", "OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #1")
    replace_exact(buf, 0x23982A, "7130fc081002", "000000000000", "OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #2")
    overwrite_method_linear(buf, 0x450114, 146, "1a007062", "0e00", "0e00", "DeepThinkerDelegate$2.onNmeaMessage -> return-void")
    overwrite_method_linear(buf, 0x45075C, 192, "7110340d0c00", "0f06", "12f10f01", "DeepThinkerDelegate$InOutDoorImpl.getInOutDoorState -> -1")
    replace_exact(buf, 0x450E9C, "7010ea7400000e00", "0000000000000e00", "DeepThinkerDelegate.-$$Nest$mrequestLocationInfo -> return-void")
    return fix_dex_headers(buf)


def patch_oplus_services_classes2(dex: bytes) -> bytes:
    buf = bytearray(dex)
    replace_exact(buf, 0x2441B0, "541003166e108e2800000e00", ("0000" * 5) + "0e00", "PhoneWindowManagerExtImpl.clearHwShutdownDectect -> return-void")
    replace_exact(buf, 0x247334, "541003166e10912800000e00", ("0000" * 5) + "0e00", "PhoneWindowManagerExtImpl.startHwShutdownDectect -> return-void")
    replace_exact(buf, 0x246CB0, "160adc00", "160a0000", "PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage 220 -> 0ms")
    replace_exact(buf, 0x24F3BE, "62006e17", "62006d17", "StrategyShutdown.refreshShutdownStyle POWER_LONG -> POWER")
    replace_exact(buf, 0x2656A8, "7100590700000a02", "1202000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus isJankTaskTrackEnable -> false")
    replace_exact(buf, 0x2656C0, "71105b070100", "000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus skip write(false)")
    replace_exact(buf, 0x2656D0, "71105b070400", "000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus skip write(true)")
    overwrite_method_linear(buf, 0x2DD9B0, 37, "390203000e00", "0e00", "0e00", "TheiaUtil.notePowerkeyProcessStagePoint -> return-void")
    return fix_dex_headers(buf)


def verify_dex(dex_bytes: bytes, filters: list[str], name: str, dexdump: str) -> None:
    with tempfile.NamedTemporaryFile(suffix=".dex", delete=False) as tf:
        tf.write(dex_bytes)
        p = tf.name
    try:
        subprocess.check_call([dexdump, "-f", p], stdout=subprocess.DEVNULL)
        out = subprocess.check_output([dexdump, "-d", p], text=True, errors="replace")
        for pat in filters:
            assert pat in out, f"Missing method in {name} dexdump: {pat}"
        print(f"  [VERIFIED] {name}: dexdump -f + {len(filters)} method(s) OK")
    finally:
        os.remove(p)


def repack_jar(src_jar: str, out_jar: str, replacements: dict[str, bytes], zipalign: str) -> None:
    tmp_jar = out_jar + ".unaligned.jar"
    os.makedirs(os.path.dirname(out_jar), exist_ok=True)
    seen = set()
    with zipfile.ZipFile(src_jar, "r") as zin, zipfile.ZipFile(tmp_jar, "w") as zout:
        for zi in zin.infolist():
            seen.add(zi.filename)
            data = replacements[zi.filename] if zi.filename in replacements else zin.read(zi.filename)
            new_zi = zipfile.ZipInfo(zi.filename, date_time=zi.date_time)
            new_zi.compress_type = zipfile.ZIP_STORED if zi.filename in replacements else zi.compress_type
            new_zi.external_attr = zi.external_attr
            new_zi.create_system = zi.create_system
            zout.writestr(new_zi, data)
        for name, data in replacements.items():
            if name not in seen:
                new_zi = zipfile.ZipInfo(name)
                new_zi.compress_type = zipfile.ZIP_STORED
                zout.writestr(new_zi, data)
    subprocess.check_call([zipalign, "-f", "-p", "4", tmp_jar, out_jar])
    os.remove(tmp_jar)
    print(f"  [PACKED] {out_jar} ({os.path.getsize(out_jar):,} bytes)")


def main():
    tools = find_sdk_tools()
    print("Tools:", tools)

    src_services = os.path.join(STOCK_FW, "services.jar")
    out_services = os.path.join(OUT_FW, "services.jar")
    print("\n=== Patching services.jar (ColorOS 16) ===")
    with zipfile.ZipFile(src_services, "r") as zf:
        svc_c1 = zf.read("classes.dex")
        svc_c2 = zf.read("classes2.dex")
        svc_c3 = zf.read("classes3.dex")

    p_svc_c1, p_svc_c5 = patch_services_classes(svc_c1, tools["d8"], tools["dexdump"], tools["android_jar"])
    verify_dex(
        p_svc_c1,
        [
            "ProcessList.startProcess:(Lcom/android/server/am/HostingRecord;",
            "FaceResetLockoutClient.startHalOperation:()V",
            "HidlToAidlSessionAdapter.revokeChallenge:(J)V",
            "FaceEnrollClient.obtainSurfaceHandlesIfNeeded:()V",
            "PreviewBridge.send:(Landroid/view/Surface;)V",
        ],
        "services.jar/classes.dex",
        tools["dexdump"],
    )
    if p_svc_c5 is not None:
        verify_dex(p_svc_c5, [], "services.jar/classes5.dex", tools["dexdump"])

    p_svc_c2 = patch_services_classes2(svc_c2)
    verify_dex(
        p_svc_c2,
        [
            "LocalDisplayDevice.loadDisplayDeviceConfig:()V",
            "LightsService$LightImpl.setBrightness:(FI)V",
            "DisplayPowerController.initialize:(I)V",
        ],
        "services.jar/classes2.dex",
        tools["dexdump"],
    )

    p_svc_c3 = patch_services_classes3(svc_c3)
    verify_dex(
        p_svc_c3,
        [
            "KeyCombinationManager$TwoKeysCombinationRule.getKeyInterceptDelayMs:()J",
            "KeyCombinationManager.getKeyInterceptTimeout:(I)J",
            "ThermalManagerService.onTemperatureChanged:(Landroid/os/Temperature;Z)V",
            "ActivityTaskManagerService$LocalService.showSystemReadyErrorDialogsIfNeeded:()V",
        ],
        "services.jar/classes3.dex",
        tools["dexdump"],
    )
    svc_replacements = {"classes.dex": p_svc_c1, "classes2.dex": p_svc_c2, "classes3.dex": p_svc_c3}
    if p_svc_c5 is not None:
        svc_replacements["classes5.dex"] = p_svc_c5
    repack_jar(src_services, out_services, svc_replacements, tools["zipalign"])

    src_oplus = os.path.join(STOCK_FW, "oplus-services.jar")
    out_oplus = os.path.join(OUT_FW, "oplus-services.jar")
    print("\n=== Patching oplus-services.jar (ColorOS 16) ===")
    with zipfile.ZipFile(src_oplus, "r") as zf:
        op_c1 = zf.read("classes.dex")
        op_c2 = zf.read("classes2.dex")

    p_op_c1 = patch_oplus_services_classes(op_c1)
    verify_dex(
        p_op_c1,
        [
            "OplusBatteryService.getBroadcastDataFromHal:(J)V",
            "OplusBatteryServiceFeature.ensureConnect:()Z",
            "OplusBatteryServiceFeature.getPsyBatteryNotify:()I",
            "OplusActivityManagerServiceEnhance.onTransact:(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z",
            "DeepThinkerDelegate$2.onNmeaMessage:(Ljava/lang/String;J)V",
            "DeepThinkerDelegate$InOutDoorImpl.getInOutDoorState:(Ljava/lang/String;)I",
            "DeepThinkerDelegate.-$$Nest$mrequestLocationInfo:(Lcom/android/server/display/feature/ambience/events/delegate/DeepThinkerDelegate;)V",
        ],
        "oplus-services.jar/classes.dex",
        tools["dexdump"],
    )

    p_op_c2 = patch_oplus_services_classes2(op_c2)
    verify_dex(
        p_op_c2,
        [
            "PhoneWindowManagerExtImpl.clearHwShutdownDectect:()V",
            "PhoneWindowManagerExtImpl.startHwShutdownDectect:()V",
            "PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage:(JZI)V",
            "StrategyShutdown.refreshShutdownStyle:()V",
            "OplusPowerManagerServiceFeature.updateJankTrackStatus:(II)V",
            "TheiaUtil.notePowerkeyProcessStagePoint:(Ljava/lang/String;)V",
        ],
        "oplus-services.jar/classes2.dex",
        tools["dexdump"],
    )
    repack_jar(src_oplus, out_oplus, {"classes.dex": p_op_c1, "classes2.dex": p_op_c2}, tools["zipalign"])
    print("\nALL COLOROS 16 FULL-PARITY DEX PATCHES COMPLETED & VERIFIED.")


if __name__ == "__main__":
    main()
