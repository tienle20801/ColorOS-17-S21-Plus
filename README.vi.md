# Bộ Công cụ Bring-up ColorOS 17 / 16 / 15 GSI cho Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Device](https://img.shields.io/badge/Device-Galaxy%20S21%2B%205G%20(t2s%20%2F%20Exynos%202100)-1428A0.svg)](01_device_profile_SM-G996N.md)
[![ColorOS](https://img.shields.io/badge/Target-ColorOS%2017%20(Android%2017%20SDK%2036.1)-00A870.svg)](docs/TECHNICAL_ARCHITECTURE.vi.md)

**Language / Ngôn ngữ:** [English](README.md) | **Tiếng Việt** · **Tài liệu Kỹ thuật:** [Technical Architecture (EN)](docs/TECHNICAL_ARCHITECTURE.md) | [Kiến trúc Kỹ thuật (VI)](docs/TECHNICAL_ARCHITECTURE.vi.md)

Dự án mã nguồn mở tổng hợp bộ công cụ bring-up, script vá nhị phân (ELF64 AArch64 + DEX v41), các cầu nối HAL Java tự viết (Bluetooth A2DP, Face Unlock, ALS Soft-COPR, Smart VRR 4 dải), RRO overlay và module Magisk All-in-One (AIO) để chạy **ColorOS 17 / 16 / 15 GSI** ổn định trên **Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`, Exynos 2100)**.

> [!NOTE]
> **Kho lưu trữ này KHÔNG chứa file ROM, ảnh hệ thống hay binary độc quyền của hãng.** Toàn bộ APK, JAR, thư viện `.so`, file `.img` và gói `.zip` build sẵn đều được loại trừ qua `.gitignore`. Bạn chỉ cần tải ROM/kernel gốc từ mục [Nguồn tải Gốc](#3-nguồn-tải-gốc-không-chứa-binary-oem-trong-repo) rồi chạy script để tự build lại 100%.

---

## 1. Lưu ý Quan trọng & Phần cứng Mục tiêu

- **Thiết bị mục tiêu**: Samsung Galaxy S21+ 5G bản Hàn (`SM-G996N` / `t2s`, Exynos 2100, màn `1080×2400` 120Hz OLED, RAM `8 GB`, phân vùng `super` `10.64 GiB`, vendor Android 11 `VNDK 30`).
- **Bootloader & Knox**: Mở khóa Bootloader sẽ nhảy **Knox `0x1` vĩnh viễn** (Samsung Pay / Thư mục bảo mật không thể khôi phục).
- **SELinux**: `sboot` của Samsung ép `androidboot.selinux=enforcing`, làm ColorOS GSI sập sau ~3.3 giây. Dự án vá `sel_write_enforce` sang **Permissive** — **không khuyến nghị** dùng cho app ngân hàng / bảo mật cao.
- **CẢNH BÁO — Tuyệt đối KHÔNG chạy `multidisabler-samsung.zip` khi `/vendor` đang đầy**: `/vendor` gốc của `SM-G996N` dư `0 B`. Chạy `sed -i` lúc đầy ổ sẽ làm cụt `/vendor/etc/vintf/manifest.xml` và `fstab.exynos2100`, gây mất sạch 4 camera và crashloop 5 HAL. Luôn nới `/vendor` trong `fastbootd` + `resize2fs` trước.
- **Muốn một bản ROM One UI dùng ổn định hằng ngày?** Sau khi đã nhảy Knox `0x1`, **[UN1CA](https://github.com/salvogiangri/UN1CA)** hỗ trợ đầy đủ vân tay siêu âm `QBT2600`, camera gốc, VoLTE và SELinux Enforcing.

---

## 2. Trạng thái Thực nghiệm trên ColorOS 17 (`PLG120_17.0.0.12(CN01)`, Android 17 / SDK 36.1)

| Hạng mục | Trạng thái | Tóm tắt giải pháp đã triển khai |
| :--- | :--- | :--- |
| **Boot & Lưu trữ** | Hoạt động (~40–59s cold boot) | Nén GSI ext4 `11.99 GiB` sang `EROFS` `5.33 GiB` (`lz4hc,9 -E legacy-compress`) cho Linux `5.4` trên `ChicletKernel v5.5.2`; nâng SELinux vendor CIL `30.0 -> 31.0`; bật lại `hwservicemanager`; bind-mount BPF compat Linux `5.4`. |
| **Màn hình & VRR 120Hz** | Hoạt động (Không nháy) | `disable_client_composition_cache=1` sửa lỗi nháy HWC `WIN_CONFIG handle=0x0`; stub `libcomposer_ext.so` bỏ trễ mở màn hình 2.2s; **`T2sSmartVrr`** (`120 -> 96 -> 60 -> 48 Hz`) pre-boost ngay khi chạm (`BTN_TOUCH`). |
| **Quick Settings & DPI** | Hoạt động (`480 dpi` FHD+) | Đặt `ro.sf.lcd_density=480` + đồng bộ `screenzoom` khắc phục lỗi `OplusSeparateQSManager` bị zoom ở `560 dpi` (trả về chuẩn 3 hàng × 4 cột, ô 1x1 `186×186 px`). |
| **Auto-Brightness & Thanh kéo** | Hoạt động | Đường cong `expressiveness` (`ColorOST2sOverlay.apk`, `--v4-signing-enabled false`) + **F2-RGB Soft-COPR** (`t2s_als_copr` + hook `sensors.sensorhub.so` cho màn `SVC_OCTA` bằng `0`) + vá `AnimationDuration` cho thanh kéo QS. |
| **Bluetooth A2DP & Quét BT** | Hoạt động | Vá `audio_policy_configuration.xml` + `t2s_bt_audio_hal.jar` (cầu nối `@2.1 <-> ISeh@2.0` cấp mới `HwParcel` mỗi lần retry) + cấp quyền `BLUETOOTH_*` cho `SystemUI`. |
| **Mở khóa Khuôn mặt** | Hoạt động | `t2s_face_hal.jar` (`IBiometricsFace@1.0` qua Camera2, vector 1032 chiều, tự học có neo `FLAG_CORE`) + `ColorOST2sSettingsOverlay.apk` (khớp viền preview `286dp`). |
| **Camera (GCam)** | Hoạt động (`BSG MGC 9.4`) | Vá `ExynosCamera::m_vplPreloadThreadFunc` trong `libexynoscamera3.so` sửa lỗi `libvpl.so` `SIGSEGV` khi đóng camera. *(Tắt Camera gốc ColorOS.)* |
| **Nút nguồn, DT2W & Sạc** | Hoạt động | Stub `saupwk*` (`lib_inputflingerEx.so`), `libged_sys.so`, `criticallog` (bỏ treo boot 10s), `OplusBatteryService`; chặn crash `SettingsBackupAgent` (`NoClassDefFoundError`) trong `KeyValueBackupTask` gây tự khởi động lại lúc cắm sạc. |
| **RAM, Pin & Google (GMS)** | Hoạt động | `zram0` `4 GB` (`lz4`), `nandswap=false`, tắt `boot_lc_main` (~1 GB/giờ) + `emdlogger`/`netdiag`, dọn firewall `iptables` TQ, cài sẵn Play Store & Google Assistant. |
| **Vân tay siêu âm (`QBT2608`)** | Không hoạt động | Trustlet báo lỗi `do_enroll_stub: 48` trên GSI mở khóa (nên tắt, dùng Face Unlock / PIN). |
| **NFC / VoLTE** | Tắt mặc định | Tắt chạy ngầm `com.android.nfc` (`persist.sys.oplus.nfc.always_disable=true`) nhưng vẫn giữ `t2s_als_copr`; VoLTE tùy chọn qua [zombienerd8000/voLTE-exynos](https://github.com/zombienerd8000/voLTE-exynos). |

---

## 3. Nguồn tải Gốc (Không chứa Binary OEM trong Repo)

Tải các file ROM, kernel và công cụ từ nguồn chính thức vào thư mục `downloads/` (hoặc `tools/`):

| Thành phần | Nguồn tải & Ghi chú |
| :--- | :--- |
| **ColorOS 17 GSI** | [MysticGSI SourceForge (`Generic`)](https://sourceforge.net/projects/mystic-gsi-updates/files/Generic/) — `Coloros-OP5E11L1-CinnamonBun-1773378663794-AB-20260325-MysticGSI.zip` (`6.01 GiB`). Tải đa luồng: `python3 scripts/sf_multi_download_c17.py`. |
| **ColorOS 16 GSI** | [MysticGSI SourceForge (`ColorOS`)](https://sourceforge.net/projects/mystic-gsi-updates/files/ColorOS/) — `Coloros-OP64DDL1-16-1769698117230-AB-20260315-MysticGSI.zip`. Tải bằng: `python3 scripts/sf_multi_download.py`. |
| **Kernel (`t2s`)** | **`ChicletKernel v5.5.2`** (`Linux 5.4.302` hỗ trợ `EROFS` + `BPF`). *(Tránh `v7.1` trên `SM-G996N` Rev 22 vì panic sớm trước `/init`.)* |
| **TWRP Recovery (`t2s`)** | [afaneh92/android_device_samsung_t2s](https://github.com/afaneh92/android_device_samsung_t2s) |
| **Root (Magisk)** | [topjohnwu/Magisk](https://github.com/topjohnwu/Magisk) (`v31.1+`) |
| **Flash trên macOS** | [Heimdall-v2](https://github.com/Benjamin-Dobell/Heimdall) (`v2.2.2+` arm64; tuyệt đối không dùng `--MISC` hoặc `--resume`) |
| **Công cụ Build** | `erofs-utils` (`brew install erofs-utils`), Android SDK Build-Tools (`aapt2`, `zipalign`, `apksigner`, `d8`), `JDK 17`, `Python 3.10+`, `7z`. |

---

## 4. Hướng dẫn Nhanh: Build & Cài đặt (ColorOS 17)

> [!IMPORTANT]
> Luôn sao lưu đầy đủ `boot`, `vendor_boot`, `dtbo`, `vbmeta`, `up_param` và `efs` trước khi can thiệp phân vùng (`./scripts/backup_before_unlock.sh`).

### Giai đoạn 1 — Đóng gói & Vá Offline (macOS / Linux)

```bash
# 1. Tải ColorOS 17 GSI vào downloads/coloros17/
python3 scripts/sf_multi_download_c17.py

# 2. Giải nén system_ext4.img, debloat chọn lọc & nén sang EROFS chuẩn Linux 5.4
python3 scripts/repack_c17_ext4_to_erofs.py

# 3. Trích xuất JAR & thư viện .so gốc từ GSI vào downloads/coloros17/extracted_stock/
python3 scripts/inspect_coloros17_image.py

# 4. Chuẩn bị ChicletKernel v5.5.2 (EROFS + vá Permissive sel_write_enforce + xóa /product fstab)
python3 scripts/prepare_kernel_v552_erofs.py

# 5. Chạy bộ vá nhị phân (DEX v41 + ELF64 AArch64) & biên dịch các daemon Java HAL
python3 scripts/patch_framework_dex_c17.py
python3 scripts/patch_native_libs_c17.py
bash tools/bt_audio_hal/build.sh
bash tools/face_hal/build.sh
bash tools/nfc_hal/build.sh

# 6. Đóng gói Magisk AIO Fix ZIP -> dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip
bash scripts/build_coloros17_fix_module.sh
```

### Giai đoạn 2 — Flash & Kiểm chứng trên Điện thoại

1. Kiểm tra toàn vẹn ảnh và xem trước kế hoạch phân vùng:
   ```bash
   ./scripts/install_coloros17_bundle.sh --verify-images
   ./scripts/install_coloros17_bundle.sh --dry-run
   ```
2. Flash qua `fastbootd` & TWRP (nới `/vendor` trước khi sửa, nạp SELinux `31.0` CIL + `00_c17_bpf_compat.rc`, flash `dtbo` + `vendor_boot` + `boot` đã patch Magisk, format Data `f2fs`).
3. Boot vào ColorOS 17, cài `dist/ColorOS17-S21Plus-t2s-AIO-Fix-v1.0.0.zip` trong Magisk, reboot và chạy bộ kiểm tra phần cứng tự động (16 bài test):
   ```bash
   python3 scripts/t2s_phone_selftest.py
   ```

---

## 5. Cấu trúc Kho lưu trữ & Tài liệu

| Đường dẫn | Vai trò |
| :--- | :--- |
| [magisk-module-coloros17-s21plus-t2s/](magisk-module-coloros17-s21plus-t2s/) | Module Magisk chính cho ColorOS 17 (script boot, `system.prop`, nguồn RRO `t2s`/`wifi`/`settings`, `vendor-compat/00_c17_bpf_compat.rc`). |
| [magisk-module-coloros16-s21plus-t2s/](magisk-module-coloros16-s21plus-t2s/) | Module Magisk & overlay cho ColorOS 16 (SDK 36). |
| [magisk-module-coloros-s21plus-t2s/](magisk-module-coloros-s21plus-t2s/) | Module Magisk, overlay & `action.sh` tương tác cho ColorOS 15 (SDK 35). |
| [tools/bt_audio_hal/](tools/bt_audio_hal/) | Cầu nối HIDL Java (`@2.1 <-> ISeh@2.0`) sửa âm thanh Bluetooth A2DP. |
| [tools/face_hal/](tools/face_hal/) | Daemon `IBiometricsFace@1.0` qua Camera2 kèm thuật toán tự học neo `FLAG_CORE`. |
| [tools/nfc_hal/](tools/nfc_hal/) | `AlsOnlyDaemon` (`t2s_als_copr`) chạy Soft-COPR 8×8 RGB & `T2sSmartVrr` 4 dải (`120/96/60/48 Hz`). |
| [tools/aon_service/](tools/aon_service/) | Mã nguồn `AONService` cho Air Gestures. |
| [scripts/](scripts/) | Bộ script nén EROFS, vá DEX/ELF64, build kernel, tạo bảng độ sáng, sửa lỗi ADB & `t2s_phone_selftest.py`. |
| [docs/TECHNICAL_ARCHITECTURE.vi.md](docs/TECHNICAL_ARCHITECTURE.vi.md) | Tài liệu kỹ thuật chuyên sâu (Tiếng Việt) — xem bản [English](docs/TECHNICAL_ARCHITECTURE.md). |
| [01_device_profile_SM-G996N.md](01_device_profile_SM-G996N.md) – [06_install_log_and_boot_debug_handoff.md](06_install_log_and_boot_debug_handoff.md) | Hồ sơ phần cứng, bản đồ ROM, danh mục lỗi, hướng dẫn macOS, blueprint port & nhật ký debug C15. |

---

## 6. Ghi nhận & Giấy phép

- Cảm ơn các dự án cộng đồng: **MysticGSI**, **ChicletKernel**, **TrebleDroid**, **Exynos-2100/t2s**, **afaneh92 (TWRP)**, **topjohnwu (Magisk)**, **zombienerd8000/voLTE-exynos**, **ByteJuno/fcmfix-coloros**.
- Phát hành theo giấy phép [MIT License](LICENSE).
