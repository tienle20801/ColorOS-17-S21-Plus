#!/usr/bin/env python3
from __future__ import annotations
"""
Surgical bytecode patcher for ColorOS 17 (OP5E11L1-CinnamonBun, DEX v41 containers)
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
STOCK_FW = os.path.join(REPO_ROOT, "downloads/coloros17/extracted_stock/system/framework")
OUT_FW = os.path.join(REPO_ROOT, "magisk-module-coloros17-s21plus-t2s/system/framework")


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


def build_face_preview_classes2_dex(d8: str, android_jar: str) -> bytes:
    """Compile Obtained.PreviewBridge (Face preview Consumer + SettingsBackupAgent NCDFE BiFunction guard) into classes2.dex."""
    stub_src = os.path.join(REPO_ROOT, "tools/face_hal/stubs/android/os/ServiceManager.java")
    assert os.path.isfile(stub_src), f"Missing {stub_src}"

    pb_code = """package Obtained;

import android.os.IBinder;
import android.os.Parcel;
import android.os.ServiceManager;
import android.util.Log;
import android.view.Surface;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.function.BiFunction;
import java.util.function.Consumer;

public final class PreviewBridge_000000000000000000 implements Consumer<Object>, BiFunction<Object, Object, Object> {
    private static final String SETTINGS_PKG = "com.android.providers.settings";
    private static final String SETTINGS_AGENT_CLASS = "com.android.providers.settings.SettingsBackupAgent";
    private static final String FLAGS_CLASS_NAME = "android.security.Flags";
    private static final String FLAGS_DESCRIPTOR = "Landroid/security/Flags;";
    private static final String BACKUP_GUARD_TAG = "T2sBackupGuard";

    public PreviewBridge_000000000000000000() {}

    @Override
    public void accept(Object obj) {
        if (obj instanceof Surface) {
            send((Surface) obj);
        }
    }

    @Override
    public Object apply(Object task, Object errorObj) {
        if (!(errorObj instanceof NoClassDefFoundError)) {
            return errorObj;
        }
        NoClassDefFoundError err = (NoClassDefFoundError) errorObj;
        try {
            if (!isTargetSettingsFlagsError(task, err)) {
                return err;
            }
            clearPendingCall(task);
            Exception wrapped = new IllegalStateException(
                    "Contained SettingsBackupAgent missing android.security.Flags", err);
            reportDoBackupError(task, wrapped);
            Object agentEx = createPermanentAgentException(task, wrapped);
            if (agentEx instanceof Throwable) {
                Log.w(BACKUP_GUARD_TAG,
                        "Contained NoClassDefFoundError for " + SETTINGS_PKG
                                + " (missing " + FLAGS_CLASS_NAME + "); failing package permanently without crashing system_server");
                return agentEx;
            }
            return err;
        } catch (Throwable t) {
            Log.e(BACKUP_GUARD_TAG, "Guard failed unexpectedly; rethrowing original error", t);
            return err;
        }
    }

    private static boolean isTargetSettingsFlagsError(Object task, NoClassDefFoundError err) {
        String pkg = getCurrentPackageName(task);
        if (!SETTINGS_PKG.equals(pkg)) {
            return false;
        }
        if (!matchesMissingSecurityFlags(err)) {
            return false;
        }
        return hasSettingsBackupAgentFrame(err);
    }

