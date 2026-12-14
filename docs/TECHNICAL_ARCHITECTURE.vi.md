# Kiến trúc Kỹ thuật & Tài liệu Porting: ColorOS 17 trên Exynos 2100 (`t2s`)

**Language / Ngôn ngữ:** [English](TECHNICAL_ARCHITECTURE.md) | **Tiếng Việt** · **README:** [EN](../README.md) | [VI](../README.vi.md)

Tài liệu này mô tả chi tiết kiến trúc hệ thống, bộ vá nhị phân tái tạo được (ELF64 AArch64 + DEX v41), thích nghi kernel/SELinux/ueventd/BPF và các daemon HAL Java tự viết để chạy **ColorOS 17 (`PLG120_17.0.0.12(CN01)`, Android 17 / SDK 36.1)** trên **Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`, Exynos 2100, Linux `5.4.302`)**.

---

## 1. Tổng quan Kiến trúc Hệ thống

```mermaid
flowchart TD
    BL["Samsung sboot + ChicletKernel v5.5.2 (5.4.302, EROFS + sel_write_enforce=0)"] --> INIT["FirstStageMount (đã bỏ /product tránh ELOOP)"]
    INIT --> VENDOR["Exynos Vendor (SELinux 31.0 CIL + bật hwservicemanager + BPF compat RC)"]
    VENDOR --> PFD["Magisk post-fs-data.sh (Codec2 seccomp, audio_policy, resetprop 480 dpi, TSP init)"]
    PFD --> FW["Vá DEX SYSTEMSERVERCLASSPATH (services.jar + oplus-services.jar) + ELF64 .so Stubs"]
    PFD --> DAEMONS["Các Daemon Java HIDL/Binder tự viết (app_process64)"]
    DAEMONS --> BT["t2s_bt_audio_hal (@2.1 <-> ISeh@2.0)"]
    DAEMONS --> FACE["t2s_face_hal (IBiometricsFace@1.0 + Camera2)"]
    DAEMONS --> ALS["t2s_als_copr (F2-RGB Soft-COPR + T2sSmartVrr 4 dải)"]
    FW --> SVC["Magisk service.sh (cấp quyền BLUETOOTH_*, zram 4GB, tắt boot_lc_main, watcher DT2W/LPM)"]
