# Runbook Cài đặt Chuẩn trên macOS Apple Silicon (`SM-G996N` / `t2s`)

Quy trình cài đặt đã được **kiểm chứng thực tế trên máy Mac Apple Silicon (`arm64`) + Galaxy S21+ 5G Hàn Quốc (`SM-G996N`, Binary `C`, Bootloader `G996NKSSCHZA9`)**, thay thế hoàn toàn quy trình cũ từng gây lỗi timeout USB và hỏng `/vendor/etc/vintf/manifest.xml`.

---

## 1. Quy tắc An toàn Sống còn (Bắt buộc đọc trước khi Flash)

1. **Chống hạ cấp Binary `C` (`Bit 12`)**: Máy đang ở Bootloader `G996NKSSCHZA9` (ký tự thứ 5 từ phải sang là **`C`**). Mọi bản Stock Firmware dùng để cứu máy bắt buộc có Binary **`>= C`**.
2. **Công cụ Download Mode trên macOS Apple Silicon**:
   - **KHÔNG dùng `OdinMac`** (`Heimdall v1.4.2` bên trong bị lỗi `libusb -7` timeout trên Apple Silicon).
   - Dùng **`./tools/Heimdall-v2/build/bin/heimdall`** (`v2.2.2` đã vá cho macOS).
   - **CẤM TUYỆT ĐỐI**: `heimdall flash --MISC` (gây `SECURE CHECK FAIL : (MISC)`) và cờ `--resume` (làm hỏng session USB).
   - *Lưu ý bình thường trên macOS*: Sau dòng `... upload successful` và `Ending session... Rebooting device...`, `Heimdall-v2` có thể in `ERROR: Failed to receive reboot confirmation!` và trả về mã thoát `1` do điện thoại ngắt USB tức thì để khởi động lại — **đây là flash thành công**.
3. **CẤM chạy `multidisabler-samsung.zip` khi `/vendor` chưa nới dung lượng**:
   - Trên Stock One UI 7 (`HZA9`), `/vendor` đầy **100% (`0 B` trống)**. Chạy `multidisabler-samsung.zip` (`sed -i` trực tiếp) sẽ **cắt cụt `/vendor/etc/vintf/manifest.xml` và `fstab.exynos2100` về 0 byte**, làm chết toàn bộ 4 camera (`Number of camera devices: 0`) và gây bão crash `SIGABRT` ở 5 dịch vụ HAL!
4. **Luôn đối chiếu SHA-256 Readback**: Khi ghi `boot`, `vendor_boot`, `dtbo` bằng `dd` trong TWRP, luôn đọc ngược đúng kích thước byte của file ảnh và so khớp `sha256sum` trước khi `reboot`.

---

## 2. Nhánh Khuyên dùng cho Máy Chính: Cài **UN1CA (One UI 8 / Android 16)**

> [!TIP]
> Vì máy đã mở khóa Bootloader (`Knox 0x1`), **UN1CA** là ROM tốt nhất cho `SM-G996N`: nhận đủ vân tay siêu âm `QBT2600`, 4 camera, VoLTE Hàn/Việt, 120Hz, Galaxy AI, SELinux Enforcing và tích hợp sẵn bản vá 13 firmware blob riêng của `SM-G996N`.

1. Nếu trước đó đã từng sửa `/vendor` hoặc xóa `product` để cài GSI: **khôi phục lại phân vùng `super` sạch** từ bản Stock `AP_G996NKSSCHZA9...tar.md5` (hoặc flash lại Stock Binary C rồi cài TWRP).
2. Vào **TWRP `3.7.1_12-0-t2s`**, đẩy gói cài đặt UN1CA:
   ```bash
   adb push UN1CA_sixteen_t2s.zip /sdcard/
   ```
3. Trong TWRP: **Wipe → Format Data → `yes`** → **Install** file `UN1CA_sixteen_t2s.zip` → Reboot System. *(UN1CA tự quản lý phân vùng logic trong `super`, kernel `xfwdrev` và bản vá `G996N`)*.

---