    private static String getCurrentPackageName(Object task) {
        if (task == null) return null;
        try {
            Field fPkg = findField(task.getClass(), "mCurrentPackage");
            if (fPkg == null) return null;
            fPkg.setAccessible(true);
            Object pkgInfo = fPkg.get(task);
            if (pkgInfo == null) return null;
            Field fName = pkgInfo.getClass().getField("packageName");
            Object name = fName.get(pkgInfo);
            return (name instanceof String) ? (String) name : null;
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static boolean matchesMissingSecurityFlags(NoClassDefFoundError err) {
        String msg = err.getMessage();
        if (msg != null && containsExactToken(msg, FLAGS_DESCRIPTOR)) {
            return true;
        }
        Throwable cause = err.getCause();
        if (cause instanceof ClassNotFoundException) {
            String cmsg = cause.getMessage();
            if (FLAGS_CLASS_NAME.equals(cmsg)) {
                return true;
            }
        }
        return false;
    }

    private static boolean containsExactToken(String text, String token) {
        int idx = text.indexOf(token);
        while (idx >= 0) {
            int before = idx - 1;
            int after = idx + token.length();
            boolean leftOk = (before < 0) || !isDescriptorChar(text.charAt(before));
            boolean rightOk = (after >= text.length()) || !isDescriptorChar(text.charAt(after));
            if (leftOk && rightOk) {
                return true;
            }
            idx = text.indexOf(token, idx + 1);
        }
        return false;
    }

    private static boolean isDescriptorChar(char c) {
        return (c >= 'a' && c <= 'z')
                || (c >= 'A' && c <= 'Z')
                || (c >= '0' && c <= '9')
                || c == '_' || c == '$' || c == '/';
    }

    private static boolean hasSettingsBackupAgentFrame(Throwable err) {
        StackTraceElement[] frames = err.getStackTrace();
        if (frames == null) return false;
        for (int i = 0; i < frames.length; i++) {
            StackTraceElement f = frames[i];
            if (f != null && SETTINGS_AGENT_CLASS.equals(f.getClassName())) {
                return true;
            }
        }
        return false;
    }

    private static void clearPendingCall(Object task) {
        if (task == null) return;
        try {
            Field fPending = findField(task.getClass(), "mPendingCall");
            if (fPending != null) {
                fPending.setAccessible(true);
                fPending.set(task, null);
            }
        } catch (Throwable t) {
            Log.w(BACKUP_GUARD_TAG, "Failed to clear mPendingCall", t);
        }
    }

    private static void reportDoBackupError(Object task, Exception wrapped) {
        if (task == null) return;
        try {
            Method getRep = findMethod(task.getClass(), "getReporter");
            if (getRep == null) return;
            getRep.setAccessible(true);
            Object reporter = getRep.invoke(task);
            if (reporter == null) return;
            Method onErr = findMethod(
                    reporter.getClass(),
                    "onCallAgentDoBackupError",
                    String.class, boolean.class, Exception.class);
            if (onErr != null) {
                onErr.setAccessible(true);
                onErr.invoke(reporter, SETTINGS_PKG, Boolean.TRUE, wrapped);
            }
        } catch (Throwable t) {
            Log.w(BACKUP_GUARD_TAG, "Failed to invoke reporter.onCallAgentDoBackupError", t);
        }
    }

    private static Object createPermanentAgentException(Object task, Exception wrapped) throws Exception {
        ClassLoader cl = (task != null) ? task.getClass().getClassLoader() : PreviewBridge_000000000000000000.class.getClassLoader();
        Class<?> aeCls = Class.forName("com.android.server.backup.keyvalue.AgentException", false, cl);
        Method perm = aeCls.getDeclaredMethod("permanent", Exception.class);
        perm.setAccessible(true);
        return perm.invoke(null, wrapped);
    }

    private static Field findField(Class<?> cls, String name) {
        Class<?> c = cls;
        while (c != null) {
            try {
                return c.getDeclaredField(name);
            } catch (NoSuchFieldException ignored) {
                c = c.getSuperclass();
            }
        }
        return null;
    }

    private static Method findMethod(Class<?> cls, String name, Class<?>... params) {
        Class<?> c = cls;
        while (c != null) {
            try {
                return c.getDeclaredMethod(name, params);
            } catch (NoSuchMethodException ignored) {
                c = c.getSuperclass();
            }
        }
        return null;
    }

    public static void send(Surface surface) {
        if (surface == null) return;
        try {
            IBinder b = ServiceManager.getService("t2s.face.preview");
            if (b == null) return;
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInt(1);
                surface.writeToParcel(data, 0);
                b.transact(1, data, reply, 0);
                Log.i("T2sPreviewBridge", "Forwarded preview surface to t2s.face.preview");
            } finally {
                reply.recycle();
                data.recycle();
            }
        } catch (Throwable ignored) {
        }
    }

    public static void main(String[] args) throws Exception {
        Object o = Class.forName("Obtained.PreviewBridge_000000000000000000").newInstance();
        ((Consumer<Object>) o).accept(null);
        System.out.println("PreviewBridge OK");
    }
}
"""
    javac, env = find_java_env()
    with tempfile.TemporaryDirectory() as tmp:
        stub_cls = os.path.join(tmp, "stub_cls")
        bridge_cls = os.path.join(tmp, "bridge_cls")
        d8_out = os.path.join(tmp, "d8_out")
        pb_java = os.path.join(tmp, "PreviewBridge_000000000000000000.java")
        os.makedirs(stub_cls)
        os.makedirs(bridge_cls)
        os.makedirs(d8_out)
        with open(pb_java, "w", encoding="utf-8") as f:
            f.write(pb_code)

        subprocess.check_call([javac, "--release", "11", "-cp", android_jar, "-d", stub_cls, stub_src], env=env)
        subprocess.check_call([javac, "--release", "11", "-cp", f"{android_jar}:{stub_cls}", "-d", bridge_cls, pb_java], env=env)
        bridge_class_file = os.path.join(bridge_cls, "Obtained/PreviewBridge_000000000000000000.class")
        subprocess.check_call([d8, "--min-api", "35", "--lib", android_jar, "--output", d8_out, bridge_class_file], env=env)
        out_dex = os.path.join(d8_out, "classes.dex")
        assert os.path.isfile(out_dex), "Missing d8 classes.dex for Obtained.PreviewBridge"
        assert not os.path.exists(os.path.join(d8_out, "classes2.dex")), "Unexpected classes2.dex split"
        return open(out_dex, "rb").read()


def fix_dex_v41_headers(buf: bytearray) -> bytes:
    """Recompute per-sub-DEX SHA-1 and Adler32 checksums in a DEX v41 container."""
    off = 0
    count = 0
    while off < len(buf):
        magic = bytes(buf[off:off + 8])
        assert magic == b"dex\n041\x00", f"Expected DEX v41 magic at 0x{off:x}, got {magic!r}"
        fsz = struct.unpack_from("<I", buf, off + 32)[0]
        assert fsz > 120 and off + fsz <= len(buf), f"Invalid sub-DEX size {fsz} at 0x{off:x}"
        sha1 = hashlib.sha1(buf[off + 32:off + fsz]).digest()
        buf[off + 12:off + 32] = sha1
        chk = zlib.adler32(buf[off + 12:off + fsz]) & 0xFFFFFFFF
        struct.pack_into("<I", buf, off + 8, chk)
        off += fsz
        count += 1
    assert off == len(buf), f"Container trailing bytes: {off} != {len(buf)}"
    print(f"  [CHECKSUMS] Recomputed & verified {count} sub-DEXes in DEX v41 container")
    return bytes(buf)


def verify_v41_checksums(data: bytes, name: str) -> None:
    off = 0
    idx = 0
    while off < len(data):
        fsz = struct.unpack_from("<I", data, off + 32)[0]
        chk = struct.unpack_from("<I", data, off + 8)[0]
        sha = data[off + 12:off + 32]
        assert chk == (zlib.adler32(data[off + 12:off + fsz]) & 0xFFFFFFFF), f"{name}[{idx}] bad Adler32"
        assert sha == hashlib.sha1(data[off + 32:off + fsz]).digest(), f"{name}[{idx}] bad SHA-1"
        off += fsz
        idx += 1
    assert off == len(data)
    print(f"  [VERIFIED] {name}: all {idx} sub-DEX SHA-1 & Adler32 checksums OK")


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


def patch_services_dex(dex: bytes) -> bytes:
    buf = bytearray(dex)
    replace_exact(buf, 0x3E3E9A, "713024483500", "000000000000", "ProcessList.startProcess skip addTaskTrackPid")
    replace_exact(buf, 0x562B54, "5430c28e380008005430c28e72109fe40000281a", "0000" * 10, "FaceResetLockoutClient.startHalOperation bypass ColorOS ext")
    replace_exact(
        buf,
        0x565A42,
        "54931a8f52961c8f12271208160400007406ade703000e00",
        "54911a8f160200006e30aae721030e000000000000000000",
        "HidlToAidlSessionAdapter.revokeChallenge -> onChallengeRevoked(0)",
    )
    replace_exact(buf, 0x9E3768, "12116e20775b1000", "12016e20775b1000", "LocalDisplayDevice.loadDisplayDeviceConfig forceSurfaceControl=false")
    replace_exact(
        buf,
        0xAFA204,
        (
            "7110169500000a0039001600"
            "5490b83d71102a9500000c007110179500000c00"
            "5491ae3d5211230287a27240ad9410b21e090e00"
            "711076200a000a00"
            "d501ff00e0020110150300ffb632e0030108b63296040201"
        ),
        (
            # Keep mIsOplusLightsHalSupported call, then always branch to 005e
            "7110169500000a0028020000"
            # 005e: Samsung AIDL ILights raw 0..459 (alpha=0 unlocks HBM 256..459 -> 502..900 nits)
            "1204"          # 005e: const/4 v4, #0 (OFF=0; bit pattern == 0.0f)
            "2d000a04"      # 005f: cmpl-float v0, v10, v4
            "3d002100"      # 0061: if-lez v0, 0082 (v10 <= 0.0f or NaN -> keep v4=0)
            "14010080e543"  # 0063: const v1, #float 459.0 (0x43e58000)
            "a8000a01"      # 0066: mul-float v0, v10, v1
            "1502003f"      # 0068: const/high16 v2, #float 0.5 (0x3f000000)
            "a6000002"      # 006a: add-float v0, v0, v2
            "8704"          # 006c: float-to-int v4, v0
            "3c040300"      # 006d: if-gtz v4, 0070
            "1214"          # 006f: const/4 v4, #1 (tiny positive stays on at min HW level 1)
            "0000"          # 0070: nop
            "0000"          # 0071: nop (end try[2] boundary)
            "1302cb01"      # 0072: const/16 v2, #459 (start try[3] boundary)
            "37240300"      # 0074: if-le v4, v2, 0077 (end try[3] boundary)
            "0124"          # 0076: move v4, v2 (clamp <= 459 so alpha stays 0)
            "280b"          # 0077: goto 0082
            + ("0000" * 10) # 0078..0081: nops
        ),
        "LightsService$LightImpl.setBrightness -> Samsung raw 0..459 (alpha=0)",
    )
    replace_exact(buf, 0xA846FC, "160096001000", "160050001000", "TwoKeysCombinationRule.getKeyInterceptDelayMs 150 -> 80ms")
    replace_exact(buf, 0xA84D66, "16039600", "16035000", "KeyCombinationManager.getKeyInterceptTimeout cap 150 -> 80ms")
    replace_exact(buf, 0x1162164, "7100771200000a01", "1201000000000000", "ThermalManagerService.onTemperatureChanged getEngVersion -> 0")
    replace_exact(buf, 0x17F9628, "39021500", "28150000", "ATMS.showSystemReadyErrorDialogsIfNeeded skip build consistency popup")
    replace_exact(
        buf,
        0x561DFC,
        "54b0b08e6e20f5e3c0000c001f00d1206e206fe7d0002200992054b1ae8e54b2b08e6e20f5e3c2000c021f02d1206e1062e702000c02",
        "54b2b08e6e20f5e3c2000c021f02d120380257006e206fe7d2002200992054b1ae8e6e1062e702000c02" + ("0000" * 6),
        "FaceProvider.lambda$scheduleInternalCleanup$19 null-guard mFaceSensors.get(sensorId)",
    )
    replace_exact(
        buf,
        0x561D10,
        "54c0b08e6e20f5e3d0000c001f00d1206e206fe7e00054c0b08e6e20f5e3d0000c001f00d120",
        "54c0b08e6e20f5e3d0000c001f00d120380036006e206fe7e000" + ("0000" * 6),
        "FaceProvider.lambda$scheduleGetFeature$17 null-guard mFaceSensors.get(sensorId)",
    )
    replace_exact(
        buf,
        0x2246B6E,
        "294f627461696e65642068616e646c657320666f7220746865207072657669657720737572666163652e00",
        "29" + b"Obtained.PreviewBridge_000000000000000000\x00".hex(),
        "string@0x1e188 -> Obtained.PreviewBridge_000000000000000000",
    )
    replace_exact(
        buf,
        0x55ECAA,
        "54311f8e711060e401000c015b311d8e54311d8e7110f4e401000c015b311b8e1b0188e101007120794d1000",
        (
            "1b0188e10100"  # 0007: const-string/jumbo v1, "Obtained.PreviewBridge"
            "7110adfa0100"  # 000a: invoke-static {v1}, Class.forName(String)
            "0c01"          # 000d: move-result-object v1
            "0000"          # 000e: nop (align try start 0x000f)
            "6e10befa0100"  # 000f: invoke-virtual {v1}, Class.newInstance()
            "0c01"          # 0012: move-result-object v1
            "1f01af25"      # 0013: check-cast v1, Ljava/util/function/Consumer;
            "54321f8e"      # 0015: iget-object v2, v3, FaceEnrollClient.mPreviewSurface
            "7220d1fe2100"  # 0017: invoke-interface {v1, v2}, Consumer.accept(Object)
            "000000000000"  # 001a..001c: nops
        ),
        "FaceEnrollClient.obtainSurfaceHandlesIfNeeded -> Obtained.PreviewBridge.accept(mPreviewSurface)",
    )
    replace_exact(
        buf,
        0x52fcf8,
        (
            "2203fb247010a3fb03006e20aefb03000c031a042c946e20aefb43000c036e10b5fb03000c03"
            "703005fa21035ba114892201ab2454a22f89"
            "2203fb247010a3fb03006e20aefb03000c031a045a946e20aefb43000c036e10b5fb03000c03"
            "703005fa21035ba12289"
        ),
        (
            "1a042c94"          # 0016: const-string v4, ".data"
            "6e206dfb4000"      # 0018: invoke-virtual {v0, v4}, String.concat
            "0c03"              # 001b: move-result-object v3
            "703005fa21035ba114892201ab2454a22f89"
            "1a045a94"          # 0025: const-string v4, ".new"
            "6e206dfb4000"      # 0027: invoke-virtual {v0, v4}, String.concat
            "0c03"              # 002a: move-result-object v3
            "703005fa21035ba12289"
            "281a"              # 0030: goto 004a
            "0d02"              # 0031: move-exception v2
            "38018100"          # 0032: if-eqz v1, 00b3
            "1b0388e10100"      # 0034: const-string/jumbo v3, "Obtained.PreviewBridge_000000000000000000"
            "7110adfa0300"      # 0037: invoke-static {v3}, Class.forName(String)
            "0c03"              # 003a: move-result-object v3
            "6e10befa0300"      # 003b: invoke-virtual {v3}, Class.newInstance()
            "0c03"              # 003e: move-result-object v3
            "1f03ab25"          # 003f: check-cast v3, Ljava/util/function/BiFunction;
            "7230cefea302"      # 0041: invoke-interface {v3, v10, v2}, BiFunction.apply(this, err)
            "0c03"              # 0044: move-result-object v3
            "1f030125"          # 0045: check-cast v3, Ljava/lang/Throwable;
            "2703"              # 0047: throw v3
            "0d02"              # 0048: move-exception v2
            "286b"              # 0049: goto 00b4
        ),
        "KeyValueBackupTask.extractAgentData(2) String.concat + dual-typed NCDFE/Exception entry",
    )
    replace_exact(
        buf,
        0x52fe32,
        "0d02",
        "2702",
        "KeyValueBackupTask.extractAgentData(2) 0x00b3 -> throw v2 (non-agent NCDFE rethrow)",
    )
    replace_exact(
        buf,
        0x52fe64,
        "0101d649b3010000",
        "0102d64948e64931",
        "KeyValueBackupTask.extractAgentData(2) catch table -> [Exception->0x48, NoClassDefFoundError->0x31]",
    )
    return fix_dex_v41_headers(buf)


def patch_oplus_services_dex(dex: bytes) -> bytes:
    buf = bytearray(dex)
    overwrite_method_linear(buf, 0x156CBC, 26, "52206a06", "0e00", "0e00", "OplusBatteryService.getBroadcastDataFromHal -> return-void")
    overwrite_method_linear(buf, 0x153C0C, 15, "5410ad06", "12100f00", "12000f00", "OplusBatteryServiceFeature.ensureConnect -> false")
    replace_exact(buf, 0x1506C8, "12f00f00", "12000f00", "IOplusBatteryServiceFeature.getPsyBatteryNotify -> 0")
    replace_exact(buf, 0x1543FA, "1b00c7ef010071201a0e010012f00f00", ("0000" * 6) + "12000f00", "OplusBatteryServiceFeature.getPsyBatteryNotify -> 0")
    replace_exact(buf, 0x1CBE8A, "7120430910000c00", "1200000000000000", "OplusActivityManagerServiceEnhance.onTransact readUxTaskTrack -> null")
    replace_exact(buf, 0x1CBEA2, "713035090202", "000000000000", "OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #1")
    replace_exact(buf, 0x1CBEB2, "713035091002", "000000000000", "OplusActivityManagerServiceEnhance.onTransact skip addTaskTrackPid #2")
    overwrite_method_linear(buf, 0x3F3FF8, 146, "1a0014b5", "0e00", "0e00", "DeepThinkerDelegate$2.onNmeaMessage -> return-void")
    overwrite_method_linear(buf, 0x3F4790, 192, "7110660d0c00", "0f06", "12f10f01", "DeepThinkerDelegate$InOutDoorImpl.getInOutDoorState -> -1")
    replace_exact(buf, 0x3F4ED0, "7010207900000e00", "0000000000000e00", "DeepThinkerDelegate.-$$Nest$mrequestLocationInfo -> return-void")
    replace_exact(buf, 0xAFA1FC, "541096166e10512900000e00", ("0000" * 5) + "0e00", "PhoneWindowManagerExtImpl.clearHwShutdownDectect -> return-void")
    replace_exact(buf, 0xAFD39C, "541096166e10552900000e00", ("0000" * 5) + "0e00", "PhoneWindowManagerExtImpl.startHwShutdownDectect -> return-void")
    replace_exact(buf, 0xAFCD0E, "160adc00", "160a0000", "PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage 220 -> 0ms")
    replace_exact(buf, 0xB0674A, "62003c18", "62003b18", "StrategyShutdown.refreshShutdownStyle POWER_LONG -> POWER")
    replace_exact(buf, 0xB1D374, "7100670700000a02", "1202000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus isJankTaskTrackEnable -> false")
    replace_exact(buf, 0xB1D38C, "711069070100", "000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus skip write(false)")
    replace_exact(buf, 0xB1D39C, "711069070400", "000000000000", "OplusPowerManagerServiceFeature.updateJankTrackStatus skip write(true)")
    overwrite_method_linear(buf, 0xB98FFC, 38, "390203000e00", "0e00", "0e00", "TheiaUtil.notePowerkeyProcessStagePoint -> return-void")
    return fix_dex_v41_headers(buf)


def verify_dex(dex_bytes: bytes, filters: list[str], name: str, dexdump: str, is_v41: bool = True) -> None:
    if is_v41:
        verify_v41_checksums(dex_bytes, name)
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
                new_zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                new_zi.compress_type = zipfile.ZIP_STORED
                zout.writestr(new_zi, data)
    subprocess.check_call([zipalign, "-f", "-p", "4", tmp_jar, out_jar])
    os.remove(tmp_jar)
    print(f"  [PACKED] {out_jar} ({os.path.getsize(out_jar):,} bytes)")


def main():
    tools = find_sdk_tools()
    print("Tools:", tools)

    print("\n=== Patching services.jar (ColorOS 17 DEX v41) ===")
    src_svc = os.path.join(STOCK_FW, "services.jar")
    out_svc = os.path.join(OUT_FW, "services.jar")
    with zipfile.ZipFile(src_svc, "r") as zf:
        svc_c1 = zf.read("classes.dex")
    p_svc_c1 = patch_services_dex(svc_c1)
    p_svc_c2 = build_face_preview_classes2_dex(tools["d8"], tools["android_jar"])
    verify_dex(
        p_svc_c1,
        [
            "ProcessList.startProcess:(Lcom/android/server/am/HostingRecord;",
            "FaceResetLockoutClient.startHalOperation:()V",
            "HidlToAidlSessionAdapter.revokeChallenge:(J)V",
            "LocalDisplayDevice.loadDisplayDeviceConfig:()V",
            "LightsService$LightImpl.setBrightness:(FI)V",
            "TwoKeysCombinationRule.getKeyInterceptDelayMs:()J",
            "KeyCombinationManager.getKeyInterceptTimeout:(I)J",
            "ThermalManagerService.onTemperatureChanged:(Landroid/os/Temperature;Z)V",
            "ActivityTaskManagerService$LocalService.showSystemReadyErrorDialogsIfNeeded:()V",
            "FaceProvider.lambda$scheduleInternalCleanup$19:(IIZLcom/android/server/biometrics/sensors/ClientMonitorCallback;)V",
            "FaceProvider.lambda$scheduleGetFeature$17:(IILandroid/os/IBinder;Lcom/android/server/biometrics/sensors/ClientMonitorCallbackConverter;I)V",
            "FaceEnrollClient.obtainSurfaceHandlesIfNeeded:()V",
            "KeyValueBackupTask.extractAgentData:(Landroid/content/pm/PackageInfo;Landroid/app/IBackupAgent;)V",
        ],
        "services.jar/classes.dex",
        tools["dexdump"],
    )
    verify_dex(
        p_svc_c2,
        [
            "Obtained.PreviewBridge_000000000000000000.accept:(Ljava/lang/Object;)V",
            "Obtained.PreviewBridge_000000000000000000.apply:(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;",
            "Obtained.PreviewBridge_000000000000000000.send:(Landroid/view/Surface;)V",
        ],
        "services.jar/classes2.dex",
        tools["dexdump"],
        is_v41=False,
    )
    repack_jar(src_svc, out_svc, {"classes.dex": p_svc_c1, "classes2.dex": p_svc_c2}, tools["zipalign"])

    print("\n=== Patching oplus-services.jar (ColorOS 17 DEX v41) ===")
    src_op = os.path.join(STOCK_FW, "oplus-services.jar")
    out_op = os.path.join(OUT_FW, "oplus-services.jar")
    with zipfile.ZipFile(src_op, "r") as zf:
        op_c1 = zf.read("classes.dex")
    p_op_c1 = patch_oplus_services_dex(op_c1)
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
            "PhoneWindowManagerExtImpl.clearHwShutdownDectect:()V",
            "PhoneWindowManagerExtImpl.startHwShutdownDectect:()V",
            "PhoneWindowManagerExtImpl.sendGoToSleepDelayMessage:(JZI)V",
            "StrategyShutdown.refreshShutdownStyle:()V",
            "OplusPowerManagerServiceFeature.updateJankTrackStatus:(II)V",
            "TheiaUtil.notePowerkeyProcessStagePoint:(Ljava/lang/String;)V",
        ],
        "oplus-services.jar/classes.dex",
        tools["dexdump"],
    )
    repack_jar(src_op, out_op, {"classes.dex": p_op_c1}, tools["zipalign"])
    print("\nALL COLOROS 17 DEX V41 PATCHES COMPLETED & VERIFIED.")


if __name__ == "__main__":
    main()