```

---

## 2. Bring-up Android 17 / ColorOS 17 trên Exynos 2100 (`Linux 5.4`)

1. **Giới hạn phân vùng `super` (`10.64 GiB`) -> Đóng gói EROFS (`scripts/repack_c17_ext4_to_erofs.py`)**:
   - Ảnh gốc `system_ext4.img` của ColorOS 17 nặng `11.99 GiB` (`11.65 GiB` đã dùng), vượt quá `super` của `t2s` (`~9.1 GiB` khả dụng sau khi trừ `vendor` + `odm`).
   - Stream trực tiếp `ext4 -> PAX tar -> mkfs.erofs -b 4096 -zlz4hc,9 -E legacy-compress` (tương thích `z_erofs_lz4` của nhân `5.4`) kết hợp debloat chọn lọc app nội địa TQ cho ra ảnh EROFS **`5.33 GiB`**, bảo toàn nguyên vẹn `uid/gid/mode`, symlink, hardlink và xattr `security.selinux` / `security.capability`.
2. **Chọn Kernel (`scripts/prepare_kernel_v552_erofs.py`)**:
   - `ChicletKernel v7.1` (`5.4.305`) bị vòng lặp `SOFT, PANIC` (~38s) trước `/init` trên `SM-G996N` (`HZA9`, Rev `22`).
   - `ChicletKernel v5.5.2` (`5.4.302`) boot ổn định với `EROFS` + `BPF`, giữ nguyên `dtbo.img` Rev `22`, xóa dòng `/product` khỏi `fstab` trong `boot` & `vendor_boot` (tránh `ELOOP` vì ColorOS symlink `/product -> /system/product`), thêm `enforcing=0` vào cmdline `vendor_boot` và vá nhị phân `sel_write_enforce` (`e8079f1a -> e8031f2a`).
3. **Di trú SELinux Vendor CIL `30.0 -> 31.0` & `ueventd.rc` (`scripts/prep_c17_vendor_twrp.py`)**:
   - Android 17 bỏ `30.0.cil`. `prep_c17_vendor_twrp.py` đổi `/vendor/etc/selinux/plat_sepolicy_vers.txt` thành `31.0`, đổi `_30_0` -> `_31_0` trong CIL vendor, tự tính và bổ sung `typeattribute *_31_0` còn thiếu từ `31.0.cil`, tạo `*_debug.cil` và compile kiểm chứng cả 2 bản release & debug bằng `secilc` của ColorOS 17 (`EXIT=0`) trước khi ghi xuống `/vendor`.
   - `/system/etc/ueventd.rc` trên Android 17 chỉ import `/vendor/etc/ueventd.rc` mà bỏ qua `/vendor/ueventd.rc` của Samsung (khiến `/dev/tzdev` giữ `0600 root:root` làm treo dây chuyền `tzdaemon` -> `keymaster@4.0` -> `keystore2` -> `apexd`). `prep_c17_vendor_twrp.py` chép `/vendor/ueventd.rc` -> `/vendor/etc/ueventd.rc` (`0644`).
4. **Bật `hwservicemanager`, VINTF BT & Tương thích BPF Linux `5.4` (`scripts/patch_c17_bpf_compat.py`)**:
   - ColorOS 17 đặt `hwservicemanager.always_sets_disabled=true` và bỏ `wait_for_keymaster`; `prep_c17_vendor_twrp.py` đặt `hwservicemanager.always_sets_disabled=false`, bật `hwservicemanager` trong `init.exynos2100.rc`, comment dòng `exec_start wait_for_keymaster` và bổ sung `vendor.mediatek.hardware.bluetooth.audio@2.1` vào `/vendor/etc/vintf/manifest.xml`.
   - `patch_c17_bpf_compat.py` trích xuất `netbpfload` + `libservice-connectivity.so` từ `com.android.tethering.apex`, vá `netbpfload` (`0xb050`: `0x54000128` -> `0x14000016`) cùng `LoopbackEventHandler::{Start,Stop}` (`mov w0, #0; ret`), và `00_c17_bpf_compat.rc` bind-mount đè lên `/apex/com.android.tethering/` tại `on post-fs-data`.
5. **Schema Độ sáng & Ký RRO (`scripts/build_coloros17_fix_module.sh`)**:
   - ColorOS 17 dùng `ro.display.brightness.curve.name=expressiveness`; dùng XML `powersaving` của ColorOS 15 sẽ gây NPE `OplusDisplayBrightnessModel.getValueByCurve` và bootloop.
   - `OverlayManager` trên Android 17 từ chối file `.idsig` (APK v4); bắt buộc truyền `--v4-signing-enabled false` cho `apksigner` và xóa `.idsig`.

---

## 3. Vá Nhị phân Phẫu thuật (ELF64 AArch64 & DEX v41)

### 3.1. Vá thư viện Native ELF64 (`scripts/patch_native_libs_c17.py`, `scripts/patch_t2s_als_f1.py`)

Ánh xạ địa chỉ ảo qua segment `PT_LOAD` có cờ `PF_X` (`file_offset = p_offset + (vaddr - p_vaddr)`), kiểm tra khớp byte gốc 100% trước khi ghi stub AArch64 (`c0035fd6` `ret`, `e0031f2ac0035fd6` `return 0`, `00008012c0035fd6` `return -1`, `e0031faac0035fd6` `return nullptr`, `1f7d00a9c0035fd6` `shared_ptr` rỗng):

