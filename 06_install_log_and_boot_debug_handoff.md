# Báo cáo Post-Mortem Bring-up & Chẩn đoán ColorOS 15 GSI (`SM-G996N` / `t2s`)

> **Cập nhật hoàn tất**: `2026-12-06 22:35 +07`  
> **Thư mục làm việc (macOS Apple Silicon `arm64`)**: `<repo-root>`  
> **Thiết bị mục tiêu**: Samsung Galaxy S21+ 5G bản Hàn (`SM-G996N` / `t2s` / `t2sksx`), Serial ADB `<DEVICE_SERIAL>`  
> **Trạng thái cuối**: **Đã giải quyết dứt điểm chuỗi bootloop và boot lên ColorOS 15.0.2 (`PLM110_15.0.2.501(CN01)`)**, đồng thời phát hiện nguyên nhân gốc khiến Camera nhận `0` thiết bị và hệ thống quá tải (`load ~18`, tự reboot `RPON`).

---

## 0. Tổng kết Kết quả Giải phẫu Sau Khi Boot Thành Công (`21:15 – 22:35 +07`)

1. **Giải mã trọn vẹn 3 Boot Blockers bằng logger ELF64 `O_SYNC` (`kmsg_osync` → `misc@8KiB`)**:
   - **Blocker A (`/product` Symlink `ELOOP`)**: Đã xử lý bằng cách xóa logical partition `product` và comment `product` trong `fstab.exynos2100` trên cả `/vendor`, `vendor_boot` và `boot`.
   - **Blocker B (`Missing /vendor/etc/selinux/vendor_sepolicy_debug.cil`)**: Khi bootloader mở khóa (`verifiedbootstate=orange`), `oplus_selinux.cpp` trong `/system/bin/init` của ColorOS 15 bắt buộc nạp `vendor_sepolicy_debug.cil` và `plat_pub_versioned_debug.cil` → nhân bản từ 2 file `.cil` gốc với quyền `0644`, nhãn `u:object_r:vendor_configs_file:s0`.
   - **Blocker C (`sboot` ép cứng `androidboot.selinux=enforcing` làm sập lúc `~3.3s`)**: Samsung `sboot` luôn chèn `androidboot.selinux=enforcing` vào cuối `/proc/cmdline`. Xử lý triệt để bằng `androidboot.enforcing=0` trong `vendor_boot_noproduct_perm.img` kết hợp vá nhị phân hàm `sel_write_enforce` (`e8079f1a` → `e8031f2a`) trong `boot_noproduct_perm.img` rồi patch Magisk `v31.1` trên máy (`boot_noproduct_perm_magisk.img`).
2. **2 Lỗi Post-Kernel (`SurfaceFlinger` & RRO Overlay)**:
   - Bỏ `debug.sf.high_fps_*_phase_offset_ns=0` khỏi `system.prop` để chặn vòng lặp `SurfaceFlinger` `LOG(FATAL)`.
   - Thêm `<application android:hasCode="false" />` vào `AndroidManifest.xml` của `ColorOST2sOverlay.apk` → overlay kích hoạt `[x]` thành công (`logs/final_coloros15_audit.txt`).
3. **2 Nguyên nhân gốc gây lỗi Nặng Sau Boot (Phát hiện qua kiểm tra sống lúc `22:28 – 22:31`)**:
   - **Bão crash Java `com.android.se` mỗi 550ms (~108 lần/phút)**: `SecureElementService.onCreate` ném `IllegalArgumentException: VINTF declaration error`, đẩy `load average` lên `18.14` và kéo sập `system_server` / watchdog `RPON` → đã tích hợp lệnh disable tự động trong `ColorOS-S21Plus-t2s-AIO-Fix-v1.2.zip` và `scripts/coloros_adb_fix.sh --fix-se-crash`.
   - **Mất sạch Camera (`Number of camera devices: 0`) & Bão `SIGABRT` 5 HAL native**: Do bước đầu chạy `multidisabler-samsung.zip` khi `/vendor` đầy `100%` (`0 B` trống) làm cụt `/vendor/etc/vintf/manifest.xml`, bản dựng lại thủ công (`25 HALs`) bị thiếu `vendor.samsung.hardware.camera.provider@4.0`, `camera.provider@2.6`, `vendor.samsung_slsi.hardware.configstore@1.0`, `snap` và `securesnap`. Hậu quả là `sec-camera-provider-4-0`, `configstore@1.0-service`, `snap-service`, `securesnap-service` liên tục `SIGABRT` mỗi 5 giây. Quy trình mới trong `scripts/install_coloros_bundle.sh` đã loại bỏ hoàn toàn `multidisabler-samsung.zip` và bắt buộc nới `vendor` + backup `vintf/manifest.xml` trước khi vá.

---

## 1. Hồ sơ Trạng thái Giữa Quá trình Debug (`2026-12-06 20:07 +07` — Lưu trữ đối chiếu)

- **Mục tiêu cuối cùng**:
  - Cài đặt **ColorOS 15 GSI** (`Coloros-OP5E05L1-15-AB-20250917-MysticGSI.zip` → `coloros15_system.img`, `7.70 GiB`, Android 15 / SDK 35 / OPlus API `36` / `PLM110_11.A.20_0200_202508120114`) lên `SM-G996N` (`t2s`) trên nền Vendor One UI 7 (`HZA9`, Android 11 / `VNDK 30`) + kernel phù hợp.
  - Tự động hóa tối đa qua USB từ macOS, **không cần backup dữ liệu người dùng**, **không cần VoLTE**.
  - Boot vào ColorOS 15 thành công, dọn dẹp file debug tạm, cài Magisk + module `dist/ColorOS-S21Plus-t2s-AIO-Fix-v1.1.zip` + chạy `scripts/coloros_adb_fix.sh --apply` và kiểm chứng post-boot bằng `scripts/s21plus_adb_audit.sh`.
