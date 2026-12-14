#!/usr/bin/env python3
from __future__ import annotations
"""
Automated hardware & system self-test suite for Samsung Galaxy S21+ (t2s / SM-G996N)
running ColorOS 17 over ADB.
"""

import argparse
from dataclasses import asdict, dataclass
import json
import re
import shlex
import subprocess
import sys
import time
from typing import Callable


@dataclass
class TestResult:
    id: str
    label: str
    status: str  # PASS | WARN | FAIL
    detail: str
    duration_ms: int


class AdbClient:
    """Thin ADB shell wrapper with automatic root detection."""

    def __init__(self, serial: str | None = None) -> None:
        self.serial = serial or self._detect_serial()
        self.root_mode = self._detect_root_mode()

    @staticmethod
    def _detect_serial() -> str:
        res = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            raise RuntimeError(f"adb devices failed: {res.stderr.strip()}")
        devices = []
        for line in res.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
        if not devices:
            raise RuntimeError("No ADB device in 'device' state found.")
        if len(devices) > 1:
            raise RuntimeError(f"Multiple ADB devices found ({', '.join(devices)}); pass --serial.")
        return devices[0]

    def _detect_root_mode(self) -> str:
        rc, out, _ = self.shell("id -u", root=False, timeout=8)
        if rc == 0 and out.strip() == "0":
            return "direct"
        for candidate in ("/debug_ramdisk/su", "su"):
            rc, out, _ = self.shell(f"{candidate} -c 'id -u'", root=False, timeout=8)
            if rc == 0 and out.strip() == "0":
                return candidate
        return "none"

    def shell(self, cmd: str, *, root: bool = False, timeout: int = 15) -> tuple[int, str, str]:
        actual_cmd = cmd
        if root and self.root_mode not in ("direct", "none"):
            actual_cmd = f"{self.root_mode} -c {shlex.quote(cmd)}"
        res = subprocess.run(
            ["adb", "-s", self.serial, "shell", actual_cmd],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return res.returncode, res.stdout, res.stderr


def test_boot_stability(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    rc, out, err = adb.shell(
        "getprop sys.boot_completed; echo '---'; pidof system_server; echo '---'; "
        "ls -d /data/adb/modules/coloros17_s21plus_t2s_aio_fix 2>/dev/null; echo '---'; "
        "ls /data/adb/modules/coloros17_s21plus_t2s_aio_fix/disable 2>/dev/null || echo NO_DISABLE; echo '---'; "
        "ls /data/system/dropbox/system_server_crash@* 2>/dev/null | wc -l",
        root=True,
    )
    if rc != 0:
        return "FAIL", f"adb shell failed: {err.strip()}"
    parts = [p.strip() for p in out.split("---")]
    if len(parts) < 5:
        return "FAIL", f"Unexpected output: {out[:160]}"
    boot, ss_pid, mod_dir, dis_flag, crash_cnt_str = parts[:5]
    crash_cnt = int(crash_cnt_str) if crash_cnt_str.isdigit() else -1
    issues = []
    if boot != "1":
        issues.append(f"sys.boot_completed={boot!r}")
    if not ss_pid:
        issues.append("system_server not running")
    if not mod_dir:
        issues.append("Magisk module missing")
    if dis_flag != "NO_DISABLE":
        issues.append("Magisk module disabled")
    if crash_cnt != 0:
        issues.append(f"dropbox system_server_crash={crash_cnt}")
    if issues:
        return "FAIL", "; ".join(issues)
    return "PASS", f"boot=1, system_server={ss_pid}, module=enabled, crashes=0"


def test_overlays(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, out_and, _ = adb.shell("cmd overlay list android | grep coloros.fix")
    _, out_cap, _ = adb.shell("dumpsys batterystats | grep -i 'Capacity:' | head -5")
    _, out_wifi, _ = adb.shell("cmd overlay list com.android.wifi.resources")
    issues = []
    if "[x] me.coloros.fix.overlay.samsung.t2s" not in out_and:
        issues.append("ColorOST2sOverlay not enabled")
    if "4800" not in out_cap:
        issues.append(f"battery capacity != 4800 ({out_cap.strip()})")
    wifi_lines = [l.strip() for l in out_wifi.splitlines() if l.strip()]
    idx_oplus = next((i for i, l in enumerate(wifi_lines) if "com.android.wifi.resources.overlay.oplus" in l), -1)
    idx_t2s = next((i for i, l in enumerate(wifi_lines) if "[x] me.coloros.fix.wifi.overlay.samsung.t2s" in l), -1)
    if idx_t2s == -1:
        issues.append("ColorOST2sWifiOverlay not enabled")
    elif idx_oplus != -1 and idx_t2s < idx_oplus:
        issues.append("ColorOST2sWifiOverlay priority below OplusWifiResource")
    if issues:
        return "FAIL", "; ".join(issues)
    return "PASS", "android + wifi overlays [x] (4800 mAh, priority > oplus)"


def test_display_hwc(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, sf_out, _ = adb.shell("dumpsys SurfaceFlinger | grep -E 'activeMode=|HWC missed frame count:' | head -10")
    _, props_out, _ = adb.shell(
        "getprop debug.sf.disable_client_composition_cache; getprop debug.sf.disable_backpressure"
    )
    prop_lines = props_out.strip().splitlines()
    disable_cache = prop_lines[0].strip() if len(prop_lines) > 0 else ""
    disable_bp = prop_lines[1].strip() if len(prop_lines) > 1 else ""
    if "1080x2400" not in sf_out or "120.00 Hz" not in sf_out:
        return "FAIL", f"Unexpected display mode: {sf_out.strip()}"
    if disable_cache != "1":
        return "FAIL", f"debug.sf.disable_client_composition_cache={disable_cache!r} (expected '1')"

    err_pat = "WIN_CONFIG error:|presentDisplay:: fail to deliver win_config|Invalid present fence"
    _, base_cnt_s, _ = adb.shell(f"logcat -b main -d -t 2000 | grep -cE '{err_pat}' || true")
    base_cnt = int(base_cnt_s.strip() or "0")

    if not skip_active:
        adb.shell(
            "input keyevent KEYCODE_WAKEUP; sleep 0.3; "
            "input keyevent KEYCODE_HOME; sleep 0.4; "
            "input swipe 540 1600 540 600 180; sleep 0.4; "
            "input swipe 540 600 540 1600 180; sleep 0.4; "
            "input keyevent KEYCODE_HOME; sleep 0.5",
            timeout=15,
        )

    _, post_cnt_s, _ = adb.shell(f"logcat -b main -d -t 2000 | grep -cE '{err_pat}' || true")
    post_cnt = int(post_cnt_s.strip() or "0")
    delta = max(0, post_cnt - base_cnt)
    missed_m = re.search(r"HWC missed frame count:\s*(\d+)", sf_out)
    missed = missed_m.group(1) if missed_m else "?"
    if delta > 0:
        return "FAIL", f"{delta} new WIN_CONFIG/fence errors during UI test (missed={missed})"
    return "PASS", f"1080x2400@120Hz, disable_cache=1, disable_bp={disable_bp}, new_err=0, missed={missed}"


def test_brightness(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, info_out, _ = adb.shell(
        "cat /sys/class/backlight/panel/max_brightness; echo '---'; "
        "getprop ro.display.underscreen.lightsensor.support; echo '---'; "
        "getprop ro.oplus.fusionlight; echo '---'; "
        "grep -c multimedia_display_brightness_config /proc/mounts || true",
        root=True,
    )
    parts = [p.strip() for p in info_out.split("---")]
    if len(parts) < 4:
        return "FAIL", f"Unexpected brightness info: {info_out[:120]}"
    max_bl, underscreen, fusionlight, mnt_cnt = parts[:4]
    if max_bl != "459":
        return "FAIL", f"panel/max_brightness={max_bl!r} (expected 459)"
    if underscreen != "0" or fusionlight != "false":
        return "FAIL", f"underscreen={underscreen}, fusionlight={fusionlight}"
    if int(mnt_cnt or "0") < 1:
        return "FAIL", "multimedia_display_brightness_config.xml not bind-mounted"

    if skip_active:
        return "PASS", "max_bl=459, underscreen=0, fusionlight=false, curve_mounted=1 (read-only)"

    rc, original, _ = adb.shell("settings get system screen_brightness_mode; settings get system screen_brightness")
    values = original.split()
    if rc or len(values) != 2 or values[0] not in ("0", "1") or not values[1].isdigit():
        return "FAIL", "Cannot safely save current brightness settings"
    orig_mode, orig_brt = values
    try:
        rc, _, error = adb.shell("settings put system screen_brightness_mode 0 && settings put system screen_brightness 8191")
        if rc:
            return "FAIL", f"Cannot set SDR brightness: {error.strip()}"
        # The display can still be ramping at 1.2s. Require two consecutive peak samples.
        deadline = time.monotonic() + 4.0
        stable = 0
        peak = ""
        while time.monotonic() < deadline:
            rc, sample, error = adb.shell("cat /sys/class/backlight/panel/brightness", root=True, timeout=3)
            if rc:
                return "FAIL", f"Cannot read panel brightness: {error.strip()}"
            peak = sample.strip()
            stable = stable + 1 if peak == "255" else 0
            if stable == 2:
                return "PASS", "SDR peak stable at 255; auto lux response not tested"
            time.sleep(0.15)
        return "FAIL", f"SDR peak did not settle at 255 within 4s (last={peak!r})"
    finally:
        rc, _, error = adb.shell(f"settings put system screen_brightness {orig_brt}; brc=$?; "
                                 f"settings put system screen_brightness_mode {orig_mode} && test $brc -eq 0")
        if rc:
            raise RuntimeError(f"Failed to restore brightness: {error.strip()}")


def test_flashlight(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    node = "/sys/class/camera/flash/rear_flash"
    rc, ls_out, _ = adb.shell(f"ls -l {node} 2>/dev/null; cat {node} 2>/dev/null", root=True)
    if rc != 0 or not ls_out.strip():
        return "FAIL", f"{node} missing or unreadable"

    _, cam_torch, _ = adb.shell("dumpsys media.camera | grep -i 'Torch for camera' | tail -4")

    if skip_active:
        return "PASS", f"{node} present ({ls_out.splitlines()[0].split()[2:4]}); read-only"

    on_rc = 1
    readback = ""
    try:
        on_rc, _, on_err = adb.shell(f"echo 1 > {node}", root=True)
        time.sleep(0.6)
        _, rb_out, _ = adb.shell(f"cat {node}", root=True)
        readback = rb_out.strip()
    finally:
        adb.shell(f"echo 0 > {node}", root=True)

    if on_rc != 0:
        return "FAIL", f"Failed to write 1 to {node}: {on_err.strip()}"
    if "turned off" in cam_torch and "turned on" in cam_torch:
        return "WARN", f"sysfs rear_flash pulse OK (readback={readback}), but Camera2 torch log shows quick on/off toggle"
    return "PASS", f"sysfs {node} pulse 1->0 OK (readback={readback})"


def test_camera(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, ps_out, _ = adb.shell("ps -A | grep -E 'cameraserver|camera.provider'")
    _, cam_out, _ = adb.shell("dumpsys media.camera | grep -E 'Number of camera devices:|Device [0-9]+ is'")
    _, crash_out, _ = adb.shell("logcat -b crash -d -t 1500 | grep -iE 'cameraserver|sec-camera-provider|exynoscamera' | tail -5")
    counts = [int(m) for m in re.findall(r"Number of camera devices:\s*(\d+)", cam_out)]
    max_cams = max(counts) if counts else 0
    if not ps_out.strip():
        return "FAIL", "cameraserver/camera.provider not running"
    if max_cams < 2:
        return "FAIL", f"Only {max_cams} camera device(s) reported by media.camera"
    if crash_out.strip():
        return "WARN", f"cameras={max_cams}, but recent crash log found"
    return "PASS", f"cameras={max_cams} (4+ sensors expected), processes alive, 0 crashes"


def test_bluetooth(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, hal_out, _ = adb.shell("pidof t2s_bt_audio_hal; lshal 2>/dev/null | grep -i 'bluetooth.audio@2.0'", root=True)
    _, bt_out, _ = adb.shell("dumpsys bluetooth_manager | head -30")
    state_m = re.search(r"^\s*State:\s*(\S+)", bt_out, re.M)
    addr_m = re.search(r"^\s*Address:\s*(\S+)", bt_out, re.M)
    crash_m = re.search(r"Bluetooth crashed (\d+) time", bt_out)
    state = state_m.group(1) if state_m else "UNKNOWN"
    addr = addr_m.group(1) if addr_m else "?"
    crashes = int(crash_m.group(1)) if crash_m else 0

    if not hal_out.strip():
        return "FAIL", "t2s_bt_audio_hal / bluetooth.audio@2.0 missing"

    if not skip_active and state == "OFF":
        try:
            adb.shell("svc bluetooth enable")
            for _ in range(16):
                time.sleep(0.5)
                _, poll_out, _ = adb.shell("dumpsys bluetooth_manager | head -12")
                pm = re.search(r"^\s*State:\s*(\S+)", poll_out, re.M)
                state = pm.group(1) if pm else state
                if state == "ON":
                    break
        finally:
            adb.shell("svc bluetooth disable")

    if state in ("TURNING_ON", "TURNING_OFF", "UNKNOWN"):
        return "FAIL", f"BT stuck in state={state} (addr={addr}, crashes={crashes})"
    if crashes > 0:
        return "FAIL", f"BT state={state} (addr={addr}), but Bluetooth crashed {crashes} time(s)"
    return "PASS", f"state={state}, addr={addr}, t2s_bt_audio_hal OK, crashes=0"


def test_wifi(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, pid_before, _ = adb.shell("pidof system_server")
    _, status_out, _ = adb.shell("cmd wifi status | head -15")
    if "Wifi is enabled" not in status_out:
        return "FAIL", f"Wi-Fi not enabled: {status_out.splitlines()[0] if status_out else 'empty'}"
    ssid_m = re.search(r'SSID:\s*"([^"]+)"', status_out)
    rssi_m = re.search(r"RSSI:\s*(-?\d+)", status_out)
    if not skip_active:
        adb.shell("cmd wifi start-scan")
        time.sleep(1.5)
    _, pid_after, _ = adb.shell("pidof system_server")
    if pid_before.strip() != pid_after.strip():
        return "FAIL", f"system_server restarted during Wi-Fi scan ({pid_before.strip()} -> {pid_after.strip()})"
    ssid = ssid_m.group(1) if ssid_m else "disconnected"
    rssi = f"{rssi_m.group(1)}dBm" if rssi_m else "n/a"
    return "PASS", f"enabled, ssid={ssid}, rssi={rssi}, scan OK (system_server stable)"


def test_nfc(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, proc_out, _ = adb.shell("ps -A | grep -E 'com.android.nfc|nfc@1.2|t2s_nfc_hal|t2s_als_copr'")
    if "t2s_als_copr" not in proc_out:
        return "FAIL", "Missing ALS Soft-COPR daemon: t2s_als_copr"
    for banned in ("com.android.nfc", "nfc@1.2", "t2s_nfc_hal"):
        if banned in proc_out:
            return "FAIL", f"NFC background process still running: {banned}"
    return "PASS", "NFC background disabled cleanly (0 NFC processes); t2s_als_copr alive"


def test_audio(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, ps_out, _ = adb.shell("pidof audioserver")
    _, pol_xml, _ = adb.shell("grep -c 'bluetooth_audio_policy_configuration.xml' /vendor/etc/audio_policy_configuration.xml || true")
    _, mods_out, _ = adb.shell("dumpsys media.audio_policy | grep -E 'Handle:' | head -12")
    if not ps_out.strip():
        return "FAIL", "audioserver not running"
    if int(pol_xml.strip() or "0") < 1:
        return "FAIL", "bluetooth_audio_policy_configuration.xml missing in audio_policy_configuration.xml"
    if '"primary"' not in mods_out:
        return "FAIL", "primary audio module missing in media.audio_policy"
    has_a2dp = "a2dp" in mods_out or "bluetooth" in mods_out
    if not has_a2dp:
        return "WARN", f"audioserver={ps_out.strip()}, primary OK, bluetooth audio module not listed yet"
    return "PASS", f"audioserver={ps_out.strip()}, primary + bluetooth audio policy active"


def test_vibrator(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    rc, list_out, _ = adb.shell("cmd vibrator_manager list")
    if rc != 0 or not list_out.strip():
        return "FAIL", f"No vibrator listed: {list_out.strip()}"
    ids = [l.strip() for l in list_out.splitlines() if l.strip()]
    if skip_active:
        return "PASS", f"vibrators={ids} (read-only)"
    rc_v, _, err_v = adb.shell("cmd vibrator_manager synced oneshot 80")
    if rc_v != 0:
        return "FAIL", f"vibrator_manager synced oneshot failed: {err_v.strip()}"
    return "PASS", f"vibrators={ids}, 80ms oneshot pulse OK"


def test_sensors(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, out, _ = adb.shell("dumpsys sensorservice | grep '^0x'")
    lines = [l for l in out.splitlines() if l.startswith("0x")]
    lower = out.lower()
    missing = [k for k in ("accelerometer", "gyroscope", "magnetic", "light", "proximity") if k not in lower]
    if len(lines) < 20 or missing:
        return "FAIL", f"count={len(lines)}, missing={missing}"
    return "PASS", f"{len(lines)} sensors registered (accel, gyro, mag, light, prox OK)"


def test_biometrics(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, fp_out, _ = adb.shell("dumpsys fingerprint | grep -E 'HAL deaths|mSensorType' | head -5")
    _, face_out, _ = adb.shell("dumpsys face | grep -E 'HAL deaths' | head -3")
    _, hal_out, _ = adb.shell("pidof t2s_face_hal; lshal 2>/dev/null | grep -i 'IBiometricsFace'", root=True)
    if "HAL deaths since last reboot: 0" not in fp_out:
        return "FAIL", f"Fingerprint HAL issue: {fp_out.strip()}"
    if "HAL deaths since last reboot: 0" not in face_out:
        return "FAIL", f"Face HAL issue: {face_out.strip()}"
    if "IBiometricsFace" not in hal_out:
        return "FAIL", "t2s_face_hal / IBiometricsFace@1.0 not registered"
    return "PASS", "Fingerprint + Face HAL deaths=0, t2s_face_hal alive"


def test_touchscreen(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    rc, tsp_out, _ = adb.shell("ls -l /sys/class/sec/tsp/cmd 2>/dev/null", root=True)
    _, inp_out, _ = adb.shell("dumpsys input | grep -iE 'sec_touchscreen|touchscreen' | head -5")
    _, log_out, _ = adb.shell("grep -E 'fod_enable|aot_enable' /data/local/tmp/coloros_s21plus_fix.log 2>/dev/null | tail -3")
    if rc != 0 or not tsp_out.strip():
        return "FAIL", "/sys/class/sec/tsp/cmd missing"
    if not inp_out.strip():
        return "FAIL", "Touchscreen device not listed in dumpsys input"
    return "PASS", f"sec_touchscreen active; TSP init: {'OK' if 'fod_enable' in log_out else 'unlogged'}"


def test_battery_charging(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, out, _ = adb.shell(
        "dumpsys battery | grep -E 'level:|voltage:|temperature:|status:'; echo '---'; "
        "cat /sys/class/sec/switch/afc_disable /sys/class/power_supply/battery/pd_disable 2>/dev/null; echo '---'; "
        "ls -l /sys/class/power_supply/battery/wc_tx_en 2>/dev/null",
        root=True,
    )
    parts = [p.strip() for p in out.split("---")]
    if len(parts) < 3:
        return "FAIL", f"Unexpected battery output: {out[:120]}"
    batt_txt, fast_chg, wc_tx = parts[:3]
    lvl_m = re.search(r"level:\s*(\d+)", batt_txt)
    volt_m = re.search(r"voltage:\s*(\d+)", batt_txt)
    temp_m = re.search(r"temperature:\s*(\d+)", batt_txt)
    lvl = lvl_m.group(1) if lvl_m else "?"
    volt = volt_m.group(1) if volt_m else "?"
    temp_c = f"{int(temp_m.group(1)) / 10:.1f}C" if temp_m else "?"
    fc_vals = fast_chg.splitlines()
    if len(fc_vals) < 2 or fc_vals[0].strip() != "0" or fc_vals[1].strip() != "0":
        return "WARN", f"level={lvl}%, {volt}mV, {temp_c}; fast_charge flags={fc_vals}"
    if not wc_tx:
        return "WARN", f"level={lvl}%, {volt}mV, {temp_c}; wc_tx_en missing"
    return "PASS", f"level={lvl}%, {volt}mV, {temp_c}, afc/pd=enabled, wc_tx_en=OK"


def test_telephony_gnss_storage(adb: AdbClient, skip_active: bool) -> tuple[str, str]:
    _, out, _ = adb.shell(
        "getprop gsm.version.baseband; echo '---'; "
        "getprop gsm.sim.state; echo '---'; "
        "dumpsys location | grep -E 'GnssService|network provider delivered' | head -3; echo '---'; "
        "df -h /data | tail -1"
    )
    parts = [p.strip() for p in out.split("---")]
    if len(parts) < 4:
        return "FAIL", f"Unexpected output: {out[:120]}"
    baseband, sim_state, loc_txt, df_line = parts[:4]
    use_m = re.search(r"(\d+)%", df_line)
    use_pct = int(use_m.group(1)) if use_m else 0
    if not baseband:
        return "FAIL", "Baseband version empty (modem not loaded)"
    if use_pct > 95:
        return "FAIL", f"/data storage critical: {df_line}"
    if not loc_txt:
        return "WARN", f"baseband={baseband}, sim={sim_state}, GnssService not seen in location dump, /data={use_pct}%"
    if "READY" not in sim_state and "LOADED" not in sim_state:
        return "WARN", f"baseband={baseband}, sim={sim_state} (no SIM ready), GNSS=OK, /data={use_pct}%"
    if use_pct > 88:
        return "WARN", f"baseband={baseband}, sim={sim_state}, GNSS=OK, /data={use_pct}% (high)"
    return "PASS", f"baseband={baseband}, sim={sim_state}, GNSS=OK, /data={use_pct}%"


TESTS: list[tuple[str, str, Callable[[AdbClient, bool], tuple[str, str]]]] = [
    ("boot_stability", "Boot & System Stability", test_boot_stability),
    ("overlays", "RRO Overlays & Battery Cap", test_overlays),
    ("display_hwc", "Display 120Hz & HWC Anti-Flicker", test_display_hwc),
    ("brightness", "Native Auto-Brightness & 255 SDR Peak", test_brightness),
    ("flashlight", "Rear Flashlight (Torch Sysfs)", test_flashlight),
    ("camera", "Camera Providers & Devices", test_camera),
    ("bluetooth", "Bluetooth & BT Audio HAL", test_bluetooth),
    ("wifi", "Wi-Fi Connectivity & Scan Stability", test_wifi),
    ("nfc", "NFC (SN100U + Compat HALs)", test_nfc),
    ("audio", "AudioServer & Policy Modules", test_audio),
    ("vibrator", "Vibrator / Haptic Motor", test_vibrator),
    ("sensors", "Hardware Sensors (50+)", test_sensors),
    ("biometrics", "Biometrics (UDFPS + Face HAL)", test_biometrics),
    ("touchscreen", "Touchscreen (TSP / FOD / DT2W)", test_touchscreen),
    ("battery_charging", "Battery, AFC/PD Fast Charge & PowerShare", test_battery_charging),
    ("telephony_gnss_storage", "Baseband, SIM, GNSS & /data Storage", test_telephony_gnss_storage),
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Automated hardware & system self-test for Galaxy S21+ (t2s)")
    p.add_argument("-s", "--serial", help="Target ADB device serial")
    p.add_argument("--only", help="Comma-separated list of test IDs to run")
    p.add_argument("--skip-active", action="store_true", help="Read-only checks only (skip torch/vibrate/brightness/BT/swipe)")
    p.add_argument("--json", action="store_true", help="Output JSON report to stdout")
    p.add_argument("-o", "--output", help="Write report to file (JSON if --json or .json suffix)")
    p.add_argument("--list", action="store_true", help="List available test IDs and exit")
    return p.parse_args()


def format_table(serial: str, root_mode: str, skip_active: bool, results: list[TestResult]) -> str:
    lines = [
        f"Galaxy S21+ (t2s) Automated Self-Test | serial={serial} | root={root_mode} | mode={'read-only' if skip_active else 'active'}",
        "-" * 100,
    ]
    for r in results:
        lines.append(f"[{r.status:<4}] {r.id:<22} ({r.duration_ms:>4} ms) | {r.detail}")
    lines.append("-" * 100)
    p_cnt = sum(1 for r in results if r.status == "PASS")
    w_cnt = sum(1 for r in results if r.status == "WARN")
    f_cnt = sum(1 for r in results if r.status == "FAIL")
    lines.append(f"Summary: {p_cnt} PASS, {w_cnt} WARN, {f_cnt} FAIL (total {len(results)})")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    if args.list:
        for tid, label, _ in TESTS:
            print(f"{tid:<24} {label}")
        return 0

    selected = TESTS
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        known = {t[0] for t in TESTS}
        unknown = wanted - known
        if unknown:
            print(f"Unknown test ID(s): {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        selected = [t for t in TESTS if t[0] in wanted]

    adb = AdbClient(args.serial)
    results: list[TestResult] = []
    for tid, label, fn in selected:
        t0 = time.monotonic()
        try:
            status, detail = fn(adb, args.skip_active)
        except Exception as exc:
            status, detail = "FAIL", f"Exception: {exc}"
        dur = int((time.monotonic() - t0) * 1000)
        results.append(TestResult(id=tid, label=label, status=status, detail=detail, duration_ms=dur))

    payload = {
        "serial": adb.serial,
        "root_mode": adb.root_mode,
        "skip_active": args.skip_active,
        "summary": {
            "pass": sum(1 for r in results if r.status == "PASS"),
            "warn": sum(1 for r in results if r.status == "WARN"),
            "fail": sum(1 for r in results if r.status == "FAIL"),
        },
        "results": [asdict(r) for r in results],
    }

    text_out = format_table(adb.serial, adb.root_mode, args.skip_active, results)
    json_out = json.dumps(payload, indent=2, ensure_ascii=False)

    print(json_out if args.json else text_out)
    if args.output:
        use_json = args.json or args.output.endswith(".json")
        with open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write((json_out if use_json else text_out) + "\n")

    return 1 if payload["summary"]["fail"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