| File nhị phân | Hàm mục tiêu | Nguyên nhân gốc được xử lý |
| :--- | :--- | :--- |
| `lib_inputflingerEx.so` | `saupwk*`, `get_sau_mode*`, `getStatbilityHalService` | Treo nút nguồn 5–10s do giữ `InputReader::mLock` chờ `IOplusProject`. |
| `libged_sys.so` | `ged_kpi_*_sys` (`0`), `ged_ge_*`/`ged_bridge_*` (`-1`) | Bão log MediaTek GED (`cbz w0, success` trong `libgui`). |
| `oplus_performance_shared.so`, `liboplusvideoboostservice.so`, `libaudioclientextimpl.so` | `OplusPerformanceController::initHal` (`0`) | Block 5s chờ `IPerformance` HAL không tồn tại. |
| `libcsextimpl.so` | `android::sendExtRegister` (`0`) | Block 5s chờ `ISendExtCamCmdService`. |
| `libcomposer_ext.so` | Các hàm gọi `ComposerExt` MTK | **Chậm bật màn hình 2.2 giây** (`SurfaceFlinger::setPowerMode` `OFF -> DOZE -> ON`). |
| `criticallog` | `bl AServiceManager_getService@plt` -> `mov x0, xzr` | **Treo boot 10.04 giây** trong `AppServiceManager` (`CriticalConfigUpdater`). |
| `libexynoscamera3.so` | `ExynosCamera::m_vplPreloadThreadFunc` (`ret`) | **`SIGSEGV` (`SEGV_MAPERR`)** trong `sec-camera-provider-4-0` khi `vplUnload`/`dlclose` lúc đóng camera. |
| `sensors.sensorhub.so` | `UncalLight` (`TMD4912`) | **F2-RGB Soft-COPR** bù ánh sáng màn OLED khi `SVC_OCTA` toàn `0000...`. |

### 3.2. Vá DEX v41 (`scripts/patch_framework_dex_c17.py`)

- **Nguyên tắc**: Tuyệt đối không ghi đè JAR thuộc `BOOTCLASSPATH` (`framework.jar`, `oplus-framework.jar`) qua Magisk khi `boot-*.oat`/`vdex` đang được map trong `system_server`. Chỉ vá `SYSTEMSERVERCLASSPATH` (`services.jar`, `oplus-services.jar`), tính lại SHA-1 (`bytes[12:32]`) + Adler32 (`bytes[8:12]`) và chạy `zipalign -f -p 4`.
- **Container DEX v41 trên Android 17**: Nhiều section `dex\n041\x00` được nối tiếp trong một file `classes.dex` (`file_size` ở `+32`, offset tính từ byte `0` của container).
- **Các bản vá chính**:
  - `LightsService$LightImpl.setBrightness` (`BrightnessSynchronizer.brightnessFloatToInt`) & `forceSurfaceControl=false`.
  - `OplusBatteryService.getBroadcastDataFromHal` / `ensureConnect` / `getPsyBatteryNotify` (ngăn `notifyCode = -1` làm mất icon sạc).
  - `OplusSmartBrightnessController.init`: luôn gắn `AnimationDuration` (thiếu `/proc/devinfo/lcd` làm thanh kéo độ sáng QS đứng yên).
  - `KeyValueBackupTask.extractAgentData`: bắt `NoClassDefFoundError` (`android/security/Flags` từ `SettingsBackupAgent`) và ném `AgentException.permanent(...)` — **chặn sập `system_server` gây tự khởi động lại khi cắm sạc lúc khóa màn**.
  - `StrategyShutdown`, `TheiaUtil`, `DeepThinkerDelegate`, `ProcessList.startProcess`.

---

## 4. Các Daemon HAL Java & Thuật toán Tự viết (`tools/`)

1. **Cầu nối HIDL Bluetooth A2DP (`tools/bt_audio_hal/src/com/t2s/btaudiohal/BtAudioHalDaemon.java`)**:
   - Chuyển đổi `vendor.mediatek.hardware.bluetooth.audio@2.1` ↔ Samsung `vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvidersFactory` (đổi stride `28B -> 24B`, bảo toàn `mQuantum`/`mFlags` quanh `HwBlob.putNativeHandle`).
   - Cấp phát **`HwParcel` mới ở mỗi vòng lặp `transactFactoryWithRetry`** (dùng lại parcel đã `.release()` gây treo `TURNING_ON`).
2. **Mở khóa Khuôn mặt Camera2 (`tools/face_hal/`)**:
   - `FaceHalDaemon` triển khai `IBiometricsFace@1.0` qua Camera2 với vector 1032 chiều (`24×24` Tan-Triggs + `5×5×8` Root-HOG + `4×4×16` Root-CS-LBP).
   - Kết hợp `ColorOST2sSettingsOverlay.apk` (khớp khung tròn `286.0dp` vào vòng tiến trình `290dp`) và cơ chế tự học neo `FLAG_CORE` bất biến (`coreTop1 >= 0.66f`, ghi file nguyên tử `tmp -> rename`).
