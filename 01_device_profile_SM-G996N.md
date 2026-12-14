# Hồ sơ Thiết bị Thực tế: Samsung Galaxy S21+ 5G (`SM-G996N` / `t2s`)

> Dữ liệu bên dưới được trích xuất trực tiếp từ thiết bị đang kết nối ADB trên macOS (`<DEVICE_SERIAL>`) vào ngày `2026-12-06` bằng các lệnh chỉ đọc (`getprop`, `/proc/config.gz`, `/proc/partitions`, `dumpsys`, `lshal`, `pm`).

---

## 1. Thông tin định danh & Phần cứng cốt lõi

| Thuộc tính | Giá trị thực tế | Ý nghĩa khi chọn & flash ROM |
| :--- | :--- | :--- |
| **ADB Serial** | `<DEVICE_SERIAL>` | Thiết bị đang kết nối bình thường qua USB |
| **Model / Product Code** | `SM-G996N` / `SM-G996NZVELUC` | Bản nội địa Hàn Quốc (nhà mạng LG U+ gốc) |
| **Device / Product Name** | `t2s` / `t2sksx` | Dùng chung codename phần cứng **`t2s`** với bản quốc tế `SM-G996B` |
| **Multi-CSC / Sales Code** | `OKR` / `LUC` | CSC Hàn Quốc; các ROM port quốc tế thường cần chọn/giữ blob CSC/firmware phù hợp |
| **SoC / Platform** | `exynos2100` (`universal2100_r`) | Exynos 2100 (ARM64-v8a + hỗ trợ 32-bit `armeabi-v7a`, page size `4096`) |
| **Modem / RIL** | `SHANNON5123AP` · `Samsung RIL v5.0` | Baseband hiện tại: `G996NKOSCHZA5` |
| **GPU / Graphics** | Mali (`Vulkan 1.1` / `4198400`) | Dùng driver Mali đóng; không tương thích blob Adreno/Snapdragon |
| **RAM** | 8 GB (`MemTotal: 7373728 kB`, `ddr_size=8`) | Đủ chạy mượt One UI 7/8 & GSI, ZRAM 3 GiB (`zram0`) |
| **Bộ nhớ trong** | 256 GB UFS (`225G` khả dụng) | **Đang dùng 127 GB (57%), còn trống 98 GB** |
| **SIM / eSIM** | `ro.multisim.simslotcount=1` | **Chỉ 1 SIM vật lý, KHÔNG có eSIM** (`euicc` vắng mặt) |

---

## 2. Trạng thái OS, Bootloader, Bảo mật & Knox (Cực kỳ quan trọng)

| Thuộc tính | Giá trị hiện tại | Cảnh báo kỹ thuật |
| :--- | :--- | :--- |
| **Hệ điều hành hiện tại** | Stock **One UI 7.0** (`70000`) · Android 15 (SDK 35) | Máy đang chạy firmware chính hãng mới |
| **Build ID / Fingerprint** | `AP3A.240905.015.A2.G996NKSSCHZA9` | Ngày build: `Thu Mar 5 19:43:09 KST 2026` · Patch: `2026-01-01` |
| **Bootloader** | `G996NKSSCHZA9` (**Binary C / Bit 12**) | Ký tự thứ 5 từ phải sang là **`C`** (nâng từ `U8`/`G996NKSU8HYD9`). **Chống hạ cấp (Anti-rollback)**: không thể flash Stock cũ hơn Binary C! |
| **Khóa Bootloader** | `ro.boot.flash.locked=1` · `vbmeta.device_state=locked` | Bootloader **đang KHÓA**. Phải bật OEM Unlock và mở khóa mới flash được TWRP/ROM ngoài |
| **OEM Unlock Allowed** | `sys.oem_unlock_allowed=0` · `settings=null` | Chưa bật gạt *Mở khóa OEM* trong Cài đặt nhà phát triển |
| **Knox Warranty Bit** | `ro.boot.warranty_bit=0` · `ro.vendor.boot.warranty_bit=0` | **Knox `0x0` nguyên vẹn**. Mở khóa bootloader sẽ nhảy **`0x1` vĩnh viễn**, mất vĩnh viễn Samsung Pay, Samsung Pass, Secure Folder (Thư mục bảo mật) |
| **KG State (Knox Guard)** | `knox.kg.state=Completed` · `ro.boot.kg.bit=00` | Không bị khóa KG Prenormal/Locked → có thể mở khóa bootloader bình thường |
| **Verified Boot** | `ro.boot.verifiedbootstate=green` · `avb_version=1.1` | Khi flash TWRP/GSI phải kèm `vbmeta_disabled` để tránh AVB chặn boot |