## 3. Nhánh Thực nghiệm: Quy trình 6 Bước Cài **ColorOS 15 GSI** Chuẩn Sạch

### Bước 0 — Chuẩn bị & Xác minh bộ ảnh trên Mac
Đảm bảo các file sau đã sẵn sàng và vượt qua bài kiểm tra toàn vẹn:
```bash
cd "<repo-root>"
./scripts/build_coloros_fix_module.sh
./scripts/install_coloros_bundle.sh --verify-images
```
*(Kiểm tra `AVB0` trên `vbmeta_disabled_clean.img`, `VNDRBOOT` + `androidboot.enforcing=0` trên `vendor_boot_noproduct_perm.img`, `ANDROID!` trên `boot_noproduct_perm_magisk.img` < 64 MiB, và `coloros15_system.img`)*.

### Bước 1 — Flash TWRP & `vbmeta_disabled` từ Download Mode
Đưa máy vào Download Mode (`Vol Up + Vol Down + cắm cáp USB`), giải nén `recovery.img` từ `downloads/twrp-3.7.1_12-0-t2s.tar` nếu cần, rồi flash bằng `Heimdall-v2`:
```bash
./tools/Heimdall-v2/build/bin/heimdall detect
./tools/Heimdall-v2/build/bin/heimdall flash \
  --RECOVERY recovery.img \
  --VBMETA downloads/vbmeta_disabled_clean.img \
  --VBMETA_SYSTEM downloads/vbmeta_system_stock_backup.img \
  --no-reboot
```
Nhấn giữ **Vol Down + Power (~7s)** tắt màn hình, chuyển tay giữ ngay **Vol Up + Power** để vào thẳng **TWRP**.

### Bước 2 — Xóa `product`, Nới rộng `vendor` (`+64 MiB`) + `system` & Flash GSI qua `fastbootd`
Từ TWRP chọn **Reboot → Fastboot** (vào `fastbootd` userspace), sau đó chạy trên Mac:
```bash
./scripts/install_coloros_bundle.sh --flash-fastbootd
fastboot reboot recovery
```
Lệnh này tự động:
1. Kiểm tra `is-userspace=yes` (chặn nhầm bootloader).
2. `delete-logical-partition product` (giải phóng ~1.3 GiB trong `super` và triệt tiêu nguồn xung đột `/product`).
3. `resize-logical-partition vendor` thêm `+64 MiB` (tránh lỗi hết chỗ trên `/vendor`).
4. `resize-logical-partition system` đủ chứa `coloros15_system.img` (`7.70 GiB`) + đệm 64 MiB, rồi `fastboot flash system`.

### Bước 3 — Vá phẫu thuật `/vendor` an toàn trong TWRP (Thay thế `multidisabler`)
Khi máy đã vào lại TWRP (`adb get-state` = `recovery`), chạy:
```bash
./scripts/install_coloros_bundle.sh --prep-vendor-twrp
```
Script thực hiện theo đúng thứ tự an toàn:
1. `e2fsck -fy` + `resize2fs` trên `/dev/block/mapper/vendor` và kiểm tra dung lượng trống **`>= 16 MiB`** trước khi chạm vào file.
2. **Backup nguyên bản** `/vendor/etc/vintf/manifest.xml` và `/vendor/etc/fstab.exynos2100` về `downloads/vendor_backups/` trên Mac (bảo toàn 100% HAL Camera `ISehCameraProvider@4.0`, `configstore`, `snap`).
3. Comment dòng `product` (chặn lỗi symlink loop `ELOOP`) và gỡ cờ `fileencryption=` trong `/vendor/etc/fstab.exynos2100`.
4. Đổi `mremap: arg3 == 3` → `mremap: 1` trong `/vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy` (chặn crash `SIGSYS` làm treo bộ nhớ trong).
5. Nhân bản `vendor_sepolicy.cil → vendor_sepolicy_debug.cil` và `plat_pub_versioned.cil → plat_pub_versioned_debug.cil` (`0644`, `u:object_r:vendor_configs_file:s0`) — bắt buộc để vượt qua `oplus_selinux.cpp` khi mở khóa bootloader.
6. Dọn sạch file tạm debug và xóa trắng vùng scratch `misc@8KiB..1MiB` (giữ nguyên BCB `0..8KiB`).

