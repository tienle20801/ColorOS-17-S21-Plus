#!/usr/bin/env python3
"""Surgical bytecode patcher for ColorOS 15 S21+ (t2s) services.jar & oplus-services.jar."""

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MODULE_FW = os.path.join(
    REPO_ROOT, "magisk-module-coloros-s21plus-t2s", "system", "framework"
)


def find_sdk_tools() -> tuple[str, str, str, str]:
    """Locate zipalign, dexdump, d8, and android.jar from Android SDK."""
    sdk = os.environ.get("ANDROID_HOME") or os.path.expanduser("~/Library/Android/sdk")
    bt_root = os.path.join(sdk, "build-tools")
    candidates: list[str] = []
    preferred = os.path.join(bt_root, "35.0.0")
    if os.path.isdir(preferred):
        candidates.append(preferred)
    if os.path.isdir(bt_root):
        versions = sorted(
            (
                os.path.join(bt_root, d)
                for d in os.listdir(bt_root)
                if os.path.isdir(os.path.join(bt_root, d))
            ),
            key=lambda p: [int(x) if x.isdigit() else 0 for x in os.path.basename(p).split(".")],
            reverse=True,
        )
        candidates.extend(v for v in versions if v not in candidates)

    plat_root = os.path.join(sdk, "platforms")
    android_jar = ""
    if os.path.isdir(plat_root):
        plats = sorted(
            (
                os.path.join(plat_root, d, "android.jar")
                for d in os.listdir(plat_root)
                if os.path.isfile(os.path.join(plat_root, d, "android.jar"))
            ),
            reverse=True,
        )
        if plats:
            android_jar = plats[0]

    for bt_dir in candidates:
        zipalign = os.path.join(bt_dir, "zipalign")
        dexdump = os.path.join(bt_dir, "dexdump")
        d8 = os.path.join(bt_dir, "d8")
        if os.access(zipalign, os.X_OK) and os.access(dexdump, os.X_OK) and os.access(d8, os.X_OK):
            assert android_jar, f"android.jar not found under {plat_root}"
            return zipalign, dexdump, d8, android_jar
    raise FileNotFoundError(f"zipalign/dexdump/d8 not found under {bt_root}")


def find_java_env() -> tuple[str, dict[str, str]]:
    """Locate javac and environment with JAVA_HOME configured."""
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
    raw = dex[start : start + byte_len]
    end = dex.find(b"\x00", start)
    if end != -1:
        raw = dex[start:end]
    return raw.decode("utf-8", errors="replace")


def find_dex_method_idx(
    dex: bytes, class_desc: str, method_name: str, ret_desc: str, param_descs: list[str]
) -> int:
    """Locate exact method_ids index inside a DEX file."""
    string_ids_size, string_ids_off, type_ids_size, type_ids_off, proto_ids_size, proto_ids_off = (
        struct.unpack_from("<6I", dex, 56)
    )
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
            p_types: list[str] = []
        else:
            p_cnt = struct.unpack_from("<I", dex, params_off)[0]
            p_types = [
                type_str(struct.unpack_from("<H", dex, params_off + 4 + i * 2)[0])
                for i in range(p_cnt)
            ]
        if p_types == param_descs:
            return midx
    raise KeyError(f"Method not found in DEX: {class_desc}->{method_name}")