- **Trạng thái hiện tại của máy**:
  - **Chưa boot được vào ColorOS 15**: Kernel `5.4.302-ChicletKernel-UPSTREAM-v5.5+` (`ChicletKernel v5.5.2`) boot qua `sboot` sạch, load đủ `269` module `.ko`, `FirstStageMount` chạy và **đã mount thành công `/metadata`** (cùng `/system`, `/vendor`, `/odm`), nhưng quá trình `init` bị lỗi nghiêm trọng ngay trước `early-init` và gọi `reboot("bootloader")`, đẩy máy về **Samsung Download Mode (`04e8:685d`, `ODIN MODE (by PARAM Download)!`)**.
  - Bản `boot_noproduct_streamdbg.img` đã được flash và đã chạy qua một lần boot (ghi stream `/dev/kmsg` vào `misc@8KiB..1MiB` — blocks `2..255` với `bs=4096`), nhưng máy vẫn rơi vào Download Mode.
  - Ở phiên gốc đã tạo thêm `downloads/chiclet_v552/boot_jump_twrp.img` (kèm binary `reboot_recovery` `177` B) để có thể nhảy thẳng vào TWRP tự động đọc `misc` mà không chạm vào vùng log `misc`. **Lưu ý kiểm tra trạng thái thực tế USB/ADB trước khi thao tác** vì có thể phiên khác đang chạy song song hoặc vừa flash.

---

## 2. Dữ liệu Phần cứng, Phân vùng & Trạng thái Đã Flash

### 2.1. Thông số gốc trước khi can thiệp (từ `device_audit_2026-12-06.txt`)

| Hạng mục | Giá trị thực tế |
| :--- | :--- |
| **Model / Codename / Name** | `SM-G996N` / `t2s` / `t2sksx` (`SM-G996NZVELUC`, `sales=LUC`, `multi_csc=OKR`) |
| **SoC / Modem / Baseband** | `exynos2100` / `SHANNON5123AP` / `G996NKOSCHZA5` |
| **SIM / eSIM** | `slots=1` / `euicc=0` |
| **ROM gốc ban đầu** | Stock One UI 7.0 (`70000`), Android 15 (SDK 35), Build `AP3A.240905.015.A2.G996NKSSCHZA9`, Patch `2026-01-01` |
| **Bootloader / Binary** | `G996NKSSCHZA9` (Binary/Bit = `C`), KG `Completed / 00` |
| **Vendor / VNDK gốc** | Android 11 (API `30`, VNDK `30`, `ro.product.first_api_level=30`) |
| **Kernel Stock gốc** | `5.4.242-30958140-abG996NKSSCHZA9` (`CONFIG_BPF=y`, `BPF_SYSCALL`, `BPF_JIT`, `F2FS_FS`, `F2FS_FS_COMPRESSION`, `F2FS_SEC_ENC_STRICT_MODE`, `OVERLAY_FS`, `EROFS_FS`, `EROFS_FS_XATTR`, `EROFS_FS_ZIP`) |
| **RAM / Super** | `MemTotal: 7373728 kB` (~8 GB) · `super` (`sda28`): `11161600 KiB` (`10.64 GiB`) |
| **Màn hình / Sensor / Vân tay** | `1080 x 2400` (120/96/60/48Hz), `TMD4912` Light/Proximity, `QBT2600` (Qualcomm Ultrasonic FOD) |

### 2.2. Ánh xạ Block Device UFS trên `t2s`

| Phân vùng | Device Node | Major : Minor / Ghi chú |
| :--- | :--- | :--- |
| `efs` | `/dev/block/sda1` | Giữ nguyên, không đụng |
| `sec_efs` | `/dev/block/sda2` | Giữ nguyên, không đụng |
| `dtbo` | `/dev/block/sda11` | `8,388,608` B (8 MiB) |
| `boot` | `/dev/block/sda13` | `67,108,864` B (64 MiB) |
| `vendor_boot` | `/dev/block/sda14` | `67,108,864` B (64 MiB) |
| `recovery` | `/dev/block/sda15` | `59 MiB` TWRP |
| `misc` | `/dev/block/sda20` | `259 : 4`, `1,048,576` B (1 MiB). **Block 0..1 (offset `0..8191`) là BCB; block 2..255 (`8KiB..1MiB`) dùng làm vùng scratch log kmsg** |
| `vbmeta` | `/dev/block/sda23` | Verified Boot metadata |
| `vbmeta_system` | `/dev/block/sda24` | `65,536` B |
| `super` | `/dev/block/sda28` | `dm-0=system`, `dm-1=vendor`, `dm-2=odm`, `dm-3=product` (trong TWRP) |
| `cache` | `/dev/block/sda31` | `259 : 15`, `ext4` |
| `userdata` | `/dev/block/sda34` | `f2fs` |

### 2.3. Trạng thái hiện tại của từng phân vùng trên thiết bị

