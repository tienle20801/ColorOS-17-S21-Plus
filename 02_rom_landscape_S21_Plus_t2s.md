# Toàn cảnh ROM cho Samsung Galaxy S21+ 5G (`t2s` / `SM-G996N`)

Tổng hợp đầy đủ các nhóm ROM hiện có cho S21+ Exynos 2100 (`t2s`) và mức độ tương thích với biến thể Hàn Quốc **`SM-G996N` (Binary C)**.

---

## 1. Bảng so sánh tổng quan các lựa chọn ROM

| Dòng ROM / Dự án | Nền tảng | Hỗ trợ `SM-G996N` | Vân tay siêu âm (`QBT2600`) | VoLTE / Gọi điện | Camera đa ống kính | Mức độ ổn định |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Stock One UI 7.0 (`G996NKSSCHZA9`)** | Android 15 · One UI 7 | Chính hãng | Hoạt động 100% | Hoạt động 100% | Hoạt động 100% | Tuyệt đối (Knox `0x0`) |
| **UN1CA** (`salvogiangri/UN1CA`, nhánh `sixteen`) | Android 16 · One UI 8 (S22 base) | **Có patch riêng 13 blob `SM-G996N`** | Hoạt động | Hoạt động | Hoạt động (cần patch raw camera có sẵn) | **Cao nhất** trong nhóm Port One UI |
| **BeyondROM** (XDA `G996B/N`) | Stock One UI (debloated) | Có (`G996B/N`) | Hoạt động | Hoạt động | Hoạt động | **Rất cao** (sát Stock nhất) |
| **ExtremeROM Nexus** (`ExtremeXT/ExtremeROM`) | Android 15 · One UI 7 (S24 FE base) | Có (`t2s`) | Hoạt động | Hoạt động | Hoạt động | **Đã EOL từ `2026-01-04`** (ngừng cập nhật) |
| **Elite UI / NOVA UI / Project-Berkyt** | One UI Port (7 / 8+) | Tùy bản (cần check CSC `N`) | Hoạt động | Hoạt động | Hoạt động | Khá (tùy bản build) |
| **LineageOS 22.1 / 23.2** (Unofficial `t2s`) | Android 15 / 16 · AOSP | Có (`t2s`) | Tùy build tree | **Cần `voLTE-exynos` (`PhhIms`)** | GCam / Aperture | Khá (dành cho thích AOSP) |
| **AOSP / LineageOS GSI** (TrebleDroid + `HariKernel`) | Android 14–16 GSI | Qua `t2s` vendor | Thường hỏng hoặc chập chờn | **Cần `voLTE-exynos`** | Giới hạn, cần GCam | Trung bình (cần nhiều patch) |
| **ColorOS 14 / 15 / 16 GSI** (MysticGSI / NipponGSI) | ColorOS GSI (OPPO/OnePlus dump) | **Đã boot thực nghiệm (`PLM110` 15.0.2)** | **Không hoạt động** (`QBT2600` HAL đóng) | **Không có mặc định** (`SHANNON5123AP`) | **Văng app gốc; mất cả GCam nếu cụt `vintf/manifest.xml`** | **Rất thấp / Chỉ PoC** (cần vá kernel Permissive + tắt `com.android.se`) |

> [!NOTE]
> **`ArtisanROM/ArtisanROM`** (dự án kế nhiệm tách từ cộng đồng UN1CA/ExtremeROM) hiện tại trên nhánh `sixteen-qpr2` chỉ liệt kê các máy **Exynos 990** (`c1s`, `c2s`, `r8s`, `x1s`, `y2s`, `z3s`), **không hỗ trợ `t2s` (Exynos 2100)**.

---

## 2. Chi tiết từng nhóm ROM cho S21+ (`t2s` / `SM-G996N`)

### A. ColorOS trên Galaxy S21+ (Thực tế kỹ thuật)
1. **Không có ColorOS Port build riêng cho Exynos 2100**:
   * Dự án nổi bật như `toraidl/coloros_port` (ColorOS/OxygenOS 14–17) chỉ hỗ trợ các máy **Qualcomm Snapdragon của OnePlus** (8/8T/9/Ace 3V...).
   * Lý do: ColorOS gắn chặt với framework `Oplus` (OplusGraphics, OplusCamera, HeyTap, RIL/IMS Qualcomm/MediaTek), rất khó port thẳng lên cây thiết bị Samsung Exynos vốn dùng HAL đóng (`ISeh*`, `SHANNON5123AP`, Mali, `QBT2600`).
2. **Cách duy nhất chạy ColorOS trên S21+ là ColorOS GSI**:
   * Dùng ảnh `system.img` chuẩn `arm64_ab` (dựng bằng công cụ như *ErfanGSIs*, *MysticGSI*, *NipponGSI*, *OEM-GSI-Builder*) flash lên phân vùng `system` bên trong `super` của S21+, chạy trên nền `/vendor` Android 11 của Samsung.
   * Vì `super` của `SM-G996N` rộng **10.64 GiB**, về dung lượng thì chứa được `system.img` ColorOS (sau khi format/resize qua TWRP/fastbootd). Tuy nhiên các xung đột HAL sẽ phát sinh — xem toàn bộ cách xử lý tại [03_coloros_bugs_and_fixes_S21_Plus.md](03_coloros_bugs_and_fixes_S21_Plus.md).

