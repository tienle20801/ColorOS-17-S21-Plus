# Technical Architecture & Porting Reference: ColorOS 17 on Exynos 2100 (`t2s`)

**Language / Ngôn ngữ:** **English** | [Tiếng Việt](TECHNICAL_ARCHITECTURE.vi.md) · **README:** [EN](../README.md) | [VI](../README.vi.md)

This document details the low-level engineering, reproducible binary patchers (ELF64 AArch64 + DEX v41), kernel/SELinux/ueventd/BPF adaptations, and custom HAL bridge daemons developed to run **ColorOS 17 (`PLG120_17.0.0.12(CN01)`, Android 17 / SDK 36.1)** on the **Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`, Exynos 2100, Linux `5.4.302`)**.

---

## 1. System Architecture Overview

```mermaid
flowchart TD
    BL["Samsung sboot + ChicletKernel v5.5.2 (5.4.302, EROFS + sel_write_enforce=0)"] --> INIT["FirstStageMount (/product ELOOP removed)"]
    INIT --> VENDOR["Exynos Vendor (SELinux 31.0 CIL + hwservicemanager=enabled + BPF compat RC)"]
    VENDOR --> PFD["Magisk post-fs-data.sh (Codec2 seccomp, audio_policy, 480 dpi resetprop, TSP init)"]
    PFD --> FW["SYSTEMSERVERCLASSPATH DEX Patches (services.jar + oplus-services.jar) + ELF64 .so Stubs"]
    PFD --> DAEMONS["Custom Java HIDL/Binder Daemons (app_process64)"]
    DAEMONS --> BT["t2s_bt_audio_hal (@2.1 <-> ISeh@2.0)"]
    DAEMONS --> FACE["t2s_face_hal (IBiometricsFace@1.0 + Camera2)"]
    DAEMONS --> ALS["t2s_als_copr (F2-RGB Soft-COPR + 4-tier T2sSmartVrr)"]
    FW --> SVC["Magisk service.sh (BLUETOOTH_* grants, 4GB zram, boot_lc_main stop, DT2W/LPM watchers)"]
```

---

## 2. Android 17 / ColorOS 17 Bring-up on Exynos 2100 (`Linux 5.4`)

1. **`super` (`10.64 GiB`) Partition Constraint -> EROFS Repack (`scripts/repack_c17_ext4_to_erofs.py`)**:
   - ColorOS 17 `system_ext4.img` is `11.99 GiB` (`11.65 GiB` used), exceeding `t2s` `super` (`~9.1 GiB` usable after `vendor` + `odm`).
   - Streaming `ext4 -> PAX tar -> mkfs.erofs -b 4096 -zlz4hc,9 -E legacy-compress` (required by Linux `5.4` `z_erofs_lz4`) with selective CN bloat removal yields a **`5.33 GiB`** EROFS image while preserving `uid/gid/mode`, symlinks, hardlinks, and `security.selinux` / `security.capability` xattrs.
2. **Kernel Selection (`scripts/prepare_kernel_v552_erofs.py`)**:
   - `ChicletKernel v7.1` (`5.4.305`) hits an early `SOFT, PANIC` loop (~38s) before `/init` on `SM-G996N` (`HZA9`, Rev `22`).
   - `ChicletKernel v5.5.2` (`5.4.302`) boots cleanly with `CONFIG_EROFS_FS` + `BPF`, keeping stock Rev `22` `dtbo.img`, removing `/product` from `boot` & `vendor_boot` fstabs (avoids `ELOOP` because ColorOS symlinks `/product -> /system/product`), adding `enforcing=0` to `vendor_boot` cmdline, and binary-patching `sel_write_enforce` (`e8079f1a -> e8031f2a`).
3. **SELinux `30.0 -> 31.0` Vendor CIL Migration & `ueventd.rc` (`scripts/prep_c17_vendor_twrp.py`)**:
   - Android 17 removes `30.0.cil`. `prep_c17_vendor_twrp.py` updates `/vendor/etc/selinux/plat_sepolicy_vers.txt` to `31.0`, renames `_30_0` -> `_31_0` across vendor CILs, adds missing `typeattribute *_31_0` symbols computed against `31.0.cil`, creates `*_debug.cil`, and validates both release & debug combinations with ColorOS 17's `secilc` (`EXIT=0`) before touching `/vendor`.
   - Android 17 `/system/etc/ueventd.rc` only imports `/vendor/etc/ueventd.rc`, ignoring Samsung's `/vendor/ueventd.rc` (leaving `/dev/tzdev` `0600 root:root` and deadlocking `tzdaemon` -> `keymaster@4.0` -> `keystore2` -> `apexd`). `prep_c17_vendor_twrp.py` copies `/vendor/ueventd.rc` -> `/vendor/etc/ueventd.rc` (`0644`).
4. **HIDL `hwservicemanager`, BT VINTF & Linux `5.4` Tethering BPF Compat (`scripts/patch_c17_bpf_compat.py`)**:
   - ColorOS 17 sets `hwservicemanager.always_sets_disabled=true` and drops `wait_for_keymaster`; `prep_c17_vendor_twrp.py` sets `hwservicemanager.always_sets_disabled=false`, starts `hwservicemanager` in `init.exynos2100.rc`, comments out `exec_start wait_for_keymaster`, and injects `vendor.mediatek.hardware.bluetooth.audio@2.1` into `/vendor/etc/vintf/manifest.xml`.
   - `patch_c17_bpf_compat.py` extracts `netbpfload` + `libservice-connectivity.so` from `com.android.tethering.apex`, patches `netbpfload` (`0xb050`: `0x54000128` -> `0x14000016`) and `LoopbackEventHandler::{Start,Stop}` (`mov w0, #0; ret`), and `00_c17_bpf_compat.rc` bind-mounts them over `/apex/com.android.tethering/` in `on post-fs-data`.