| Phân vùng | Tình trạng đã flash / chỉnh sửa | Chi tiết kỹ thuật & Lưu ý |
| :--- | :--- | :--- |
| `system` (`dm-0`) | **ColorOS 15 GSI** (`coloros15_system.img`, `7.70 GiB`) | Flash qua `fastbootd`. `ext4` (`has_journal ext_attr resize_inode ...`, 4K block). `/system/bin/init` (`3,632,440` B, ELF64 dynamic, `/system/bin/bootstrap/linker64`, Android 35). Có symlink `/product -> /system/product`, `/system_ext -> /system/system_ext`, thư mục `my_bigball`, `my_carrier`, `my_company`, `my_engineering`, `my_heytap`, `my_manifest`, `my_preload`, `my_product`, `my_region`, `my_reserve`, `my_stock`. |
| `vendor` (`dm-1`) | **One UI 7 `HZA9` Android 11 Vendor (đã vá)** | `ext4` (`plat_sepolicy_vers.txt = 30.0`, `ro.product.first_api_level=30`). Đã nới `+32 MiB` trống, `vintf/manifest.xml` (25 HALs), `mremap: 1`, `/vendor/etc/fstab.exynos2100` (`2590` B, đã comment `product`). **CÒN FILE DEBUG TẠM `/vendor/etc/init/zz_dbg_kmsg.rc` (`433` B) — PHẢI XÓA SAU KHI DEBUG XONG.** |
| `odm` (`dm-2`) | **Stock `odm`** | `ext4` (`32` inodes, còn `9` free). Chứa `/odm/etc/selinux/precompiled_sepolicy` (`1,013,178` B) với `.plat_sepolicy_and_mapping.sha256` = `ce604792a5d11583da397cdeed1a82a7ca4871b12b626997ca4d7032b0e74078` (khác với `/system/etc/selinux/plat_sepolicy_and_mapping.sha256` = `e2c5aa9bbfbd575b0c0d52f3c3a5c9d5bd7d593e2f0d689a27b1406b4e734a86`). Không có `odm_sepolicy.cil`. |
| `recovery` | **TWRP `3.7.1_12-0`** | `twrp-3.7.1_12-0-t2s.tar`. ADB recovery hoạt động đầy đủ; `sys/fs/selinux/policyvers` của kernel TWRP = `31`. |
| `vbmeta` | **Disabled Clean** | `vbmeta_disabled_clean.img` (`AVB0`, `alg=0`, `flags=0x03`, `VERIFICATION_DISABLED bit is set`). |
| `vbmeta_system` | **Stock Restored** | `vbmeta_system_stock_backup.img` (`65,536` B). |
| `dtbo` | **ChicletKernel v5.5.2** | `downloads/chiclet_v552/dtbo.img`. |
| `vendor_boot` | **ChicletKernel v5.5.2 (đã bỏ `product`)** | `downloads/chiclet_v552/vendor_boot_noproduct.img` (`10,588,160` B, SHA-256 `ed07d972dae54461ca9bca5b9d88fc20c5b1cd60a17d052d2047f2f8783b649a`, `VNDRBOOT` v3, `page=4096`, `dtb_sz=389940`, `287` cpio entries, `cmdline = b'selinux=permissive loop.max_part=7'`, đã comment `product` trong `first_stage_ramdisk/fstab.exynos2100` & `fstab.exynos2100`). |
| `boot` | **Debug Stream (`boot_noproduct_streamdbg.img`)** | `27,799,552` B, SHA-256 `d8e4b563ad4ba308cf0a5699f5f939db14d0bc44cd250a6349e9e1fa24cc9af6` (đã verify readback 100% trong TWRP trước khi reboot). Boot Image v3, gzip ramdisk `16` entries, `init` wrapper (`init_streamdbg.sh`), `init.real` (`1,502,328` B, patch `\x00bootloader\x00` → `\x00recovery\x00\x00\x00`), `bin/busybox` (`1,710,600` B), `cmdline = androidboot.selinux=permissive loop.max_part=7 androidboot.init_fatal_reboot_target=recovery`. |
| `userdata` | **Clean `f2fs` + Staged files** | Đã format `f2fs`, đã copy sẵn 6 file post-boot vào `/data/media/0/ColorOS_Install/`. |
| `metadata` | **Clean `ext4`** | UUID `e4df4b93-1d23-4e33-b064-8af01b15d2ee`, `8192` blocks/inodes, `e2fsck`: clean. `Last mount time` ghi nhận `Sun Dec 6 06:49:18 2026` (CST = `19:49:18 +07`), `Mount count: 13`. |
| `misc` | **Chứa stream kmsg debug** | Block `2..255` (`8KiB..1MiB`) đang giữ output từ `boot_noproduct_streamdbg.img` (chưa dump ra file do máy rơi về Download Mode). |

---

## 3. Danh mục File Backup, Image, Log & Công cụ trong Workspace

### 3.1. File Backup gốc của máy (`downloads/`)

| File | Kích thước | Mô tả |
| :--- | :--- | :--- |
| `downloads/t2s_backup.pit` | `8.0K` | Bảng phân vùng PIT gốc |
| `downloads/boot_harikernel_magisk_backup.img` | `64M` (`67,108,864` B) | Backup `boot` trước khi đổi kernel (HariKernel + Magisk) |
| `downloads/vendor_boot_stock_backup.img` | `64M` (`67,108,864` B) | Backup `vendor_boot` gốc (`VNDRBOOT` v3) |
| `downloads/dtbo_harikernel_backup.img` | `8.0M` (`8,388,608` B) | Backup `dtbo` |
| `downloads/vbmeta_system_stock_backup.img` | `64K` (`65,536` B) | Backup `vbmeta_system` gốc |
| `downloads/param_backup.img` | `8.0M` | Backup `param` (chứa log bootloader `DPRM_BORE`) |
| `downloads/misc_backup.img` | `1.0M` | Backup `misc` gốc |