### B. Nhóm One UI Custom ROM (Ổn định & đáng dùng nhất trên `SM-G996N`)
1. **UN1CA** (`https://github.com/salvogiangri/UN1CA`, nhánh `sixteen`)
   * **Nền**: Firmware Galaxy S22 (Android 16 / One UI 8), định dạng `EROFS`.
   * **Tương thích `SM-G996N`**: Có sẵn `target/t2s` và module patch riêng `target/t2s/patches/variants` chuyển đổi đúng 13 file firmware `SM-G996N` (audio, NPU, camera `is_rta.bin`, NFC `libsn100u_fw.so`, Wi-Fi `nvram.txt_*`) + thêm rule SELinux `vendor_sepolicy.cil`.
   * **Tính năng**: Đầy đủ Galaxy AI (Audio Eraser, Photo/Writing/Note/Transcript Assist, Now Brief), Live Blur, Adaptive Refresh Rate 48–120Hz, KnoxPatch, BluetoothLibraryPatcher, TrickyStore/PIF, Hide My Applist, ghi âm cuộc gọi CSC, cập nhật OTA tích hợp.
2. **BeyondROM** (XDA S21 series `G996B/N`)
   * Xây trực tiếp trên firmware Stock Samsung `t2s`, lọc bloatware nhẹ nhàng, giữ nguyên camera/vân tay/sóng ổn định nhất nếu không muốn mạo hiểm với bản port từ máy khác.
3. **ExtremeROM Nexus** (`https://github.com/ExtremeXT/ExtremeROM`, nhánh `fifteen`)
   * One UI 7 (S24 FE base) hỗ trợ `t2s`, tích hợp kernel của `xfwdrev`. **Lưu ý: Đã ngừng phát triển (EOL) từ ngày 04/01/2026**, chỉ nên tham khảo hoặc tải bản cuối nếu không muốn lên One UI 8.
4. **Elite UI / NOVA UI / Project-Berkyt** (XDA `t2s`)
   * Các bản port One UI 7 / 8 khác trên XDA. Khi dùng cho `SM-G996N` cần kiểm tra changelog xem tác giả đã gộp patch `SM-G996N` từ UN1CA chưa để tránh mất âm thanh/Wi-Fi/NFC.

### C. Nhóm AOSP / LineageOS & Recovery / Kernel cho `t2s`
* **Custom Recovery**:
  * **TWRP `t2s` của `afaneh92`** (`https://github.com/afaneh92/android_device_samsung_t2s`): Hỗ trợ cả `SM-G996B` và `SM-G996N`. Luôn flash kèm `vbmeta_disabled` và chạy `multidisabler` để giải mã/bỏ mã hóa FBE.
* **Custom Kernel cho Exynos 2100 (`t2s`)**:
  * **`xfwdrev/android_kernel_samsung_ex2100`** (cập nhật tới 11/2026): Kernel upstream dùng cho One UI port (`UN1CA`, `ExtremeROM`).
  * **`ChicletKernel v5.5.2` (`5.4.302`)**: Đã kiểm chứng thực tế boot được **ColorOS 15 GSI** trên `SM-G996N` khi kết hợp bỏ `/product` (`ELOOP`), thêm `androidboot.enforcing=0` và vá nhị phân `sel_write_enforce` (`e8079f1a → e8031f2a`) để vượt qua `sboot` ép `androidboot.selinux=enforcing`.
  * **`haridhayal11/android_kernel_samsung_exynos2100` (`HariKernel`)**: Kernel cho AOSP/TrebleDroid GSI (với ColorOS 15 GSI trên nền bootloader Binary C vẫn phải xử lý `/product` ELOOP, `*_debug.cil` và SELinux `sboot`).
* **LineageOS Unofficial**:
  * Cây thiết bị/vendor cộng đồng: `Exynos-2100/android_device_samsung_t2s` (`lineage-22.1`), `Pandaispro/proprietary_vendor_samsung_t2s` (`lineage-23.2`).
  * **Bắt buộc lưu ý khi dùng AOSP/LineageOS tại Việt Nam**: Máy Hàn `SM-G996N` trên ROM AOSP mất VoLTE gốc của Samsung (`ISehChannel/imsd`), cần cài module **`zombienerd8000/voLTE-exynos`** (`PhhIms` + `AudioModeHelper`) nếu không gọi thoại sẽ bị rớt hoặc mất mic.

---

## 3. Khuyến nghị lựa chọn theo nhu cầu

| Mục tiêu sử dụng | Nên chọn gì? | Lý do |
| :--- | :--- | :--- |
| **Dùng làm máy chính, app ngân hàng VN, Samsung Pay/Pass, giữ nguyên giá trị máy** | **Giữ Stock One UI 7.0 (`G996NKSSCHZA9`)** | Knox vẫn là `0x0`. Một khi unlock bootloader sẽ mất Knox vĩnh viễn không khôi phục được. |
| **Đã mở khóa Bootloader (`Knox 0x1`), muốn ROM mượt ổn định làm máy chính** | **UN1CA (One UI 8 / Android 16)** hoặc **BeyondROM / Stock Binary C** | Có patch chuẩn cho 13 blob `SM-G996N`, nhận đủ vân tay siêu âm `QBT2600`, 4 camera, VoLTE và giữ SELinux Enforcing. |
| **Nghiên cứu kỹ thuật / trải nghiệm ngắn hạn giao diện ColorOS** | **ColorOS 15 GSI + `ChicletKernel v5.5.2` (vá Permissive) + `AIO-Fix v1.2`** | Làm đúng theo [04_macos_flashing_and_backup_guide.md](04_macos_flashing_and_backup_guide.md), tuyệt đối không chạy `multidisabler-samsung.zip` khi `/vendor` đầy. |