---

## 3. Kiến trúc Vendor, Kernel & Phân vùng

### Vendor GRF & VNDK
* **Vendor version**: Android 11 (`ro.vendor.build.version.release=11`, `ro.vendor.api_level=30`, `ro.vndk.version=30`, `ro.product.first_api_level=30`).
* **Ý nghĩa**: S21+ tuân theo chuẩn Google GRF (Google Requirements Freeze) — dù OS gốc đã lên Android 15 (One UI 7), phân vùng `/vendor` vẫn giữ nền **VNDK 30 (Android 11)**. Mọi GSI/Custom ROM chạy trên nền vendor này đều phải tương thích với **Vendor Android 11 / VNDK 30**.

### Kernel Stock (`5.4.242-30958140-abG996NKSSCHZA9`)
Kiểm tra trực tiếp từ `/proc/config.gz` cho thấy kernel stock đã bật sẵn:
* **EROFS**: `CONFIG_EROFS_FS=y`, `CONFIG_EROFS_FS_ZIP=y`, `CONFIG_EROFS_FS_XATTR=y`, `CONFIG_EROFS_FS_POSIX_ACL=y`, `CONFIG_EROFS_FS_SECURITY=y` → **Có thể đọc image nén EROFS trực tiếp**.
* **eBPF**: `CONFIG_BPF=y`, `CONFIG_BPF_SYSCALL=y`, `CONFIG_BPF_JIT=y`, `CONFIG_BPF_JIT_ALWAYS_ON=y` → Hỗ trợ `bpfloader` (nhưng khi nâng lên GSI Android 14/15/16 non-GKI, kernel `5.4` vẫn có thể thiếu một số tính năng cgroup/BPF mới hoặc bị SELinux chặn → thường cần custom kernel như **HariKernel** hoặc **xfwdrev/android_kernel_samsung_ex2100**).
* **OverlayFS & F2FS**: `CONFIG_OVERLAY_FS=y`, `CONFIG_F2FS_FS=y`, `CONFIG_F2FS_FS_COMPRESSION=y` (LZO/LZ4/ZSTD), `CONFIG_F2FS_SEC_ENC_STRICT_MODE=y`.

### Bố cục phân vùng (`A-only` + Dynamic Partitions)
* **Kiểu phân vùng**: **Non-A/B (`A-only`)**, `ro.boot.dynamic_partitions=true` (không có slot `_a`/`_b`).
* **`super` (`sda28`)**: `11,161,600 KiB` = `11,429,478,400 bytes` (**10.64 GiB**).
  * Đang chứa các phân vùng logic (`ext4`): `/` (`system`, 7.2 GB — trống 10 MB), `/vendor` (1.4 GB — trống 0 MB), `/product` (1.3 GB — trống 0 MB), `/odm` (3.9 MB).
* **Phân vùng vật lý quan trọng khác**:
  * `boot` (`sda13`, 64 MB), `vendor_boot` (`sda14`, 64 MB), `recovery` (`sda15`), `dtbo` (`sda11`), `vbmeta` (`sda23`, 64 KB), `vbmeta_system` (`sda24`, 64 KB), `cache` (`sda31`, 600 MB), `efs` (`sda1`), `sec_efs` (`sda2`), `userdata` (`sda34`, ~225.4 GiB `f2fs` mã hóa `inlinecrypt` + `metadata_encrypted=1`).

---

## 4. Phần cứng đặc thù & HAL (`lshal` / `dumpsys`) — Gốc rễ các lỗi khi đổi ROM