### 3.2. Bộ cài ROM, Kernel, Recovery, Module & Công cụ

- **ROM / Kernel / Recovery / APK / ZIP** (trong `downloads/` & `dist/`):
  - `downloads/Coloros-OP5E05L1-15-AB-20250917-MysticGSI.zip` (`3.7G`, SHA-256 `c410493d45f966dde7fefed1a5ffb540aa291119f5c2fd527553d59d653ee9c2`)
  - `downloads/coloros15_system.img` (`7.7G`, SHA-256 `995e23a4038f9950730bf17e18f053884db648c8906d16b99ffda1c9d227c95a`)
  - `downloads/ChicletKernel-UPSTREAM-v5.5_t2s_VANILLA_OFFICIAL.zip` (`25,809,318` B — kernel `v5.5.2`, bản cuối trước `v6` có backport e-BPF Android 16; chứa `boot.img`, `vendor_boot.img`, `dtbo.img`, `.ko` với `vermagic=5.4.302-ChicletKernel-UPSTREAM-v5.5` + `y792_t2.bin`)
  - `downloads/HariKernel_v5.2_AOSP-GSI_t2s.zip` (`17M`, SHA-256 `683c0fa4507cded8ce744e194d59d8eb4b9f65a25a11c5de5ac603bc6ed07d46`)
  - `downloads/twrp-3.7.1_12-0-t2s.tar` (`59M`, SHA-256 `d25c26067fdb22875166162a1d7b241bc60f06d3e056ab44b41a84fc630028f8`)
  - `downloads/Magisk-v31.1.apk` / `Magisk-v31.1.zip` (`10M`, SHA-256 `89cefac0a318afa39fb3880c45c87b036c05bc1ebf02a7a715b7f8d7c26ac6e7`)
  - `dist/ColorOS-S21Plus-t2s-AIO-Fix-v1.1.zip` (`16,875` B, SHA-256 `f29938f81dc9e9fb582760030c8476a435b28668157dcb0eac88fc2d4d83c6e2`, có `ColorOST2sOverlay.apk` đã ký; bản copy ở `downloads/` kích thước `16K`)
  - `downloads/fcmfix-coloros-13.3.apk` (`2.8M`), `downloads/google-services-firewall-cleaner_3.0.zip` (`15K`), `downloads/multidisabler-samsung.zip` (`3.5K`), `downloads/Vector-v2.2-3120-Release.zip` (`7.2M`)
- **Công cụ Flash & Scripts**:
  - `tools/Heimdall-v2/build/bin/heimdall` (`v2.2.2`, bản sửa cho macOS auto-detach + `ResponsePacket.h`)
  - `scripts/s21plus_adb_audit.sh`, `scripts/coloros_adb_fix.sh`, `scripts/build_coloros_fix_module.sh`, `scripts/install_coloros_bundle.sh`, `scripts/backup_before_unlock.sh` (đều đã pass `bash -n`)

### 3.3. Các Image Debug & File Log đã tạo (`downloads/` & `downloads/chiclet_v552/`)

- **Ảnh boot sạch đã bỏ `product`**:
  - `downloads/chiclet_v552/boot_noproduct.img` (`26,832,896` B, SHA-256 `52c53c2bcc0eb84a8809afaf9c4b5596cf78f8fdbbe08e9480fc995d34b1c316`) — `init` sạch (`1,502,328` B), giữ patched `fstab.exynos2100`, Boot v3 gzip ramdisk.
  - `downloads/chiclet_v552/vendor_boot_noproduct.img` (`10,588,160` B, SHA-256 `ed07d972dae54461ca9bca5b9d88fc20c5b1cd60a17d052d2047f2f8783b649a`).
- **Ảnh boot debug trong `downloads/chiclet_v552/`**:
  - `boot_dbg.img`, `boot_dbg2.img` (`init_dbg2.sh`), `boot_dbg3.img` (`init_dbg3.sh`), `boot_noproduct_fastdbg.img` (`init_fastdbg.sh`), `boot_noproduct_streamdbg.img` (`init_streamdbg.sh`), `boot_jump_twrp.img` (`init_jump_twrp.sh` + `reboot_recovery` `177` B ELF64 tĩnh gọi `SYS_reboot(RESTART2, "recovery")` sau `1.8s` — **không ghi vào `misc`**).
  - `busybox_arm64` (`1,710,600` B, trích từ Magisk `libbusybox.so`), `zz_dbg_kmsg.rc` (`433` B).
- **File log đã thu thập được trong `downloads/`**:
  - `downloads/chiclet_boot_kmsg_misc_full.txt` (`762,242` B, `7,730` dòng — log đầy đủ từ `boot_dbg3.img` tới `[2.697779]`).
  - `downloads/chiclet_boot_kmsg_cache.txt` (`725K`, dừng ở `[2.530735]`), `downloads/chiclet_boot_kmsg_rc.txt` (`552K`, dừng ở `[2.697779]`).
  - `downloads/last_kmsg_param_diag.txt` (`54K` — trích từ `param` `DPRM_BORE` & `BLDP`).
  - `downloads/chiclet_streamdbg_kmsg.txt`: **CHƯA ĐƯỢC TẠO** (vì `boot_noproduct_streamdbg.img` rơi về Download Mode trước khi kịp dump từ TWRP).