5. **Brightness Schema & RRO Signing (`scripts/build_coloros17_fix_module.sh`)**:
   - ColorOS 17 uses `ro.display.brightness.curve.name=expressiveness`; using a ColorOS 15 `powersaving` XML causes `OplusDisplayBrightnessModel.getValueByCurve` NPE bootloop.
   - Android 17 `OverlayManager` rejects APK v4 `.idsig` sidecars; pass `--v4-signing-enabled false` to `apksigner` and remove `.idsig`.

---

## 3. Surgical Binary Patching (ELF64 AArch64 & DEX v41)

### 3.1. ELF64 AArch64 Native Patches (`scripts/patch_native_libs_c17.py`, `scripts/patch_t2s_als_f1.py`)

Virtual addresses are translated via executable (`PF_X`) `PT_LOAD` segments (`file_offset = p_offset + (vaddr - p_vaddr)`), asserting exact stock prologue bytes before writing verified AArch64 stubs (`c0035fd6` `ret`, `e0031f2ac0035fd6` `return 0`, `00008012c0035fd6` `return -1`, `e0031faac0035fd6` `return nullptr`, `1f7d00a9c0035fd6` empty `std::shared_ptr`):

| Binary | Target Symbol(s) | Root Cause Fixed |
| :--- | :--- | :--- |
| `lib_inputflingerEx.so` | `saupwk*`, `get_sau_mode*`, `getStatbilityHalService` | 5–10s physical Power-key freeze holding `InputReader::mLock` on missing `IOplusProject`. |
| `libged_sys.so` | `ged_kpi_*_sys` (`0`), `ged_ge_*`/`ged_bridge_*` (`-1`) | MediaTek GED ioctl log flood (`cbz w0, success` in `libgui`). |
| `oplus_performance_shared.so`, `liboplusvideoboostservice.so`, `libaudioclientextimpl.so` | `OplusPerformanceController::initHal` (`0`) | 5s blocking `AServiceManager_getService` on missing `IPerformance` HAL. |
| `libcsextimpl.so` | `android::sendExtRegister` (`0`) | 5s blocking wait on missing `ISendExtCamCmdService`. |
| `libcomposer_ext.so` | MTK `ComposerExt` init/calls | **2.2s slow screen-on** (`SurfaceFlinger::setPowerMode` `OFF -> DOZE -> ON` stall). |
| `criticallog` | `bl AServiceManager_getService@plt` -> `mov x0, xzr` | **10.04s boot stall** in `AppServiceManager` (`CriticalConfigUpdater`). |
| `libexynoscamera3.so` | `ExynosCamera::m_vplPreloadThreadFunc` (`ret`) | **`SIGSEGV` (`SEGV_MAPERR`)** in `sec-camera-provider-4-0` when `vplUnload`/`dlclose` runs on camera close. |
| `sensors.sensorhub.so` | `UncalLight` (`TMD4912`) | **F2-RGB Soft-COPR** OLED emission compensation when `SVC_OCTA` is zeroed (`0000...`). |

### 3.2. DEX v41 Patching (`scripts/patch_framework_dex_c17.py`)

- **Rule**: Never override `BOOTCLASSPATH` JARs (`framework.jar`, `oplus-framework.jar`) via Magisk while `boot-*.oat`/`vdex` are mapped in `system_server`. Patch only `SYSTEMSERVERCLASSPATH` (`services.jar`, `oplus-services.jar`), recompute SHA-1 (`bytes[12:32]`) + Adler32 (`bytes[8:12]`), and `zipalign -f -p 4`.
- **Android 17 DEX v41 containers**: Multiple `dex\n041\x00` sections are concatenated inside `classes.dex` (`file_size` at `+32`, offsets relative to container byte `0`).
- **Key patches**:
  - `LightsService$LightImpl.setBrightness` (`BrightnessSynchronizer.brightnessFloatToInt`) & `forceSurfaceControl=false`.
  - `OplusBatteryService.getBroadcastDataFromHal` / `ensureConnect` / `getPsyBatteryNotify` (prevents `-1` `notifyCode` from hiding charging icon).
  - `OplusSmartBrightnessController.init`: always attach `AnimationDuration` (absent `/proc/devinfo/lcd` froze the QS brightness slider).
  - `KeyValueBackupTask.extractAgentData`: catch `NoClassDefFoundError` (`android/security/Flags` from `SettingsBackupAgent`) and throw `AgentException.permanent(...)` — **prevents `system_server` crash & soft-reboot while locked and charging**.
  - `StrategyShutdown`, `TheiaUtil`, `DeepThinkerDelegate`, `ProcessList.startProcess`.