1. **Vân tay siêu âm Qualcomm 3D Sonic Gen 2 (`QBT2600`)**:
   * `Product ID: QBT2600`, Firmware `4.1.2.1069`, vùng cảm biến `FOD rect: 426,1743,654,1971`.
   * HAL: `android.hardware.biometrics.fingerprint@2.1::IBiometricsFingerprint/default` + `vendor.samsung.hardware.biometrics.fingerprint@3.0::ISehBiometricsFingerprint/default`.
   * **Hệ quả**: Đây là cảm biến siêu âm độc quyền Samsung/Qualcomm, **không phải** cảm biến quang học phát sáng màn hình của OPPO/Realme → ColorOS GSI không thể gọi trực tiếp HAL này.
2. **Màn hình LTPO/Adaptive (`composer@2.4`)**:
   * Độ phân giải `1080x2400 @ 450dpi`, hỗ trợ `48 Hz`, `60 Hz`, `96 Hz`, `120 Hz` (`HDR10 / HLG / HDR10+`).
3. **Cảm biến ánh sáng & tiệm cận**:
   * Ánh sáng: `TMD4912 Uncalibrated Light` (`android.sensor.light`), Samsung `Light Seamless` (`65614`), cảm biến sau `TSL2510 Rear ALS`.
   * Tiệm cận: `Touch Proximity` (`65596`) và `Palm Proximity Sensor version 2` (`android.sensor.proximity`).
4. **Âm thanh, Bluetooth & Radio/IMS**:
   * Audio HAL `6.0` + `vendor.samsung.hardware.audio@1.0::ISehDevicesFactory/default` (`abox`).
   * Bluetooth offload: `vendor.samsung.hardware.bluetooth.a2dp@1.0::ISehBluetoothAudioOffload/default`.
   * Radio/IMS: `android.hardware.radio@1.5` + `ISehRadio@2.2` + `ISehChannel/imsd` + `ISehChannel/epdgd`.
5. **Camera (4 thiết bị logic)** & **NFC/UWB**:
   * Camera: `ICameraProvider@2.6` + `vendor.samsung.hardware.camera.provider@4.0::ISehCameraProvider/legacy/0`.
   * NFC: NXP `SN100U` (`android.hardware.nfc@1.2` + `ISehNfc@2.0`), eSE `JCOP5.3T`, có **UWB** (`samsung.hardware.uwb`).

---

## 5. Khác biệt thực tế giữa `SM-G996N` (Hàn) và `SM-G996B` (Quốc tế)

Cả hai dùng chung phần cứng Exynos 2100 (`t2s`) và dùng chung TWRP `t2s`, nhưng `SM-G996N` **không giống 100%** `SM-G996B`. Theo patch `variants` trong `salvogiangri/UN1CA` (`target/t2s/patches/variants`), `SM-G996N` dùng **13 file firmware blob riêng** trong `/vendor/firmware/SM-G996N`:

* **Audio/DSP/Voice**: `APDV_AUDIO_SLSI.bin`, `AP_AUDIO_SLSI.bin`, `SoundBoosterParam.bin`, `calliope_sram.bin`, `dsp_master.bin`, `rxse.bin`, `vts.bin`
* **Camera/NPU/Video**: `is_rta.bin`, `NPU.bin`, `mfc_fw.bin`
* **NFC**: `nfc/libsn100u_fw.so`
* **Wi-Fi NVRAM**: `nvram.txt_1rh_es43_b1`, `nvram.txt_CS01_semco_b1`

Ngoài ra, `SM-G996N` chỉ có **1 SIM vật lý, không có eSIM** (`G996B` có Dual SIM + eSIM), và dùng CSC `OKR`/`LUC`. Vì vậy:
* Khi cài **Custom ROM cho `t2s`**, ưu tiên ROM hỗ trợ sẵn `G996N` (`UN1CA`, `BeyondROM`) để không bị lỗi âm thanh/NFC/Wi-Fi NVRAM hoặc sóng.
* Nếu flash nhầm firmware Stock của `SM-G996B` qua Odin/Heimdall vào `SM-G996N`, máy sẽ **từ chối flash (lỗi model/binary)** hoặc lỗi modem/Wi-Fi.