---

## 4. Nhật ký Quá trình Thực hiện (Tóm tắt theo trình tự)

1. **Audit & Đóng gói công cụ**: Chạy audit Stock One UI 7 (`device_audit_2026-12-06.txt`), đóng gói module `dist/ColorOS-S21Plus-t2s-AIO-Fix-v1.1.zip`, chuẩn hóa và test syntax các script ADB.
2. **Backup & Flash nền**: Unlock bootloader; lưu PIT và backup đầy đủ các phân vùng gốc (`boot`, `vendor_boot`, `dtbo`, `vbmeta_system`, `param`, `misc`). Flash `twrp-3.7.1_12-0-t2s.tar`, `vbmeta_disabled_clean.img`, khôi phục `vbmeta_system_stock_backup.img`, flash `coloros15_system.img` (`7.70 GiB`) qua `fastbootd`, format `/data` sang `f2fs`, stage 6 file post-boot vào `/data/media/0/ColorOS_Install/`, nới và vá `/vendor` (thêm 32 MiB trống, `vintf/manifest.xml` 25 HALs, `mremap: 1`, comment `product` trong `/vendor/etc/fstab.exynos2100`).
3. **Chuyển sang `ChicletKernel v5.5.2` & Chẩn đoán Bootloader**: Khi boot bị rơi thẳng về Download Mode `04e8:685d`, phân tích `param` (`last_kmsg_param_diag.txt`) xác nhận `sboot` **KHÔNG** từ chối kernel (`BLDP` báo `vbmeta: VERIFICATION_DISABLED bit is set`, `JUMP2K` chạy Linux 11–12s rồi mới nhận `SOFT, BOOTLOADER (0xd)` từ phía OS/userspace).
4. **Capture `dmesg` vòng 1 (`boot_dbg` → `boot_dbg3`)**: Dùng Magisk `busybox_arm64` ghi `dmesg` ra `misc` (`chiclet_boot_kmsg_misc_full.txt`). Xác nhận toàn bộ `269` module `.ko` (gồm `ufs-exynos-core.ko`) load thành công, `init.real` chạy `FirstStageMain()` tại `2.689s`, `SwitchRoot` sang `/first_stage_ramdisk`, rồi crash ở `FirstStageMount` do lỗi vòng lặp symlink `/product -> /system/product` (`ELOOP`).
5. **Test `secilc` & Dựng bộ ảnh bỏ `product` (`vendor_boot_noproduct.img` + `boot_noproduct.img`)**:
   - Test `secilc -c 30` (và `-c 31`) trên TWRP với các CIL của ColorOS 15 + Vendor `30.0` cho `SECILC_30_RC=0`.
   - Comment bỏ `product` trong `vendor_boot` và `boot`, thêm tạm `/vendor/etc/init/zz_dbg_kmsg.rc` (`on early-init` / `on init` / `on fs` ghi `dmesg` ra `misc@256KiB`), flash `boot_noproduct` + `vendor_boot_noproduct` (verify SHA-256) → reboot **vẫn rơi về Download Mode sau ~45s**.
6. **Capture `dmesg` vòng 2 (`boot_noproduct_fastdbg.img`, polling mỗi 20ms)**:
   - Flash qua `Heimdall-v2` từ Download Mode (`19:49:05`). Máy rơi lại Download Mode.
   - Người dùng giữ phím vào lại TWRP (`19:51:04`). Đọc `misc@64KiB` thấy `FASTDBG_TICK=62` dừng ở `[2.731966] init.real: Using Android DT directory /proc/device-tree/firmware/android/`, còn `misc@256KiB` (`zz_dbg_kmsg.rc`) hoàn toàn trống.
   - Nhưng kiểm tra `tune2fs -l /dev/block/by-name/metadata` cho thấy `Last mount time: Sun Dec 6 06:49:18 2026` (CST = `19:49:18 +07`), `Mount count: 13` → chứng minh `FirstStageMount` **ĐÃ** qua được bước mount `/metadata` nhưng chết ngay sau đó trong cửa sổ ~40ms giữa các tick!
7. **Capture `dmesg` vòng 3 (`boot_noproduct_streamdbg.img`) & Tool `boot_jump_twrp.img`**:
   - Thay polling 20ms bằng stream liên tục `dd if=/dev/kmsg of=./.sda20 bs=4096 seek=2 conv=notrunc &` + vòng `fsync` mỗi 2ms.
   - Đã patch duy nhất chuỗi `b"\x00bootloader\x00"` (offset `5312`) trong `init.real` thành `b"\x00recovery\x00\x00\x00"` (giữ nguyên `1,502,328` B) và thêm `androidboot.init_fatal_reboot_target=recovery` vào `boot` `cmdline`.
   - Smoke-test `dd if=/dev/kmsg` trên TWRP viết được `1,754,634` B tức thì (`FSYNC_RC=0`), flash `boot_noproduct_streamdbg.img` vào `boot` (verify SHA-256 readback `d8e4b563...`), chạy `adb reboot` (`20:03:50`) → sau 25s (`20:04:25`) máy **VẪN** rơi về Download Mode (`04e8:685d`) thay vì TWRP.
   - Sau đó chuẩn bị `downloads/chiclet_v552/boot_jump_twrp.img` (chứa `reboot_recovery` static ELF64 `177` B) để có thể auto-boot vào TWRP đọc `misc@8KiB..1MiB` mà không cần giữ phím cứng.