---

## 4. Custom Java HAL Daemons & Algorithms (`tools/`)

1. **Bluetooth A2DP HIDL Bridge (`tools/bt_audio_hal/src/com/t2s/btaudiohal/BtAudioHalDaemon.java`)**:
   - Bridges ColorOS `vendor.mediatek.hardware.bluetooth.audio@2.1` ↔ Samsung `vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvidersFactory` (`28B -> 24B` `AudioCapabilities` stride, `HwBlob.putNativeHandle` save/restore).
   - Allocates a **fresh `HwParcel` on every `transactFactoryWithRetry` attempt** (reusing a `.release()`d parcel caused `TURNING_ON` hang).
2. **Camera2 Face Unlock (`tools/face_hal/`)**:
   - `FaceHalDaemon` implements `IBiometricsFace@1.0` over Camera2 with a 1032-D descriptor (`24×24` Tan-Triggs + `5×5×8` Root-HOG + `4×4×16` Root-CS-LBP).
   - Paired with `ColorOST2sSettingsOverlay.apk` (`286.0dp` `face_enrolling_preview_size` flush inside the `290dp` progress ring) and anchor-guarded self-learning (`FLAG_CORE` immutable enrollment anchors, `coreTop1 >= 0.66f`, atomic `tmp -> rename` writes).
3. **F2-RGB Soft-COPR & 4-Tier `T2sSmartVrr` (`tools/nfc_hal/src/com/t2s/nfchal/`)**:
   - `AlsOnlyDaemon` (`t2s_als_copr`) runs `AlsCoprSampler` (8×8 RGB `SurfaceFlinger` luma feedback into `sensors.sensorhub.so` so dark lockscreens don't trigger `FaceUnlockFillLightView` at `<= 3.0 lux`) without keeping `com.android.nfc` alive.
   - `AdaptiveRefreshController` (`T2sSmartVrr`, active when `oplus_customize_screen_refresh_rate=0`): keeps `persist.sys.sf.hs_mode=3` (bypassing `oti-hw` `VSyncTracker` `mPeriodConfirmationInProgress=1` app-launch stutter), reads `/dev/input/event8` (`sec_touchscreen`) with blocking `FileInputStream.read()` (`0%` idle CPU), pre-boosts **120 Hz** on `BTN_TOUCH` DOWN (50–100ms before finger lift), and steps `system/peak_refresh_rate` via `IContentProvider` Binder across **`120 -> 96 -> 60 -> 48 Hz`**.

---

## 5. Display Scaling (`480 dpi` Quick Settings), SystemUI & Battery/RAM

- **Quick Settings `480 dpi` Fix**: `OplusSeparateQSManager$SeparateQSHost.getInitialDisplayDensity()` reads `IWindowManager.getInitialDisplayDensity(0)` (`ro.sf.lcd_density=560` from `1272px` donor), ignoring `wm density` overrides (`1064/1080 px`, only 2 rows). Setting `ro.sf.lcd_density=480`, `ro.oplus.density.{fhd,qhd}_default=480`, `persist.oplus.display.defaultresolution_density=480`, and `ro.density.screenzoom.{fdh,qdh}=380,420,480,540,540` in `system.prop` + `post-fs-data.sh` (`resetprop -n`) + `wm density reset` restores `3.0x` (`sw360dp`, 3 rows × 4 cols, `186×186 px` 1x1 tiles).
- **HWC Flicker Fix**: `debug.sf.disable_client_composition_cache=1` stops Exynos HWC `WIN_CONFIG` `handle(0x0)` errors.
- **SystemUI Volume & Media Freeze**: Grant `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN`, `BLUETOOTH_ADVERTISE` to `com.android.systemui` so `SysUiBg` / `SysUiBluetooth` don't crash with `SecurityException` at boot.
- **RAM & Battery**: Resize `zram0` to `4 GB` (`lz4`), `swappiness=100`, `vfs_cache_pressure=80`, disable `nandswap`, stop hidden MysticGSI `boot_lc_main` (`~1 GB/hr` UFS logcat) + `emdlogger`/`netdiag`, and keep `com.oplus.cosa` enabled.

---

## 6. Automated Verification (`scripts/t2s_phone_selftest.py`)

Run `python3 scripts/t2s_phone_selftest.py` (or `--skip-active --json`) after any module update to verify 16 hardware & system invariants: `sys.boot_completed=1`, `SurfaceFlinger` running, `0` crashes (`system_server`, `GED`, `saupwk`, `TheiaUtil`), `zram0=4GB`, `T2sSmartVrr` + `Soft-COPR` active, Bluetooth/Wi-Fi/Camera/Flash/DT2W/QS layout.