### Bước 4 — Nạp Kernel `Chiclet v5.5.2` (Permissive + Magisk `v31.1`) kèm Readback SHA-256
Vẫn trong TWRP, chạy:
```bash
./scripts/install_coloros_bundle.sh --flash-kernel-twrp
```
*(Ghi `dtbo.img`, `vendor_boot_noproduct_perm.img` đã bỏ `product` + thêm `androidboot.enforcing=0`, và `boot_noproduct_perm_magisk.img` đã vá nhị phân `sel_write_enforce` `e8079f1a → e8031f2a` + tích hợp Magisk `v31.1`, kèm đối chiếu `sha256sum` 100% trước khi cho phép reboot)*.

> **Nếu tự build lại ảnh `boot` từ đầu**: Sau khi patch bằng Magisk trên thiết bị (`BOOTMODE=true KEEPVERITY=true sh boot_patch.sh boot.img`), luôn giải nén kiểm tra lại kernel bên trong để chắc chắn patch `sel_write_enforce` (`e8031f2a`) không bị ghi đè, vì `sboot` Samsung luôn ép `androidboot.selinux=enforcing` trên `/proc/cmdline`.

### Bước 5 — Format `/data` sang `f2fs` & Khởi động lần đầu
1. Trong TWRP: **Wipe → Format Data → gõ `yes`** (đảm bảo `/data` là `f2fs` sạch không mã hóa).
2. Chọn **Reboot → System** (lần boot đầu mất khoảng 2–4 phút).

### Bước 6 — Cài Module AIO Fix `v1.2` & Hậu kiểm sau khi lên màn hình chính
Sau khi vào ColorOS, bật **Gỡ lỗi USB (USB Debugging)** (hoặc nếu kẹt OOBE nhưng đã nhận ADB thì chạy lệnh dưới ngay):
```bash
# Đẩy gói cài đặt hậu kỳ vào /sdcard/ColorOS_Install/
./scripts/install_coloros_bundle.sh --push-postboot

# Cài app Magisk + nạp module AIO Fix v1.2 qua CLI root
adb install -r downloads/Magisk-v31.1.apk
adb shell "su -c 'magisk --install-module /sdcard/ColorOS_Install/ColorOS-S21Plus-t2s-AIO-Fix-v1.2.zip'"
adb reboot
```
Sau khi máy khởi động lại (`sys.boot_completed=1`), áp dụng trọn bộ sửa lỗi runtime (tắt `com.android.se` chống crash-loop 550ms, ép 120Hz, gỡ tường lửa GMS, kiểm tra VINTF & Camera):
```bash
./scripts/coloros_adb_fix.sh --all --apply
./scripts/s21plus_adb_audit.sh
```

---

## 4. Cứu máy / Khôi phục về Stock One UI 7.0 (`G996NKSSCHZA9`, Binary C)

1. Đưa máy vào **Download Mode** (`Giữ Vol Up + Vol Down + cắm cáp USB`).
2. Dùng **Windows 11 ARM (VMware Fusion) + Odin3 v3.14.4** *(an toàn nhất khi nạp `super.img` > 8 GB)* hoặc `Heimdall-v2` từ gói firmware chính hãng **`SM-G996N` Binary `C` (`G996NKSSCHZA9`)**:
   - **BL**: `BL_G996NKSSCHZA9...tar.md5`
   - **AP**: `AP_G996NKSSCHZA9...tar.md5` *(khôi phục lại bảng phân vùng `super` gồm đầy đủ `system`, `vendor`, `product`, `odm` gốc!)*
   - **CP**: `CP_G996NKOSCHZA5...tar.md5`
   - **CSC**: `CSC_OKR_G996NOKRCHZA9...tar.md5` *(bắt buộc dùng `CSC_...`, không dùng `HOME_CSC`)*.