---

## 5. Tổng hợp Chi tiết Lỗi, Bằng chứng & Nguyên nhân gốc

### Lỗi 1 (Blocker chính hiện tại): `init` crash trước `early-init` và reboot về `bootloader` (Download Mode `04e8:685d`) dù đã qua `/metadata` mount

- **Bằng chứng xác nhận đã thu thập**:
  1. **Bootloader không chặn kernel**: `last_kmsg_param_diag.txt` ghi nhận `VERIFICATION_DISABLED bit is set`, cảnh báo ECDSA trên `VBMETA`/`dtbo`/`recovery` là non-fatal; `DPRM` `BORE` ghi `JUMP2K` rồi sau đó mới `SOFT, BOOTLOADER (0xd), PBL`.
  2. **269 `.ko` modules & `FirstStageMain` đều chạy tốt**:
     - `exynos-reboot.ko` đăng ký ở `0.783828s`, `sec_reboot.ko` ở `0.799087s`.
     - `FASTDBG_TICK=62` dừng ở:
       ```text
       [    2.731156] [6:      init.real:    1] init.real: init first stage started!
       [    2.731576] [6:      init.real:    1] init.real: Switching root to '/first_stage_ramdisk'
       [    2.731720] [6:      init.real:    1] init.real: [libfs_mgr]ReadFstabFromDt(): failed to read fstab from dt
       [    2.731850] [6:      init.real:    1] init.real: [libfs_mgr]Warning: unknown flag: default
       [    2.731966] [6:      init.real:    1] init.real: Using Android DT directory /proc/device-tree/firmware/android/
       ```
  3. **Đã mount được `/metadata`**: `tune2fs -l /dev/block/by-name/metadata` ghi nhận `Last mount time: Sun Dec 6 06:49:18 2026` (trùng mốc boot `boot_noproduct_fastdbg.img` lúc `19:49 +07`). Tức là `FirstStageMount` đã xử lý fstab và mount được phân vùng `/metadata` (cùng `system`, `vendor`, `odm`).
  4. **Chưa chạm tới `early-init`**: `/vendor/etc/init/zz_dbg_kmsg.rc` không hề ghi gì vào `misc@256KiB` (`seek=64`). Lỗi xảy ra trong khoảng **giữa cuối `FirstStageMain()` / chuyển giao `/system/bin/init selinux_setup` và trước khi `early-init` chạy**.
  5. **Vẫn gọi `reboot("bootloader")` dù đã patch `init.real` & `boot` cmdline**: `boot_noproduct_streamdbg.img` đã thay `bootloader` → `recovery` trong `init.real` và thêm `androidboot.init_fatal_reboot_target=recovery` vào `boot.img` v3 `cmdline`, nhưng máy vẫn vào `04e8:685d`.

- **Các nghi phạm hàng đầu (cần kiểm chứng ngay khi đọc được `misc@8KiB..1MiB`)**:
  1. **`vendor_boot` `cmdline` thiếu `androidboot.` và thiếu `init_fatal_reboot_target` (Rất đáng ngờ)**:
     - Kiểm tra thực tế cho thấy `vendor_boot_noproduct.img` đang có `cmdline = b'selinux=permissive loop.max_part=7'` — **thiếu tiền tố `androidboot.`** ở `selinux=permissive` và không có `androidboot.init_fatal_reboot_target=recovery`!
     - `Kernel command line` trên một số bootloader Samsung Exynos / Boot Header v3 có thể ưu tiên hoặc chỉ giữ cmdline từ `vendor_boot` (hoặc ghi đè cmdline `boot`). Nếu `androidboot.init_fatal_reboot_target=recovery` bị rơi mất trước khi truyền cho ColorOS `/system/bin/init`, thì chính **`/system/bin/init` của ColorOS 15** (từ Android 15) sẽ gọi `InitFatalReboot()` với target mặc định `"bootloader"` — giải thích **tại sao** việc patch `init.real` vẫn dẫn tới Download Mode! Đồng thời nếu thiếu `androidboot.selinux=permissive`, kernel/init sẽ chạy ở **Enforcing**!
  2. **Mã tùy biến của ColorOS/OPlus trong `/system/bin/init` (`oplus_selinux.cpp`, `oplus_reboot.cpp`)**:
     - Kết quả `strings /tmp/m_sys/system/bin/init` cho thấy ColorOS `/system/bin/init` (`3,632,440` B, ELF dynamic, `/system/bin/bootstrap/linker64`) có nhúng:
       - `vendor/oplus/system/core_common/init/oplus_selinux.cpp`
       - `vendor/oplus/system/core_common/init/oplus_reboot.cpp`
       - Các đường dẫn/biến: `persist.sys.oplus.fatal`, `androidboot.init_fatal_panic`, `/system/system_ext/etc/init/config/skip_mount.cfg`, `/odm/etc/selinux/precompiled_sepolicy`, `/vendor/etc/selinux/precompiled_sepolicy`.
     - Cần kiểm tra xem `selinux_setup` của ColorOS 15 fail ở bước compile/load SELinux hay `oplus_selinux.cpp` có kiểm tra điều kiện đặc biệt nào không.
  3. **Bất đối xứng SELinux `system_ext` / `odm` / `policyvers`**:
     - ColorOS 15 có `/system/system_ext/etc/selinux/system_ext_sepolicy.cil` (`804,027` B), nhưng `/system/system_ext/etc/selinux/mapping/` **trống hoàn toàn** (không có `30.0.cil`, trong khi Vendor Android 11 có `plat_sepolicy_vers.txt = 30.0`).
     - `/odm/etc/selinux/precompiled_sepolicy` (`1,013,178` B) có hash `ce604792...` khác ColorOS `e2c5aa9b...` (bình thường `init` sẽ fallback sang compile bằng `secilc`, nhưng cần log thực tế xác nhận).
     - Test thủ công bằng `/system/bin/bootstrap/linker64 /system/bin/secilc -m -M true -G -N -c 30 ...` (bỏ qua các file `MISSING`) trong TWRP trả về `SECILC_30_RC=0`, nhưng cần xem log `init` thực tế gọi `secilc` với tham số/file nào và `/sys/fs/selinux/load` trên kernel `5.4.302` (`policyvers = 31`) có chấp nhận hay từ chối không.
  4. **Chuyển giao `execv("/system/bin/init", "selinux_setup")` hoặc `FirstStageMount` bước cuối**:
     - Ví dụ thiếu linker/mountpoint/overlayfs/snapshot/logical partition hoặc lỗi `libfs_mgr` sau khi mount `/metadata` (nhiều flag `Warning: unknown flag: default`, `Warning: unknown flag: fscompress` — cảnh báo bình thường hay có phân vùng nào phía sau fail như `prism`/`optics`/`odm`?).