3. **F2-RGB Soft-COPR & `T2sSmartVrr` 4 dải (`tools/nfc_hal/src/com/t2s/nfchal/`)**:
   - `AlsOnlyDaemon` (`t2s_als_copr`) chạy `AlsCoprSampler` (lấy mẫu 8×8 RGB từ `SurfaceFlinger` đưa vào `sensors.sensorhub.so` để màn hình khóa tối không kích hoạt đèn trắng `FaceUnlockFillLightView` ở ngưỡng `<= 3.0 lux`) mà không cần chạy `com.android.nfc`.
   - `AdaptiveRefreshController` (`T2sSmartVrr`, hoạt động khi `oplus_customize_screen_refresh_rate=0`): giữ `persist.sys.sf.hs_mode=3` (tránh kẹt `VSyncTracker` `mPeriodConfirmationInProgress=1` của `oti-hw`), đọc `/dev/input/event8` (`sec_touchscreen`) bằng `FileInputStream.read()` chặn ở kernel (`0%` CPU khi rảnh), pre-boost **120 Hz** ngay khi `BTN_TOUCH` DOWN (trước lúc nhấc tay 50–100ms), và hạ dần `system/peak_refresh_rate` qua Binder theo 4 bậc **`120 -> 96 -> 60 -> 48 Hz`**.

---

## 5. Sửa lỗi Zoom Quick Settings (`480 dpi`), SystemUI & Tối ưu Pin/RAM

- **Quick Settings `480 dpi`**: `OplusSeparateQSManager$SeparateQSHost.getInitialDisplayDensity()` đọc thẳng `IWindowManager.getInitialDisplayDensity(0)` (`ro.sf.lcd_density=560` của máy nguồn `1272px`), bỏ qua `wm density` override (khiến 4 cột chiếm `1064/1080 px`, chỉ vừa 2 hàng). Đặt `ro.sf.lcd_density=480`, `ro.oplus.density.{fhd,qhd}_default=480`, `persist.oplus.display.defaultresolution_density=480` và `ro.density.screenzoom.{fdh,qdh}=380,420,480,540,540` trong `system.prop` + `post-fs-data.sh` (`resetprop -n`) rồi `wm density reset` sẽ trả về đúng tỷ lệ `3.0x` (`sw360dp`, 3 hàng × 4 cột, ô 1x1 `186×186 px`).
- **Sửa nháy màn hình HWC**: Đặt `debug.sf.disable_client_composition_cache=1` để chặn lỗi `WIN_CONFIG` `handle(0x0)` trên HWC Exynos 2100.
- **Sửa đơ Volume & Media ở QS**: Cấp quyền runtime `BLUETOOTH_CONNECT`, `BLUETOOTH_SCAN`, `BLUETOOTH_ADVERTISE` cho `com.android.systemui` để `SysUiBg` / `SysUiBluetooth` không chết `SecurityException` lúc boot.
- **RAM & Pin**: Mở rộng `zram0` lên `4 GB` (`lz4`), `swappiness=100`, `vfs_cache_pressure=80`, tắt `nandswap`, tắt logger ẩn `boot_lc_main` (~1 GB/giờ UFS) + `emdlogger`/`netdiag`, và giữ `com.oplus.cosa` hoạt động.

---

## 6. Kiểm thử Tự động trên Phần cứng (`scripts/t2s_phone_selftest.py`)

Chạy `python3 scripts/t2s_phone_selftest.py` (hoặc `--skip-active --json`) sau mỗi lần cập nhật module để kiểm tra tự động 16 hạng mục: `sys.boot_completed=1`, `SurfaceFlinger`, `0` crash (`system_server`, `GED`, `saupwk`, `TheiaUtil`), `zram0=4GB`, `T2sSmartVrr` + `Soft-COPR`, Bluetooth/Wi-Fi/Camera/Flash/DT2W và bố cục Quick Settings.