def inject_face_preview_bridge(dex: bytes, d8: str, dexdump: str, android_jar: str) -> bytes:
    """Merge PreviewBridge into services.jar/classes.dex and forward FaceEnrollClient.mPreviewSurface."""
    bridge_src = os.path.join(REPO_ROOT, "tools", "face_hal", "bridge", "com", "t2s", "face", "PreviewBridge.java")
    stub_src = os.path.join(REPO_ROOT, "tools", "face_hal", "stubs", "android", "os", "ServiceManager.java")
    assert os.path.isfile(bridge_src), f"Missing {bridge_src}"
    assert os.path.isfile(stub_src), f"Missing {stub_src}"

    javac, env = find_java_env()
    with tempfile.TemporaryDirectory() as tmp:
        stub_cls = os.path.join(tmp, "stub_cls")
        bridge_cls = os.path.join(tmp, "bridge_cls")
        d8_out = os.path.join(tmp, "d8_out")
        in_dex = os.path.join(tmp, "in.dex")
        os.makedirs(stub_cls)
        os.makedirs(bridge_cls)
        os.makedirs(d8_out)
        with open(in_dex, "wb") as f:
            f.write(dex)

        subprocess.check_call([javac, "--release", "11", "-cp", android_jar, "-d", stub_cls, stub_src], env=env)
        subprocess.check_call(
            [javac, "--release", "11", "-cp", f"{android_jar}:{stub_cls}", "-d", bridge_cls, bridge_src],
            env=env,
        )
        bridge_class_file = os.path.join(bridge_cls, "com", "t2s", "face", "PreviewBridge.class")
        subprocess.check_call(
            [d8, "--min-api", "35", "--lib", android_jar, "--output", d8_out, in_dex, bridge_class_file],
            env=env,
        )
        merged_path = os.path.join(d8_out, "classes.dex")
        assert os.path.isfile(merged_path) and not os.path.exists(os.path.join(d8_out, "classes2.dex")), (
            "Unexpected d8 multidex split when merging PreviewBridge"
        )
        with open(merged_path, "rb") as f:
            buf = bytearray(f.read())

    send_mid = find_dex_method_idx(
        bytes(buf),
        "Lcom/t2s/face/PreviewBridge;",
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
    code_off = int(disasm[bracket_start + 1 : bracket_end], 16)
    insns_off = code_off + 0x10

    # At insn 0x02 (byte +4): `5431 <field_lo><field_hi>` loads v1 = this.mPreviewSurface
    iget_preview = bytes(buf[insns_off + 4 : insns_off + 8])
    assert iget_preview[:2] == b"\x54\x31", f"Unexpected opcode at obtainSurfaceHandlesIfNeeded+0x02: {iget_preview.hex()}"

    # At insn 0x16 (byte +0x2c): replace 10-byte `const-string v1 + Slog.v(v0, v1)` with `iget v1 + PreviewBridge.send(v1)`
    patch_off = insns_off + 0x2C
    slog_block = bytes(buf[patch_off : patch_off + 10])
    assert slog_block[0:2] == b"\x1a\x01" and slog_block[4:6] == b"\x71\x20" and slog_block[8:10] == b"\x10\x00", (
        f"Unexpected Slog.v block at 0x{patch_off:x}: {slog_block.hex()}"
    )
    replacement = iget_preview + struct.pack("<HHH", 0x1071, send_mid, 0x0001)
    buf[patch_off : patch_off + 10] = replacement
    print(
        f"Patched services.jar/classes.dex: FaceEnrollClient.obtainSurfaceHandlesIfNeeded -> "
        f"PreviewBridge.send (method@0x{send_mid:04x}) @ 0x{patch_off:x} (10 bytes)"
    )
    return fix_dex_headers(buf)


def fix_dex_headers(dex_bytes: bytearray) -> bytes:
    """Recompute DEX SHA-1 signature (bytes 12..32) and Adler32 checksum (bytes 8..12)."""
    sha1 = hashlib.sha1(dex_bytes[32:]).digest()
    dex_bytes[12:32] = sha1
    chk = zlib.adler32(dex_bytes[12:]) & 0xFFFFFFFF
    struct.pack_into("<I", dex_bytes, 8, chk)
    return bytes(dex_bytes)


def replace_exact(buf: bytearray, offset: int, expected_hex: str, new_hex: str, label: str) -> None:
    """Patch exact instruction bytes after asserting stock byte equality."""
    exp = bytes.fromhex(expected_hex)
    rep = bytes.fromhex(new_hex)
    assert len(exp) == len(rep), f"{label}: length mismatch ({len(exp)} vs {len(rep)})"
    actual = bytes(buf[offset : offset + len(exp)])
    assert actual == exp, f"{label} @ 0x{offset:x}: expected {exp.hex()}, got {actual.hex()}"
    buf[offset : offset + len(rep)] = rep
    print(f"Patched {label} @ 0x{offset:x} ({len(rep)} bytes)")


def patch_services_classes(dex: bytes) -> bytes:
    """Patch services.jar/classes.dex: skip PerformanceManager HAL lookup and ColorOS FaceResetLockoutClient ext bypass."""
    buf = bytearray(dex)
    replace_exact(
        buf,
        0x3F029E,
        "7130bf3b0904",
        "000000000000",
        "services.jar/classes.dex: ProcessList.startProcess skip PerformanceManager.addTaskTrackPid",
    )
    replace_exact(
        buf,
        0x52708C,
        "5430487438000800543048747210c6c20000281a",
        "0000" * 10,
        "services.jar/classes.dex: FaceResetLockoutClient.startHalOperation bypass ColorOS ext",
    )
    replace_exact(
        buf,
        0x529E68,
        "5493a2745296a47412271208160400007406cbc503000e00",
        "5491a274160200006e30c8c521030e000000000000000000",
        "services.jar/classes.dex: HidlToAidlSessionAdapter.revokeChallenge emit onChallengeRevoked instead of onError when in-use",
    )
    return fix_dex_headers(buf)


def patch_services_classes2(dex: bytes) -> bytes:
    """Patch display/brightness/ColorFade timings in services.jar/classes2.dex."""
    buf = bytearray(dex)

    # 1) LocalDisplayAdapter$LocalDisplayDevice.loadDisplayDeviceConfig:()V
    # Disable ColorOS hardcoded setForceSurfaceControl(true) on Exynos HWC.
    replace_exact(
        buf,
        0x1AA288,
        "1212",
        "1202",
        "services.jar/classes2.dex: loadDisplayDeviceConfig forceSurfaceControl=false",
    )

    # 2) LightsService$LightImpl.setBrightness:(FI)V (0x29c608, insns @ 0x29c618)
    # Replace (int) brightness truncation (which drops [0.0..1.0] floats to 0!)
    # with BrightnessSynchronizer.brightnessFloatToInt(brightness) (method@1af7 -> 0..255),
    # while keeping exact LOW_PERSISTENCE early return & try/catch bounds (0x0023..0x0062 -> 0x0060).
    orig_set_brightness_tail = (
        "33052b00"  # 0021: if-ne v5, v0, 004c
        "1a004085" "22015121" "701099f50100" "1b02815e0100"
        "6e20a5f52100" "0c01" "54323f24" "5222ce02"
        "6e20a0f52100" "0c01" "1a02953c" "6e20a5f52100"
        "0c01" "6e209ff54100" "0c01" "6e10b6f50100"
        "0c01" "71203f181000" "1e03" "0e00"  # ..004b
        "54304824" "7110495c0000" "0c00" "7110395c0000"
        "0c00" "54313f24" "5211ce02"
        "8742"  # 005a: float-to-int v2, v4
        "7240fb5b1052" "1e03" "0e00"  # ..005f
    )
    new_set_brightness_tail = (
        "33050400"  # 0021: if-ne v5, v0, 0025
        "1e03"      # 0023: monitor-exit v3
        "0e00"      # 0024: return-void
        + ("0000" * 30) +  # 0025..0042: nop (reachable linear flow inside try block)
        "7110f71a0400"  # 0043: invoke-static {v4}, BrightnessSynchronizer;.brightnessFloatToInt:(F)I
        "0a02"          # 0046: move-result v2 (0..255; 8191 manual max = 128 on ColorOS curve)
        "b022"          # 0047: add-int/2addr v2, v2 (scale 0..255 -> 0..510 so 8191 -> 256 = ~502 nits)
        "1300cb01"      # 0048: const/16 v0, #459 (t2s /sys/class/backlight/panel/max_brightness)
        "37020300"      # 004a: if-le v2, v0, 004d (+0003)
        "0102"          # 004c: move v2, v0 (clamp v2 = 459)
        "54304824"      # 004d..005f: existing onSetLight(...) call + monitor-exit + return-void
        "7110495c0000"
        "0c00"
        "7110395c0000"
        "0c00"
        "54313f24"
        "5211ce02"
        "7240fb5b1052"
        "1e03"
        "0e00"
    )
    replace_exact(
        buf,
        0x29C65A,
        orig_set_brightness_tail,
        new_set_brightness_tail,
        "services.jar/classes2.dex: LightImpl.setBrightness -> BrightnessSynchronizer",
    )

    # 3) DisplayPowerController.initialize: shorten ColorFade ON (250->80 ms) & OFF (100->50 ms).
    replace_exact(
        buf,
        0x19BD28,
        "1603fa00",
        "16035000",
        "services.jar/classes2.dex: DisplayPowerController mColorFadeOnAnimator 250 -> 80ms",
    )
    replace_exact(
        buf,
        0x19BD62,
        "16016400",
        "16013200",
        "services.jar/classes2.dex: DisplayPowerController mColorFadeOffAnimator 100 -> 50ms",
    )

    return fix_dex_headers(buf)


def patch_services_classes3(dex: bytes) -> bytes:
    """Patch KeyCombinationManager intercept hold timings in services.jar/classes3.dex."""
    buf = bytearray(dex)

    # 1) KeyCombinationManager$TwoKeysCombinationRule.getKeyInterceptDelayMs:()J (150 -> 80 ms)
    replace_exact(
        buf,
        0x17E9CC,
        "16009600",
        "16005000",
        "services.jar/classes3.dex: TwoKeysCombinationRule.getKeyInterceptDelayMs 150 -> 80ms",
    )

    # 2) KeyCombinationManager.getKeyInterceptTimeout:(I)J cap (150 -> 80 ms)
    replace_exact(
        buf,
        0x17EF62,
        "16039600",
        "16035000",
        "services.jar/classes3.dex: KeyCombinationManager.getKeyInterceptTimeout cap 150 -> 80ms",
    )

    # 3) ThermalManagerService.onTemperatureChanged: skip missing ProjectManager.getEngVersion() NPE spam (default 0)
    replace_exact(
        buf,
        0x1B6FE0,
        "71005c0f00000a01",
        "1201000000000000",
        "services.jar/classes3.dex: ThermalManagerService.onTemperatureChanged ProjectManager.getEngVersion -> 0",
    )

    # 4) ActivityTaskManagerService$LocalService.showSystemReadyErrorDialogsIfNeeded:
    #    Suppress GSI "Vendor interface is incompatible / Build fingerprint is not consistent" popup on boot.
    replace_exact(
        buf,
        0x3809A2,
        "39021500",
        "28150000",
        "services.jar/classes3.dex: ActivityTaskManagerService$LocalService skip Build.isBuildConsistent warning dialog",
    )

    return fix_dex_headers(buf)


def patch_oplus_services_classes(dex: bytes) -> bytes:
    """Patch DeepThinker, ShutdownStyle, and Power key latency in oplus-services.jar/classes.dex."""
    buf = bytearray(dex)

    # Disable DeepThinker NMEA $GPGSV listener & feature parser causing NumberFormatException system_server crashes.
    # Overwrite full method insns cleanly (no orphan mid-instruction bytes left for ART verifier).
    # 1) DeepThinkerDelegate$2.onNmeaMessage:(Ljava/lang/String;J)V -> 146 code units (catches: none)
    on_nmea_start = 0x469770
    on_nmea_units = 146
    assert buf[on_nmea_start : on_nmea_start + 4] == bytes.fromhex("1a009b64")
    assert buf[on_nmea_start + (on_nmea_units - 1) * 2 : on_nmea_start + on_nmea_units * 2] == bytes.fromhex("0e00")
    buf[on_nmea_start : on_nmea_start + on_nmea_units * 2] = (b"\x00\x00" * (on_nmea_units - 1)) + bytes.fromhex("0e00")
    print(f"Patched oplus-services.jar/classes.dex: DeepThinkerDelegate$2.onNmeaMessage return-void @ 0x{on_nmea_start:x} ({on_nmea_units * 2} bytes)")

    # 2) DeepThinkerDelegate$InOutDoorImpl.getInOutDoorState:(Ljava/lang/String;)I -> 192 code units (catches: none)
    indoor_start = 0x469DB0
    indoor_units = 192
    assert buf[indoor_start : indoor_start + 6] == bytes.fromhex("7110610e0c00")
    assert buf[indoor_start + (indoor_units - 1) * 2 : indoor_start + indoor_units * 2] == bytes.fromhex("0f06")
    buf[indoor_start : indoor_start + indoor_units * 2] = (b"\x00\x00" * (indoor_units - 2)) + bytes.fromhex("12f10f01")
    print(f"Patched oplus-services.jar/classes.dex: InOutDoorImpl.getInOutDoorState return -1 @ 0x{indoor_start:x} ({indoor_units * 2} bytes)")

    # 3) DeepThinkerDelegate.-$$Nest$mrequestLocationInfo:(DeepThinkerDelegate)V -> 4 code units (catches: none)
    replace_exact(
        buf,
        0x46A4F0,
        "7010047400000e00",
        "0000000000000e00",
        "oplus-services.jar/classes.dex: DeepThinkerDelegate.-$$Nest$mrequestLocationInfo return-void",
    )

    # 4) StrategyShutdown.refreshShutdownStyle:()V (0x76844c, insn 0047 @ 0x7684ea)
    # Switch POWER_LONG (field@ab61) -> POWER (field@ab60) so normal long-press (~500ms) opens Power Menu.
    replace_exact(
        buf,
        0x7684EA,
        "620061ab",
        "620060ab",
        "oplus-services.jar/classes.dex: StrategyShutdown.refreshShutdownStyle POWER_LONG -> POWER",
    )

    # 5) PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage: remove hardcoded 220ms sleep delay
    replace_exact(
        buf,
        0x76070C,
        "1602dc00",
        "16020000",
        "oplus-services.jar/classes.dex: sendGoToSleepDelayMessage 220 -> 0ms",
    )

    # 6) PhoneWindowManagerExtImpl.clearHwShutdownDectect:()V -> nop*5 + return-void
    # Eliminates blocking sys.oplus.sqlctrl_hwsd IPC & PerformanceManager.writeTmemorySwitch(5) exception on power release.
    replace_exact(
        buf,
        0x75DDBC,
        "541005aa6e1035e100000e00",
        "000000000000000000000e00",
        "oplus-services.jar/classes.dex: clearHwShutdownDectect -> return-void",
    )

    # 7) PhoneWindowManagerExtImpl.startHwShutdownDectect:()V -> nop*5 + return-void
    # Eliminates 4 OPPO-only hardware shutdown timers armed on every power key down.
    replace_exact(
        buf,
        0x760D3C,
        "541005aa6e1038e100000e00",
        "000000000000000000000e00",
        "oplus-services.jar/classes.dex: startHwShutdownDectect -> return-void",
    )

    # 8) OplusPowerManagerServiceFeature.updateJankTrackStatus: skip PerformanceManager HAL calls (keep TsaBpfManager)
    replace_exact(
        buf,
        0x77DCB4,
        "7100c60900000a02",
        "1202000000000000",
        "oplus-services.jar/classes.dex: OplusPowerManagerServiceFeature.updateJankTrackStatus isJankTaskTrackEnable -> false",
    )
    replace_exact(
        buf,
        0x77DCCC,
        "7110d4090100",
        "000000000000",
        "oplus-services.jar/classes.dex: OplusPowerManagerServiceFeature.updateJankTrackStatus skip writeJankTaskTrackEnable(false)",
    )
    replace_exact(
        buf,
        0x77DCDC,
        "7110d4090400",
        "000000000000",
        "oplus-services.jar/classes.dex: OplusPowerManagerServiceFeature.updateJankTrackStatus skip writeJankTaskTrackEnable(true)",
    )

    # 9) OplusActivityManagerServiceEnhance.onTransact: skip PerformanceManager HAL calls (readUxTaskTrack/addTaskTrackPid)
    replace_exact(
        buf,
        0x2427CE,
        "7120ca0920000c00",
        "1200000000000000",
        "oplus-services.jar/classes.dex: OplusActivityManagerServiceEnhance.onTransact readUxTaskTrack -> null",
    )
    replace_exact(
        buf,
        0x2427E6,
        "7130bb090101",
        "000000000000",
        "oplus-services.jar/classes.dex: OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #1",
    )
    replace_exact(
        buf,
        0x2427F6,
        "7130bb092001",
        "000000000000",
        "oplus-services.jar/classes.dex: OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #2",
    )

    # 10) OplusBatteryService.getBroadcastDataFromHal:()V -> return-void
    # Prevents missing ICharger HAL from overwriting mBatteryNotifyCode/mUsbStatus with -1
    # (notifyCode=-1 sets bits 0x2 and 0x20, causing SystemUI OplusAddBatteryStatus to report mCharging=false).
    replace_exact(
        buf,
        0x1DBDFC,
        "1a000000",
        "0e000000",
        "oplus-services.jar/classes.dex: OplusBatteryService.getBroadcastDataFromHal -> return-void",
    )

    # 11) OplusBatteryServiceFeature.ensureConnect:()Z -> return false
    replace_exact(
        buf,
        0x1D8F04,
        "54100f0739000b0070108e14010054100f073900040012000f0012100f00",
        ("0000" * 13) + "12000f00",
        "oplus-services.jar/classes.dex: OplusBatteryServiceFeature.ensureConnect -> false",
    )

    # 12) OplusBatteryServiceFeature.getPsyBatteryNotify:()I -> silent return 0
    replace_exact(
        buf,
        0x1D9624,
        "1b00851b01007120170f010012f00f00",
        ("0000" * 6) + "12000f00",
        "oplus-services.jar/classes.dex: OplusBatteryServiceFeature.getPsyBatteryNotify -> 0",
    )

    # 13) OplusSmartBrightnessController.init (0x45bcb8):
    # On Exynos t2s, /proc/devinfo/lcd does not exist so getDeviceManufactureByIO returns "unknown",
    # skipping model.setAnimDuration(new AnimationDuration(...)) and leaving mAnimDuration == null.
    # Replace the two Slog list-size debug logs + loadDisplayBrightnessConfig(0) at 0x45c0c8..0x45c13e
    # with loadDisplayBrightnessConfig(0) + guarded AnimationDuration initialization when mNewAnimation=true.
    orig_sbc_init_log = (
        "2206042370101af906001a08f3f06e2025f986000c0654081c506e102efa08000a086e2020f986000c066e1032f906000c067120170f6900"
        "2206042370101af906001a08f6f06e2025f986000c06540824506e102efa08000a086e2020f986000c066e1032f906000c067120170f6900"
        "702095713000"
    )
    new_sbc_init_anim = (
        "702095713000"  # loadDisplayBrightnessConfig(v3)
        "55069e50"      # iget-boolean v6, v0, mNewAnimation
        "38061400"      # if-eqz v6, +0x14
        "54062350"      # iget-object v6, v0, mBrightnessModel
        "38061000"      # if-eqz v6, +0x10
        "54684f48"      # iget-object v8, v6, mAnimDuration
        "39080c00"      # if-nez v8, +0x0c
        "220cc60e"      # new-instance v12, AnimationDuration
        "540d2d50"      # iget-object v13, v0, mContext
        "7040e062dc60"  # AnimationDuration.<init>(v12, v13, v0, v6)
        "6e201868c600"  # v6.setAnimDuration(v12)
        + ("0000" * 34)
    )
    replace_exact(
        buf,
        0x45C0C8,
        orig_sbc_init_log,
        new_sbc_init_anim,
        "oplus-services.jar/classes.dex: OplusSmartBrightnessController.init attach AnimationDuration on t2s",
    )

    return fix_dex_headers(buf)


def patch_oplus_services_classes2(dex: bytes) -> bytes:
    """Stub TheiaUtil.notePowerkeyProcessStagePoint in oplus-services.jar/classes2.dex."""
    buf = bytearray(dex)
    # 36 code units, catches: none -> linear nop*35 + return-void
    stage_start = 0x16B9C8
    stage_units = 36
    assert buf[stage_start : stage_start + 6] == bytes.fromhex("390203000e00")
    assert buf[stage_start + (stage_units - 1) * 2 : stage_start + stage_units * 2] == bytes.fromhex("0e00")
    buf[stage_start : stage_start + stage_units * 2] = (b"\x00\x00" * (stage_units - 1)) + bytes.fromhex("0e00")
    print(f"Patched oplus-services.jar/classes2.dex: TheiaUtil.notePowerkeyProcessStagePoint return-void @ 0x{stage_start:x} ({stage_units * 2} bytes)")
    return fix_dex_headers(buf)


def repack_jar(src_jar: str, out_jar: str, replacements: dict[str, bytes], zipalign: str) -> None:
    """Repackage JAR storing modified DEX entries uncompressed and zipaligning 4-byte aligned."""
    tmp_jar = out_jar + ".unaligned.jar"
    with zipfile.ZipFile(src_jar, "r") as zin, zipfile.ZipFile(tmp_jar, "w") as zout:
        for zi in zin.infolist():
            data = replacements[zi.filename] if zi.filename in replacements else zin.read(zi.filename)
            new_zi = zipfile.ZipInfo(zi.filename, date_time=zi.date_time)
            new_zi.compress_type = zipfile.ZIP_STORED if zi.filename in replacements else zi.compress_type
            new_zi.external_attr = zi.external_attr
            new_zi.create_system = zi.create_system
            zout.writestr(new_zi, data)
    subprocess.check_call([zipalign, "-f", "-p", "4", tmp_jar, out_jar])
    os.remove(tmp_jar)
    print(f"Wrote aligned JAR: {out_jar} ({os.path.getsize(out_jar)} bytes)")


def verify_dex(dex_bytes: bytes, filters: list[str], name: str, dexdump: str, show_disasm: bool = True) -> None:
    """Validate DEX checksums/headers via dexdump -f and verify patched method disassembly."""
    with tempfile.NamedTemporaryFile(suffix=".dex", delete=False) as tf:
        tf.write(dex_bytes)
        p = tf.name
    try:
        subprocess.check_call([dexdump, "-f", p], stdout=subprocess.DEVNULL)
        if not show_disasm:
            print(f"Verified DEX headers: {name}")
            return
        out = subprocess.check_output([dexdump, "-d", p], text=True, errors="replace")
        print(f"=== {name} dexdump verification ===")
        for pat in filters:
            idx = out.find(pat)
            assert idx != -1, f"Missing method in dexdump: {pat}"
            snippet = out[max(0, idx - 60) : idx + 1500]
            print(snippet[:1100])
            print("---")
    finally:
        os.remove(p)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src-dir", default="/tmp/s21_diag", help="Directory containing stock services.jar & oplus-services.jar")
    parser.add_argument("--out-dir", default="/tmp/s21_diag/patched", help="Output directory for patched JARs")
    parser.add_argument(
        "--install-module",
        nargs="?",
        const=DEFAULT_MODULE_FW,
        default=None,
        help="Copy patched JARs into Magisk module system/framework dir",
    )
    parser.add_argument("--no-verify", action="store_true", help="Skip dexdump -d snippet check (still runs dexdump -f)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    zipalign, dexdump, d8, android_jar = find_sdk_tools()
    os.makedirs(args.out_dir, exist_ok=True)
    show_disasm = not args.no_verify

    src_services = os.path.join(args.src_dir, "services.jar")
    src_oplus = os.path.join(args.src_dir, "oplus-services.jar")
    out_services = os.path.join(args.out_dir, "services.jar")
    out_oplus = os.path.join(args.out_dir, "oplus-services.jar")

    with zipfile.ZipFile(src_services, "r") as zf:
        svc_c1 = zf.read("classes.dex")
        svc_c2 = zf.read("classes2.dex")
        svc_c3 = zf.read("classes3.dex")

    patched_svc_c1 = patch_services_classes(svc_c1)
    patched_svc_c1 = inject_face_preview_bridge(patched_svc_c1, d8, dexdump, android_jar)
    verify_dex(
        patched_svc_c1,
        [
            "ProcessList.startProcess:(Lcom/android/server/am/HostingRecord;",
            "FaceResetLockoutClient.startHalOperation:()V",
            "HidlToAidlSessionAdapter.revokeChallenge:(J)V",
            "FaceEnrollClient.obtainSurfaceHandlesIfNeeded:()V",
            "PreviewBridge.send:(Landroid/view/Surface;)V",
        ],
        "services.jar/classes.dex",
        dexdump,
        show_disasm=show_disasm,
    )

    patched_svc_c2 = patch_services_classes2(svc_c2)
    verify_dex(
        patched_svc_c2,
        [
            "LocalDisplayDevice.loadDisplayDeviceConfig:()V",
            "DisplayPowerController.initialize:(I)V",
            "LightsService$LightImpl.setBrightness:(FI)V",
        ],
        "services.jar/classes2.dex",
        dexdump,
        show_disasm=show_disasm,
    )

    patched_svc_c3 = patch_services_classes3(svc_c3)
    verify_dex(
        patched_svc_c3,
        [
            "KeyCombinationManager$TwoKeysCombinationRule.getKeyInterceptDelayMs:()J",
            "KeyCombinationManager.getKeyInterceptTimeout:(I)J",
            "ThermalManagerService.onTemperatureChanged:(Landroid/os/Temperature;Z)V",
            "ActivityTaskManagerService$LocalService.showSystemReadyErrorDialogsIfNeeded:()V",
        ],
        "services.jar/classes3.dex",
        dexdump,
        show_disasm=show_disasm,
    )

    repack_jar(
        src_services,
        out_services,
        {"classes.dex": patched_svc_c1, "classes2.dex": patched_svc_c2, "classes3.dex": patched_svc_c3},
        zipalign,
    )

    with zipfile.ZipFile(src_oplus, "r") as zf:
        op_c1 = zf.read("classes.dex")
        op_c2 = zf.read("classes2.dex")
    patched_op_c1 = patch_oplus_services_classes(op_c1)
    verify_dex(
        patched_op_c1,
        [
            "DeepThinkerDelegate$2.onNmeaMessage:(Ljava/lang/String;J)V",
            "DeepThinkerDelegate$InOutDoorImpl.getInOutDoorState:(Ljava/lang/String;)I",
            "DeepThinkerDelegate.-$$Nest$mrequestLocationInfo:(Lcom/android/server/display/ambience/events/delegate/DeepThinkerDelegate;)V",
            "PhoneWindowManagerExtImpl.clearHwShutdownDectect:()V",
            "PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage:(JZI)V",
            "PhoneWindowManagerExtImpl.startHwShutdownDectect:()V",
            "StrategyShutdown.refreshShutdownStyle:()V",
            "OplusPowerManagerServiceFeature.updateJankTrackStatus:(II)V",
            "OplusActivityManagerServiceEnhance.onTransact:(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z",
            "OplusBatteryService.getBroadcastDataFromHal:()V",
            "OplusBatteryServiceFeature.ensureConnect:()Z",
            "OplusBatteryServiceFeature.getPsyBatteryNotify:()I",
            "OplusSmartBrightnessController.init:(",
        ],
        "oplus-services.jar/classes.dex",
        dexdump,
        show_disasm=show_disasm,
    )
    patched_op_c2 = patch_oplus_services_classes2(op_c2)
    verify_dex(
        patched_op_c2,
        ["TheiaUtil.notePowerkeyProcessStagePoint:(Ljava/lang/String;)V"],
        "oplus-services.jar/classes2.dex",
        dexdump,
        show_disasm=show_disasm,
    )
    repack_jar(
        src_oplus,
        out_oplus,
        {"classes.dex": patched_op_c1, "classes2.dex": patched_op_c2},
        zipalign,
    )

    if args.install_module:
        os.makedirs(args.install_module, exist_ok=True)
        for fn, src in [("services.jar", out_services), ("oplus-services.jar", out_oplus)]:
            dst = os.path.join(args.install_module, fn)
            shutil.copy2(src, dst)
            print(f"Installed -> {dst}")


if __name__ == "__main__":
    main()