### Lỗi 2 (Đã xử lý trong `fstab`, phải giữ nguyên): Symlink loop `ELOOP` ở `/product`
- ColorOS 15 GSI đặt `/product -> /system/product` là symlink trong khi `fstab.exynos2100` mặc định mount logical partition `product` lên `/product`, gây crash `FirstStageMount`. Phải luôn giữ bản `fstab.exynos2100` đã comment `product` trong cả `vendor_boot` (`first_stage_ramdisk/fstab.exynos2100` & `fstab.exynos2100`), `boot` (nếu có), và `/vendor/etc/fstab.exynos2100`.

### Lỗi 3 (Đã giải quyết bằng stream): Polling `usleep 20000` bỏ lỡ `LOG(FATAL)`
- Ở `boot_noproduct_fastdbg.img`, `usleep 20000` + thời gian `dd ... conv=notrunc,fsync` tạo khoảng mù ~40ms khiến loop chưa kịp ghi trước khi kernel reboot. Đã khắc phục trong `init_streamdbg.sh` bằng cách chạy `dd if=/dev/kmsg of=./.sda20 bs=4096 seek=2 conv=notrunc &` + vòng lặp `fsync`. (Lưu ý: nếu `dd` chưa kịp `fsync` dòng cuối cùng trước `reboot()` thì `misc` vẫn còn toàn bộ các dòng trước đó và có thể xem thêm `/proc/reset_summary` nếu cần).

### Lỗi 4: Odin / Heimdall từ chối flash `--MISC`
- **Bằng chứng**: Ảnh chụp Download Mode ghi rõ `ODIN MODE (by PARAM Download)! / Cause: SECURE CHECK FAIL : (MISC)`.
- **Quy tắc**: Không bao giờ chạy `heimdall flash --MISC`. Chỉ thao tác với `misc` từ bên trong kernel/TWRP.

### Lỗi 5: Lỗi tool flash trên macOS Apple Silicon (`Heimdall` & `libusb`)
- **OdinMac (`Heimdall v1.4.2`)** bị lỗi `libusb -7` (timeout). Phải dùng `./tools/Heimdall-v2/build/bin/heimdall` (`v2.2.2`).
- **Không dùng `--resume`** với Heimdall-v2 (sẽ hỏng session).
- Khi flash `Heimdall-v2`, nếu stdout có **`BOOT upload successful`** và **`Ending session... Rebooting device...`**, rồi ngay sau đó xuất hiện `libusb: error ... (code = 0xe00002c0)` / `ERROR: Failed to receive reboot confirmation!` và exit code `1`: đây là **hành vi bình thường trên macOS** do điện thoại đã ngắt USB để reboot ngay khi nhận lệnh.

### Lỗi 6: Magisk `busybox_arm64` (`libbusybox.so`) trong ramdisk sớm
- Phải gọi bằng đường dẫn có `basename` chính xác là `busybox` (ví dụ `/bin/busybox` hoặc `./.bb/busybox`), nếu đổi tên sẽ báo `applet not found`.
- Không `export ASH_STANDALONE=1` trước khi `/proc` mount vì nó gọi `/proc/self/exe`.

---

## 6. Kế hoạch Bước tiếp theo cho Agent mới (Exact Next Steps)

### Bước 1: Kiểm tra trạng thái hiện tại & Vào TWRP để Dump `misc@8KiB..1MiB`
1. Kiểm tra USB/ADB:
   ```bash
   cd "<repo-root>"
   adb devices -l
   ioreg -p IOUSB -w0 -l | grep -iE '"idVendor"|"idProduct"|"USB Product Name"|"USB Vendor Name"' | grep -B1 -A3 -iE "1256|samsung|oplus|oneplus|android|gadget|22d9|6860|685d|05c6|18d1"
   ```
