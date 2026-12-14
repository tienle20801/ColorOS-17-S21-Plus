# ColorOS 17 GSI Bring-up Suite for Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Device](https://img.shields.io/badge/Device-Galaxy%20S21%2B%205G%20(t2s%20%2F%20Exynos%202100)-1428A0.svg)](docs/TECHNICAL_ARCHITECTURE.md)
[![Target](https://img.shields.io/badge/Target-ColorOS%2017%20(Android%2017%20SDK%2036.1)-00A870.svg)](docs/TECHNICAL_ARCHITECTURE.md)

**Language / Ngôn ngữ:** **English** | [Tiếng Việt](README.vi.md) · **Engineering Docs:** [Technical Architecture (EN)](docs/TECHNICAL_ARCHITECTURE.md) | [Kiến trúc Kỹ thuật (VI)](docs/TECHNICAL_ARCHITECTURE.vi.md)

An open-source, fully reproducible bring-up toolkit, binary patcher suite (ELF64 AArch64 + DEX v41), custom Java HIDL/Binder HAL bridges, RRO overlays, and Magisk All-in-One (AIO) fix module for running **ColorOS 17 (`PLG120_17.0.0.12(CN01)`, Android 17 / SDK 36.1)** on the **Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`, Exynos 2100)**.

> [!NOTE]
> **No OEM binaries or ROM images are hosted in this repository.** All proprietary APKs, JARs, `.so` libraries, `.img` dumps, and prebuilt ZIPs are excluded via `.gitignore`. Everything in this repo can be rebuilt 100% from the upstream ColorOS 17 GSI, your device's stock `/vendor`, and the scripts + Java sources included here.

---

## 1. Important Warnings & Hardware Target

- **Target device**: Samsung Galaxy S21+ 5G Korean (`SM-G996N` / `t2s`, Exynos 2100, `1080×2400` 120Hz OLED, `8 GB` RAM, `10.64 GiB` `super` partition, Android 11 `VNDK 30` vendor).
- **Bootloader & Knox**: Unlocking the bootloader wipes `/data` and permanently trips **Knox `0x1`** (Samsung Pay / Secure Folder cannot be restored).
- **SELinux**: Samsung `sboot` forces `androidboot.selinux=enforcing`, crashing ColorOS GSI ~3.3s after policy load. This project patches `sel_write_enforce` to **Permissive** — **not recommended** for banking/high-security use.
- **CRITICAL — Never run `multidisabler-samsung.zip` on a full `/vendor`**: Stock `/vendor` on `SM-G996N` has `0 B` free space. Running `sed -i` tools when `/vendor` is full truncates `/vendor/etc/vintf/manifest.xml` and `fstab.exynos2100`, breaking all 4 cameras and causing a 5-HAL crashloop. Always expand `/vendor` in `fastbootd` + `resize2fs` first via `install_coloros17_bundle.sh`.
- **Looking for a daily-driver One UI ROM instead?** After Knox `0x1`, **[UN1CA](https://github.com/salvogiangri/UN1CA)** provides full One UI features with working ultrasonic fingerprint (`QBT2600`), stock camera, VoLTE, and SELinux Enforcing.

---

## 2. Live Verified Status (`PLG120_17.0.0.12(CN01)`, Android 17 / SDK 36.1)

| Component | Status | Implementation Summary |
| :--- | :--- | :--- |
| **Boot & Storage** | Working (~40–59s cold boot) | `11.99 GiB` ext4 GSI repacked to `5.33 GiB` `EROFS` (`lz4hc,9 -E legacy-compress`) for Linux `5.4` on `ChicletKernel v5.5.2`; SELinux vendor CIL `30.0 -> 31.0` (`secilc`-verified); `ueventd.rc` copied to `/vendor/etc/ueventd.rc`; `hwservicemanager` enabled; Linux `5.4` Tethering APEX BPF compat bind-mounts. |
| **Display & 120Hz VRR** | Working (Flicker-free) | `disable_client_composition_cache=1` fixes Exynos HWC `WIN_CONFIG handle=0x0` flicker; `libcomposer_ext.so` stub removes 2.2s wake stall; **`T2sSmartVrr`** (`120 -> 96 -> 60 -> 48 Hz`) pre-boosts 120Hz on `BTN_TOUCH` DOWN. |
| **Quick Settings & DPI** | Working (`480 dpi` FHD+) | `ro.sf.lcd_density=480` + `screenzoom` alignment fixes `OplusSeparateQSManager` zoomed `560 dpi` 1.5K donor scaling (restores 3 rows × 4 cols, `186×186 px` 1x1 tiles). |
| **Auto-Brightness** | Working | Native `expressiveness` curve (`ColorOST2sOverlay.apk`, `--v4-signing-enabled false`) + **F2-RGB Soft-COPR** (`t2s_als_copr` + `sensors.sensorhub.so` hook for zeroed `SVC_OCTA` OLEDs). |
| **Bluetooth A2DP & Scan** | Working | Patched `audio_policy_configuration.xml` + `vendor.mediatek.hardware.bluetooth.audio@2.1` VINTF entry + `t2s_bt_audio_hal.jar` (`@2.1 <-> ISeh@2.0` HIDL bridge with fresh `HwParcel` per retry) + `BLUETOOTH_*` runtime grants for `SystemUI`. |
| **Face Unlock** | Working | `t2s_face_hal.jar` (`IBiometricsFace@1.0` over Camera2, 1032-D descriptor, anchor-guarded self-learning) + `ColorOST2sSettingsOverlay.apk` (`286dp` preview ring). |
| **Camera (GCam)** | Working (`BSG MGC 9.4`) | `patch_native_libs_c17.py` stubs `ExynosCamera::m_vplPreloadThreadFunc` in `libexynoscamera3.so` to fix `libvpl.so` `SIGSEGV` on session close. *(Stock ColorOS Camera is disabled.)* |
| **Power Key, DT2W & Charging** | Working | Stubbed `saupwk*` (`lib_inputflingerEx.so`), `libged_sys.so`, `criticallog` (10s stall), `OplusBatteryService`; guarded `KeyValueBackupTask` against `SettingsBackupAgent` `NoClassDefFoundError` charging soft-reboot. |
| **RAM, Battery & GMS** | Working | `4 GB` `zram0` (`lz4`), `nandswap=false`, `boot_lc_main` (~1 GB/hr) + `emdlogger`/`netdiag` stopped, `iptables` CN GMS firewall cleanup, Google Play + Assistant (`Velvet`) enabled. |
| **Ultrasonic UDFPS (`QBT2608`)** | Not working | Trustlet returns `do_enroll_stub: 48` on unlocked GSI (use Face Unlock / PIN). |
| **NFC / VoLTE** | Disabled by default | `com.android.nfc` (`IOplusNfc`) disabled (`persist.sys.oplus.nfc.always_disable=true`) while keeping `t2s_als_copr` active; optional VoLTE via [zombienerd8000/voLTE-exynos](https://github.com/zombienerd8000/voLTE-exynos). |

---

## 3. Upstream Downloads (No OEM Binaries Hosted Here)

Download the base ROM, kernel, and tools from their official upstream sources into `downloads/`:

| Item | Upstream Source & Notes |
| :--- | :--- |
| **ColorOS 17 GSI** | [MysticGSI SourceForge (`Generic`)](https://sourceforge.net/projects/mystic-gsi-updates/files/Generic/) — `Coloros-OP5E11L1-CinnamonBun-1773378663794-AB-20260325-MysticGSI.zip` (`6.01 GiB`). Helper: `python3 scripts/sf_multi_download_c17.py`. |
| **Kernel (`t2s`)** | **`ChicletKernel v5.5.2`** (`Linux 5.4.302` with `EROFS` + `BPF`), placed in `backups/c15_rollback/` or extracted to `downloads/chiclet_v552_erofs/`. *(Avoid `ChicletKernel v7.1` on `SM-G996N` Rev 22 due to early `SOFT, PANIC` before `/init`.)* |
| **TWRP Recovery (`t2s`)** | [afaneh92/android_device_samsung_t2s](https://github.com/afaneh92/android_device_samsung_t2s) |
| **Root (Magisk)** | [topjohnwu/Magisk](https://github.com/topjohnwu/Magisk) (`v31.1+`) |
| **macOS Flashing** | [Heimdall-v2](https://github.com/Benjamin-Dobell/Heimdall) (`v2.2.2+`, built for arm64; never pass `--MISC` or `--resume`) |
| **Build Dependencies** | `erofs-utils` (`brew install erofs-utils`), Android SDK Build-Tools (`aapt2`, `zipalign`, `apksigner`, `d8`), `JDK 17`, `Python 3.10+`, `7z`. |

---

## 4. End-to-End Build & Install Guide

> [!IMPORTANT]
> Before unlocking the bootloader or flashing, back up `boot`, `vendor_boot`, `dtbo`, `vbmeta`, `up_param`, and `efs` (`./scripts/backup_before_unlock.sh --apply` and `./scripts/install_coloros17_bundle.sh --backup-stock`).

### Stage 1 — Prepare Images & Build Module (macOS / Linux)

```bash
# 1. Download ColorOS 17 GSI into downloads/coloros17/
python3 scripts/sf_multi_download_c17.py

# 2. Extract system_ext4.img, repack to Linux-5.4 EROFS + selective CN debloat
python3 scripts/repack_c17_ext4_to_erofs.py

# 3. Extract stock GSI framework JARs & native .so files into downloads/coloros17/extracted_stock/
python3 scripts/inspect_coloros17_image.py

# 4. (Device in TWRP or rooted stock) Pull stock /vendor/lib64/{libexynoscamera3.so,sensors.sensorhub.so}
./scripts/install_coloros17_bundle.sh --pull-vendor-stock

# 5. Prepare ChicletKernel v5.5.2 (EROFS + Permissive sel_write_enforce + /product fstab removal)
python3 scripts/prepare_kernel_v552_erofs.py

# 6. Extract & patch Tethering APEX BPF binaries (netbpfload_c17 + libservice-connectivity_c17.so)
python3 scripts/patch_c17_bpf_compat.py

# 7. Run DEX v41 + ELF64 patchers & build custom Java HAL JARs
python3 scripts/patch_framework_dex_c17.py
python3 scripts/patch_native_libs_c17.py
bash tools/bt_audio_hal/build.sh
bash tools/face_hal/build.sh
bash tools/nfc_hal/build.sh

# 8. Build overlays + package Magisk AIO Fix -> dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip
bash scripts/build_coloros17_fix_module.sh
```

### Stage 2 — Flash & Verify on Device

```bash
# 1. Verify all local images, BPF compat binaries, and Magisk ZIP
./scripts/install_coloros17_bundle.sh --verify-images
./scripts/install_coloros17_bundle.sh --dry-run

# 2. In TWRP -> Reboot -> Fastboot (userspace fastbootd):
#    Deletes product, expands vendor (+64 MiB), resizes & flashes system EROFS
./scripts/install_coloros17_bundle.sh --flash-fastbootd
fastboot -w                # Required if coming from another ROM
fastboot reboot recovery

# 3. In TWRP:
#    Expands /vendor, patches fstab/ueventd/hwservicemanager/BT VINTF, migrates SELinux 30.0->31.0
#    (compiled & verified with secilc before applying), and installs Linux 5.4 BPF compat
./scripts/install_coloros17_bundle.sh --prep-vendor-twrp

# 4. In TWRP: flash dtbo, vendor_boot, and Magisk-patched boot with SHA-256 readback verification
./scripts/install_coloros17_bundle.sh --flash-kernel-twrp
adb reboot

# 5. Once booted into ColorOS 17: install Magisk module, reboot, and run the 16-check self-test
./scripts/install_coloros17_bundle.sh --push-postboot
adb reboot
python3 scripts/t2s_phone_selftest.py
```

---

## 5. Repository Structure

| Path | Purpose |
| :--- | :--- |
| [magisk-module-coloros17-s21plus-t2s/](magisk-module-coloros17-s21plus-t2s/) | ColorOS 17 Magisk module (`post-fs-data.sh`, `service.sh`, `customize.sh`, `action.sh`, `system.prop`, RRO sources `t2s`/`wifi`/`settings`, `vendor-compat/00_c17_bpf_compat.rc`). |
| [tools/bt_audio_hal/](tools/bt_audio_hal/) | Java HIDL bridge (`@2.1 <-> ISeh@2.0`) for Bluetooth A2DP audio routing. |
| [tools/face_hal/](tools/face_hal/) | Java HIDL `IBiometricsFace@1.0` daemon over Camera2 with anchor-guarded self-learning. |
| [tools/nfc_hal/](tools/nfc_hal/) | `AlsOnlyDaemon` (`t2s_als_copr`) hosting 8×8 RGB Soft-COPR & 4-tier `T2sSmartVrr` (`120/96/60/48 Hz`). |
| [tools/aon_service/](tools/aon_service/) | Custom `AONService` source for Air Gestures. |
| [scripts/](scripts/) | EROFS repacker, DEX v41 & ELF64 patchers, BPF compat patcher, kernel builder, TWRP `/vendor` prepper, `t2s_phone_selftest.py`, `s21plus_adb_audit.sh`, `backup_before_unlock.sh`. |
| [docs/TECHNICAL_ARCHITECTURE.md](docs/TECHNICAL_ARCHITECTURE.md) | Deep engineering reference (English) — also in [Vietnamese](docs/TECHNICAL_ARCHITECTURE.vi.md). |

---

## 6. Credits & License

- Community projects & references: **MysticGSI**, **ChicletKernel**, **TrebleDroid**, **Exynos-2100/t2s**, **afaneh92 (TWRP)**, **topjohnwu (Magisk)**, **zombienerd8000/voLTE-exynos**, **ByteJuno/fcmfix-coloros**.
- Released under the [MIT License](LICENSE).