2. **Nếu máy đang ở Download Mode (`1256` / `26717`, `04e8:685d`)**:
   - **Cách nhanh không cần bấm phím** (chú ý: **`boot_jump_twrp.img` KHÔNG ghi vào `misc`**, nên log từ `boot_noproduct_streamdbg.img` trong `misc@8KiB` vẫn còn nguyên vẹn!):
     ```bash
     ./tools/Heimdall-v2/build/bin/heimdall detect
     ./tools/Heimdall-v2/build/bin/heimdall flash --BOOT downloads/chiclet_v552/boot_jump_twrp.img
     ```
     *(Nếu gặp `BOOT upload successful` + `Rebooting device...` rồi đợi ~20–25s kiểm tra `adb devices -l` xem đã vào `recovery` chưa. Nếu không vào được TWRP thì nhờ người dùng bấm `Vol Down + Power` ~7s tắt đen rồi giữ `Vol Up + Power` vào TWRP).*
3. **Khi đã vào TWRP (`adb get-state` = `recovery`)**, dump ngay log trong `misc`:
   ```bash
   adb shell "dd if=/dev/block/by-name/misc bs=4096 skip=2 count=254 2>/dev/null" | tr -d '\0' > downloads/chiclet_streamdbg_kmsg.txt
   wc -l -c downloads/chiclet_streamdbg_kmsg.txt
   tail -n 120 downloads/chiclet_streamdbg_kmsg.txt
   ```
   - Kiểm tra thêm mốc `/metadata` và `Kernel command line` xem `boot_noproduct_streamdbg.img` đã chạy tới đâu:
     ```bash
     adb shell "tune2fs -l /dev/block/by-name/metadata | grep -E 'Last mount|Mount count'"
     grep -iE "Command line|androidboot|selinux|fatal|init|Switch|secilc|oplus|reboot|FirstStage|metadata" downloads/chiclet_streamdbg_kmsg.txt | tail -n 80
     ```

### Bước 2: Phân tích kết quả `chiclet_streamdbg_kmsg.txt` & Sửa lỗi gốc
- **Trường hợp A — Log dừng ngay sau `FirstStageMount` hoặc không có `androidboot.selinux=permissive` / `androidboot.init_fatal_reboot_target=recovery` trong cmdline**:
  - Patch lại `cmdline` của **`vendor_boot_noproduct.img`** (`VNDRBOOT` v3) để thêm đầy đủ `androidboot.selinux=permissive androidboot.init_fatal_reboot_target=recovery` (vì `vendor_boot` hiện đang chỉ có `selinux=permissive loop.max_part=7` thiếu tiền tố `androidboot.`).
- **Trường hợp B — Log lộ ra lỗi cụ thể trong `/system/bin/init` (`selinux_setup`, `secilc`, `oplus_selinux.cpp`, `precompiled_sepolicy`, `my_*`, `overlayfs`)**:
  - Sửa đúng theo lỗi cụ thể (ví dụ: biên dịch sẵn `precompiled_sepolicy` + cập nhật sha256 hoặc chỉnh mapping/CIL hoặc cấu hình `vendor_boot`/kernel tương ứng).
  - Nếu nghi kernel `ChicletKernel v5.5.2` thiếu patch/cấu hình userspace Android 15 của GSI, có thể đối chiếu thêm với `downloads/HariKernel_v5.2_AOSP-GSI_t2s.zip` hoặc kernel Android 15+ khác cho `t2s`.

### Bước 3: Hoàn tất sau khi Boot được ColorOS 15
1. Xóa file debug tạm `/vendor/etc/init/zz_dbg_kmsg.rc` trên `/vendor` (qua TWRP).
2. Flash lại `downloads/chiclet_v552/boot_noproduct.img` (hoặc bản boot sạch đã patch Magisk + giữ `fstab` đã bỏ `product` và `vendor_boot_noproduct.img` đã sửa `cmdline` chuẩn).
3. Qua OOBE → bật USB Debugging → cài `Magisk-v31.1.apk`, flash `dist/ColorOS-S21Plus-t2s-AIO-Fix-v1.1.zip`, cài `fcmfix-coloros-13.3.apk`.
4. Chạy `./scripts/coloros_adb_fix.sh --apply` và kiểm chứng toàn bộ bằng `./scripts/s21plus_adb_audit.sh`.

---

## 7. Quy tắc An toàn Bắt buộc & Rollback

- **KHÔNG BAO GIỜ** chạy `heimdall flash --MISC` (sẽ báo `SECURE CHECK FAIL : (MISC)`).
- **KHÔNG BAO GIỜ** truyền `--resume` cho `Heimdall-v2`.
- **KHÔNG** ghi đè `misc` ở blocks `0..1` (offset `0..8191`) để tránh hỏng Bootloader Control Block (BCB).
- **Luôn** xác minh `ANDROID!` / `VNDRBOOT` magic, giới hạn kích thước (`boot`/`vendor_boot < 67,108,864` B) và đối chiếu **SHA-256 readback** khi flash bằng `dd` trong TWRP trước khi reboot.
- **Lưu ý Python trên macOS**: `python3` mặc định là 3.9 — không đặt ký tự `\` bên trong biểu thức `{...}` của f-string.
- **Rollback về trạng thái trước nếu cần**: Toàn bộ ảnh gốc trước khi test nằm trong `downloads/`: `boot_harikernel_magisk_backup.img`, `vendor_boot_stock_backup.img`, `dtbo_harikernel_backup.img`, `vbmeta_system_stock_backup.img`, `param_backup.img`, `misc_backup.img`.
