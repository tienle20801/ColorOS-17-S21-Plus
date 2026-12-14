# Cẩm nang Toàn diện 22 Lỗi ColorOS & Cách sửa Triệt để trên Galaxy S21+ (`SM-G996N` / `t2s`)

Tài liệu kỹ thuật chuyên sâu tổng hợp toàn bộ các bản vá từ **TrebleDroid (`rw-system.sh`)**, **cây thiết bị `Exynos-2100/t2s` & `universal2100-common`**, **HAL vân tay `LineageOS/android_hardware_samsung`**, **công cụ port `toraidl/coloros_port` (COS16/OOS16)**, **dự án sửa lỗi ColorOS 16 `ACLaniakea/coloros-pad-fixes`**, **`CHIZI-0618/ColorOS-Google-Firewall-Fixer`**, **`ByteJuno/fcmfix-coloros`** và **`zombienerd8000/voLTE-exynos`** — đối chiếu trực tiếp với máy **`SM-G996N` (`<DEVICE_SERIAL>`)** đang cắm ADB.

> [!TIP]
> Đa số bản vá cấp hệ thống (Codec2 `seccomp`, tắt `com.android.se` chống crash-loop 550ms, TSP/Cảm ứng, Đèn pin, Sạc ngược không dây, FOD `init.udfps`, 120Hz SurfaceFlinger, Camera `disableJpegR`, BT A2DP Offload, Khử `iptables` chặn Google) đã được đóng gói sẵn vào module Magisk/KernelSU tại [magisk-module-coloros-s21plus-t2s/](magisk-module-coloros-s21plus-t2s/module.prop) và build thành file ZIP flashable tại `dist/ColorOS-S21Plus-t2s-AIO-Fix-v1.2.zip`.

---

## 1. Bảng phân loại toàn bộ 20 nhóm lỗi & Mức độ khắc phục

| # | Nhóm lỗi | Mức độ sửa được | Cơ chế sửa chính |
| :--- | :--- | :--- | :--- |
| **1** | **Bootloop về Download Mode (`04e8:685d`) do `/product` `ELOOP`, thiếu `*_debug.cil` & `sboot` ép SELinux Enforcing** | **Triệt để (Đã kiểm chứng!)** | 1) Comment `product` ở `/vendor/etc/fstab.exynos2100`, `vendor_boot` & `boot` ramdisk.<br>2) Nhân bản `vendor_sepolicy_debug.cil` & `plat_pub_versioned_debug.cil` trên `/vendor`.<br>3) Thêm `androidboot.enforcing=0` + vá nhị phân `sel_write_enforce` (`e8079f1a → e8031f2a`) trong `ChicletKernel v5.5.2` |
| **1b** | **Mất sạch Camera (`0 devices`) & Bão `SIGABRT` 5 HAL do `multidisabler` làm cụt `vintf/manifest.xml`** | **Triệt để (Phòng tránh)** | **KHÔNG** chạy `multidisabler-samsung.zip` khi `/vendor` đầy `100%`; phải nới `vendor` (`+64 MiB`) + `resize2fs` và backup `vintf/manifest.xml` trước (`install_coloros_bundle.sh --prep-vendor-twrp`) |
| **1c** | **Bão crash `com.android.se` mỗi 550ms (`VINTF declaration error`) gây Load `18+` & Watchdog `RPON` reboot** | **Triệt để (Mới phát hiện!)** | Disable `com.android.se` (`pm disable-user --user 0 com.android.se`) tự động trong `AIO-Fix v1.2` hoặc `coloros_adb_fix.sh --fix-se-crash --apply` |
| **2** | **Lỗi EROFS / `bpfloader` / Thiếu chỗ `super` (8 phân vùng Oplus)** | **Triệt để** | Stock kernel `5.4.242` có sẵn `CONFIG_EROFS_FS=y` & `CONFIG_BPF*`, nhưng `super` chỉ có `10.64 GiB`: ghép/resize qua `fastbootd` (`Johx22/Patch-Recovery`), dùng SELinux mapping `30.0.cil` cho Vendor Android 11 |
| **3** | **Samsung SW Codec2 `SIGSYS` + Treo `StorageManagerService` không mount bộ nhớ trong** | **Triệt để (Mấu chốt!)** | Bind-mount `/vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy` đổi `mremap: arg3 == 3` thành `mremap: 1` (từ TrebleDroid `rw-system.sh`) |
| **4** | **Crash-loop dịch vụ bảo mật gốc (`proca`, `hermesd`, `install-recovery`)** | **Triệt để** | Bind-mount trống `vendor.samsung.security.proca@1.0-service`, `samsung.hardware.uwb.xml`, `install-recovery.sh` + đặt `security.securehw.available=false`, `security.securenvm.available=false` |
| **5** | **Kẹt / Văng Setup Wizard (`OOBE` / HeyTap)** | **Triệt để** | Ép `user_setup_complete=1`, `device_provisioned=1`, disable `com.coloros.bootreg` qua ADB (`coloros_adb_fix.sh --skip-oobe`) |
| **6** | **Mất VoLTE & Mic im lặng khi gọi (`TDM_DEMUX3`)** | **Sửa được (Root + PhhIms)** | `zombienerd8000/voLTE-exynos`: `PhhIms.apk` + `android.hardware.telephony.ims.xml` + `PhhImsOverlay.apk` + watcher `AudioModeHelper.java` 50ms ép `MODE_IN_COMMUNICATION` |
| **7** | **Vân tay siêu âm Qualcomm `QBT2600` (`ISehBiometricsFingerprint@3.0`)** | **Chỉ sửa được khi build Bridge 3 lớp (Không có sẵn cho ColorOS GSI)** | Cần cả 3 lớp: Kernel/TSP (`fod_enable,1,1,0`) + AIDL/HIDL HAL (`libbauthserver.so` + `SEM_REQUEST_FORCE_CBGE` + `SEM_REQUEST_TOUCH_EVENT`) + Smali bỏ HBM quang học ColorOS. Xem chi tiết tại [05_coloros_smali_and_hal_porting_blueprint.md](05_coloros_smali_and_hal_porting_blueprint.md) |
| **8** | **Mở khóa khuôn mặt ColorOS văng trên non-OPPO** | **Sửa được / Workaround** | Xóa `vendor.oneplus.faceunlock.hal@1.0*` nếu bị xung đột, hoặc dùng face unlock AOSP/UniversalAuth |
| **9** | **Màn hình kẹt 60Hz / Giật khung hình SurfaceFlinger** | **Sửa tốt** | `debug.sf.latch_unsignaled=1`, `predict_hwc_composition_strategy=0`, `use_content_detection_for_refresh_rate=true`, `vendor.powerhal.disp.idle_support=false`, `peak/min_refresh_rate=120.0`, `Temp-overlay-fix-v2` |
| **10** | **Auto-Brightness loạn / Apollo & FusionLight crash** | **Sửa tốt bằng RRO Overlay** | Xóa `ro.oplus.display.brightness.apollo*`, `display_apollo_list.xml`, `fusionlight_profile/*`; cài **RRO Overlay 460 điểm `t2s`** (kèm sẵn trong `overlay-source-t2s/`) |
| **11** | **Đơ cảm ứng sau khi tắt mở màn hình & Mất chạm 2 lần (DT2W)** | **Triệt để** | `chown/chcon` `/sys/class/sec/tsp/input/enabled` + `ctl.restart sec-miscpower-1-0`; `chown/chcon` `/sys/class/sec/tsp/cmd*` + ghi `aot_enable,1` |
| **12** | **Cảm biến tiệm cận đen màn hình khi gọi (`Touch Proximity 65596`)** | **Sửa được** | `chown system /sys/class/sec/tsp/ear_detect_enable` (`u:object_r:sysfs_ss_writable:s0`) + chỉnh trong Phh-Treble / tắt Mistouch Prevention |
| **13** | **Mất Đèn pin (Flashlight) & Sạc ngược không dây (PowerShare)** | **Triệt để** | `chown system:system /sys/class/camera/flash/rear_flash` (`sysfs_camera_writable`) & `/sys/class/power_supply/battery/wc_tx_en` (`sysfs_app_writable`) |
| **14** | **Bluetooth không ra tiếng / Lỗi kết nối A2DP / Dolby** | **Triệt để** | `persist.bluetooth.a2dp_offload.disabled=true` + `ro.bluetooth.library_name=libbluetooth.so` + TrebleDroid *Use System Wide BT HAL*; Dolby fix nếu xung đột |
| **15** | **Camera ColorOS văng / Ultra HDR crash / Đen / Mất góc rộng & Tele / Rè mic** | **Workaround tốt** | **`ro.camera.disableJpegR=true`** (chống crash Ultra HDR Exynos 2100) + TrebleDroid *Enable access to all cameras* + GCam Exynos 2100 + `TWRP_AIO_Fix_v5_GSI_exynos2100.zip` (mic) |
| **16** | **Wi-Fi "Không có Internet" / Lỗi phát Hotspot** | **Triệt để** | `restricted_networking_mode=0` + `HariKernel` (hotspot) + giữ 2 file `nvram.txt_*` của `SM-G996N` + `config_tether_usb_regexs=rndis0` |
| **17** | **NFC (`NXP SN100U`) lỗi trên ColorOS 15/16/17 (`VNDK 30`)** | **Sửa được** | Patch/thay `NfcNci` tương thích HIDL `android.hardware.nfc@1.2` (`nfc_fix_a16_v2`) + giữ blob `nfc/libsn100u_fw.so` của `SM-G996N` |
| **18** | **ColorOS nội địa TQ chặn Google / Play Store (`iptables`)** | **Triệt để** | Xóa rule `REJECT`/`DROP` ở 4 chain `fw_INPUT`, `fw_OUTPUT`, `fw_OUTPUT_oplus_dns`, `zte_fw_gms` (IPv4 + IPv6) + patch `OplusBgSceneManager.smali` (`-isGmsRestricted`) |
| **19** | **ColorOS nội địa TQ trễ/mất thông báo FCM, AOD, Icon, Pin, Bảo mật SMS** | **Triệt để** | `ByteJuno/fcmfix-coloros` (LSPosed) + `Doze whitelist` + `fankes/ColorOSNotifyIcon` + `LuckyTool` / `OShin` + vá `CVE-2025-10184` |
| **20** | **Play Integrity / App Ngân hàng VN (VCB, TCB, MB, VNeID)** | **Workaround (có giới hạn Knox `0x1`)** | Zygisk Next + PIF + `OplusIdentityFramework` (`blSpoofPatch` / TrickyStore) + Hide My Applist |

---

## 2. Chi tiết kỹ thuật & Lệnh sửa từng nhóm lỗi

### Nhóm 1–4: Bootloop, EROFS, SELinux VNDK 30, Codec2 `SIGSYS` & Crash Daemon
1. **Lỗi Samsung SW Codec2 `SIGSYS` làm treo luôn bộ nhớ trong (Cực kỳ hay gặp trên Samsung GSI mới)**:
   * **Cơ chế lỗi (từ `TrebleDroid/device_phh_treble/rw-system.sh`)**: File `/vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy` trên Vendor Samsung Android 11 chỉ cho phép `mremap: arg3 == 3`. Bộ cấp phát bộ nhớ `bionic` trên Android 14/15/16/17 gọi `mremap` với cờ khác → tiến trình `android.hardware.media.c2@1.0` chết ngay lập tức bởi `SIGSYS` → `MediaCodecList` treo vĩnh viễn → kéo theo `StorageManagerService` bị kẹt khiến **không mount được `/sdcard`**!
   * **Cách sửa**: Copy file policy ra chỗ tạm, `sed -i 's/^mremap: arg3 == 3$/mremap: 1/'`, rồi `mount -o bind` đè lại vào `/vendor/etc/seccomp_policy/samsung.software.media.c2-base-policy` với SELinux context `u:object_r:vendor_configs_file:s0` và `chmod 644`. *(Đã tích hợp tự động trong `post-fs-data.sh` của module).*
2. **Dịch vụ bảo mật & UWB gây crash-loop**:
   * Bind-mount trống lên `/vendor/bin/vendor.samsung.security.proca@1.0-service`, `/vendor/etc/permissions/samsung.hardware.uwb.xml`, `/vendor/bin/install-recovery.sh`.
   * Set prop `security.securehw.available=false` và `security.securenvm.available=false` (tắt `hermesd` lỗi trên AOSP/GSI, lấy từ `Exynos-2100/universal2100-common`).
3. **Config nguồn OPPO gây bootloop (`toraidl/coloros_port`)**:
   * Đặt `persist.sys.disable_rescue=true` để chặn Android Rescue Party reboot về recovery khi một service Oplus crash nhẹ lúc boot đầu.
   * Xóa hoặc bind-mount trống `my_product/etc/extension/sys_game_manager_config.json`, `sys_graphic_enhancement_config.json`, xóa prop `persist.vendor.display.pxlw.iris_feature` (chống crash chip hiển thị Pixelworks Iris không có trên Samsung).
4. **3 Chốt chặn Boot thực tế trên `SM-G996N` (`G996NKSSCHZA9`) & Bẫy `multidisabler`**:
   * **Bẫy 1 (`ELOOP` `/product`)**: ColorOS GSI đặt `/product -> /system/product` là symlink → bắt buộc xóa phân vùng logic `product` và comment `product` trong `fstab.exynos2100` ở cả `/vendor`, `vendor_boot` và `boot`.
   * **Bẫy 2 (`oplus_selinux.cpp` thiếu `*_debug.cil`)**: Khi mở khóa bootloader (`orange`), `/system/bin/init` của ColorOS đòi `/vendor/etc/selinux/vendor_sepolicy_debug.cil` và `plat_pub_versioned_debug.cil`. Thiếu 2 file này máy sập ngay về Download Mode.
   * **Bẫy 3 (`sboot` ép `androidboot.selinux=enforcing`)**: Bootloader Samsung ghi đè cờ `androidboot.selinux=enforcing` lên `/proc/cmdline`, làm sập userspace lúc `~3.3s` sau khi nạp policy. Phải thêm `androidboot.enforcing=0` vào `vendor_boot` **kèm** vá lệnh `sel_write_enforce` (`e8079f1a → e8031f2a`) trong ảnh kernel.
   * **Bẫy 4 (`multidisabler` làm cụt `vintf/manifest.xml` & `SurfaceFlinger` / RRO)**: Tuyệt đối không chạy `multidisabler-samsung.zip` khi `/vendor` còn `0 B` trống; không đặt `debug.sf.high_fps_*_phase_offset_ns=0` khi `use_phase_offsets_as_durations=1`; luôn khai báo `<application android:hasCode="false"/>` trong `AndroidManifest.xml` của RRO tĩnh.

---

### Nhóm 5–8: Setup Wizard, VoLTE/Mic `TDM_DEMUX3`, Vân tay `QBT2600` & Face Unlock
1. **Kẹt Setup Wizard (OOBE)**:
   ```bash
   ./scripts/coloros_adb_fix.sh --skip-oobe --apply
   ```
2. **Mất VoLTE & Mic im lặng khi gọi (`TDM_DEMUX3`)**:
   * Nguyên nhân: Thiếu `android.hardware.telephony.ims.xml` nên `ImsResolver` không khởi tạo; đồng thời Samsung Audio HAL ép `AudioManager` về `MODE_IN_CALL` làm mic đi thẳng vào modem qua `TDM_DEMUX3 → VSS_TXADAPTER` thay vì `AudioFlinger` (`MODE_IN_COMMUNICATION`).
   * **Cách sửa đầy đủ**:
     * Cài **[zombienerd8000/voLTE-exynos](https://github.com/zombienerd8000/voLTE-exynos)**: gồm `PhhIms.apk` (priv-app), `android.hardware.telephony.ims.xml`, `privapp-permissions-phh.xml`, `PhhImsOverlay.apk` (bắt buộc nằm ở `/product/overlay/`), và `AudioModeHelper.java` (`classes.dex` chạy qua `app_process`, poll mỗi 50ms để ép `MODE_IN_COMMUNICATION` khi thấy `MODE_IN_CALL`).
     * Đặt `ro.telephony.default_network=26,9`, `vendor.sec.rild.libpath=/vendor/lib64/libsec-ril.so`, `persist.dbg.volte_avail_ovr=1`, `persist.dbg.wfc_avail_ovr=1`, `persist.radio.calls.on.ims=1`, `enhanced_4g_mode_enabled=1`. *(Đã có sẵn XML + props trong module; phần APK `PhhIms` + `AudioModeHelper` cài từ repo `voLTE-exynos`)*.
3. **Vân tay siêu âm `QBT2600` (`ISehBiometricsFingerprint@3.0`)**:
   * Theo mã nguồn `LineageOS/android_hardware_samsung/aidl/fingerprint` (`LegacyHAL.cpp`, `Session.cpp`) và `Exynos-2100/t2s`:
     * Driver TSP cần lệnh `write /sys/class/sec/tsp/cmd "fod_enable,1,1,0"` và `set_fod_rect,426,1743,654,1971` (module của chúng ta đã gửi sẵn lệnh này).
     * Vùng cảm biến `t2s` chuẩn là `ro.vendor.fingerprint.sensor_location=550|1915|140`, `ro.vendor.fingerprint.type=udfps`, `ro.vendor.fingerprint.force_calibrate=true`.
     * `Session.cpp` phải gọi `libbauthserver.so`, kích `SEM_REQUEST_FORCE_CBGE` (hiệu chuẩn siêu âm) và `SEM_REQUEST_TOUCH_EVENT` (2 khi chạm, 1 khi nhấc tay).
   * **Thực tế với ColorOS GSI dump**: Do framework ColorOS gọi thẳng `vendor.oplus.hardware.biometrics.fingerprint` với cơ chế **quang học HBM**, nó không gọi đúng `SEM_REQUEST_*` của `libbauthserver.so` nếu thiếu lớp **AIDL/HIDL shim + smali patch** riêng. Vì vậy trên ColorOS GSI thông thường, vân tay vẫn không hoạt động — giải pháp thực tế là dùng PIN + Face Unlock (xem lộ trình build bridge 3 lớp ở file `05`).

---

### Nhóm 9–13: Màn hình 120Hz, Độ sáng 460 điểm, Cảm ứng, Tiệm cận, Đèn pin & PowerShare
1. **120Hz & Giật khung hình (`universal2100-common` + `rw-system.sh`)**:
   * Props đã tích hợp trong module `system.prop`:
     ```ini
     debug.sf.latch_unsignaled=1
     debug.sf.predict_hwc_composition_strategy=0
     debug.sf.treat_170m_as_sRGB=1
     ro.surface_flinger.use_content_detection_for_refresh_rate=true
     ro.surface_flinger.set_idle_timer_ms=250
     ro.surface_flinger.set_touch_timer_ms=300
     ro.surface_flinger.set_display_power_timer_ms=200
     vendor.powerhal.disp.idle_support=false
     ```
   * Kết hợp `adb shell settings put system peak_refresh_rate 120.0` (và `Temp-overlay-fix-v2` nếu bị kẹt overlay).
2. **Độ sáng tự động loạn / Apollo crash (`toraidl/coloros_port` + `TrebleDroid/t2s`)**:
   * Xóa/bỏ các prop `ro.oplus.display.brightness.apollo*`, `persist.brightness.apollo`, `display_apollo_list.xml`, `my_product/etc/fusionlight_profile/*`.
   * Dùng bộ **RRO Overlay chuẩn 460 mức đèn nền (`0..459`) & 27 mức lux (`1..40000` ↔ `13..900 nits`)** của chính `t2s` (đã trích xuất đầy đủ tại [magisk-module-coloros-s21plus-t2s/overlay-source-t2s/res/values/config.xml](magisk-module-coloros-s21plus-t2s/overlay-source-t2s/res/values/config.xml)).
3. **Đơ cảm ứng sau khi tắt/mở màn hình, mất DT2W & lỗi tiệm cận (`rw-system.sh`)**:
   ```sh
   chcon u:object_r:sysfs_ss_writable:s0 /sys/class/sec/tsp/input/enabled
   chown system:system /sys/class/sec/tsp/input/enabled
   setprop ctl.restart sec-miscpower-1-0

   chcon u:object_r:sysfs_ss_writable:s0 /sys/class/sec/tsp/ear_detect_enable
   chown system /sys/class/sec/tsp/ear_detect_enable

   chcon u:object_r:sysfs_ss_writable:s0 /sys/class/sec/tsp/cmd /sys/class/sec/tsp/cmd_list /sys/class/sec/tsp/cmd_result /sys/class/sec/tsp/cmd_status
   chown system /sys/class/sec/tsp/cmd /sys/class/sec/tsp/cmd_list /sys/class/sec/tsp/cmd_result /sys/class/sec/tsp/cmd_status
   echo "aot_enable,1" > /sys/class/sec/tsp/cmd
   ```
4. **Hỏng Đèn pin (Flashlight) & Sạc ngược không dây (`rw-system.sh`)**:
   ```sh
   chown system:system /sys/class/camera/flash/rear_flash
   chcon u:object_r:sysfs_camera_writable:s0 /sys/class/camera/flash/rear_flash

   chown system /sys/class/power_supply/battery/wc_tx_en
   chcon u:object_r:sysfs_app_writable:s0 /sys/class/power_supply/battery/wc_tx_en
   ```

---

### Nhóm 14–17: Bluetooth, Dolby, Camera `disableJpegR`, Wi-Fi/Hotspot & NFC `VNDK 30`
1. **Bluetooth A2DP & Âm thanh**:
   * Đặt `persist.bluetooth.a2dp_offload.disabled=true`, `ro.bluetooth.library_name=libbluetooth.so`, `aaudio.mmap_policy=2`, `aaudio.mmap_exclusive_policy=2`, `aaudio.hw_burst_min_usec=2000`.
   * Bật *Force disable A2DP offload* + *Use System Wide BT HAL* trong Phh-Treble Settings.
2. **Camera Ultra HDR crash & Đa ống kính**:
   * Thêm **`ro.camera.disableJpegR=true`** (từ `Exynos-2100/universal2100-common`, ngăn crash Camera2/3rd-party khi cố mở Ultra HDR JPEG_R trên vendor Exynos 2100).
   * Đặt `ro.vendor.cscsupported=1` & `vendor.debug.c2.sbwc.enable=true` để tránh lỗi màu/xanh video OMX/C2.
   * Tắt app Camera ColorOS gốc, bật *Enable access to all cameras* trong Phh-Treble Settings, dùng **GCam Exynos 2100 + XML** và **`TWRP_AIO_Fix_v5_GSI_exynos2100.zip`** để hết rè mic quay video.
3. **Wi-Fi / Hotspot / USB Tethering**:
   * `settings put global restricted_networking_mode 0` + `HariKernel` Permissive (fix Hotspot) + giữ `nvram.txt_1rh_es43_b1` & `nvram.txt_CS01_semco_b1` + overlay `config_tether_usb_regexs=rndis0`.
4. **NFC (`NXP SN100U` + `JCOP5.3T`) trên ColorOS 15/16 (`VNDK 30`)**:
   * Khai báo `ro.vendor.nfc.feature.chipname=NXP_SN100U`, `ro.vendor.nfc.support.ese=true`, giữ blob `nfc/libsn100u_fw.so` của `SM-G996N`. Nếu `NfcNci` của ColorOS 16 crash với HIDL `1.2`, cần thay bằng `NfcNci` đã patch cho `VNDK 30` (`nfc_fix_a16_v2` trong `toraidl/coloros_port`).

---

### Nhóm 18–20: Chặn Google China-ROM, FCM Push, Tối ưu ColorOS & Ngân hàng VN
1. **Gỡ tường lửa chặn Google (`CHIZI-0618/ColorOS-Google-Firewall-Fixer`)**:
   * ColorOS 16/17 nội địa tự chèn rule `REJECT`/`DROP` vào 4 chain: **`fw_INPUT`**, **`fw_OUTPUT`**, **`fw_OUTPUT_oplus_dns`**, **`zte_fw_gms`** trên cả `iptables` (IPv4) lẫn `ip6tables` (IPv6).
   * Module của chúng ta tự động chờ boot xong 45s và xóa toàn bộ `REJECT`/`DROP` từ dưới lên (reverse line number) trong cả 4 chain này; hoặc chạy thủ công qua ADB: `./scripts/coloros_adb_fix.sh --fix-iptables --apply`.
   * Ở tầng Java (nếu build/patch ROM): patch `OplusBgSceneManager.smali` hàm `isGmsRestricted` trong `oplus-services.jar` (`toraidl/coloros_port`).
2. **Sửa trễ / mất thông báo Zalo, Messenger, Gmail, Bank**:
   * Gỡ giới hạn Doze qua ADB (`--fix-fcm-doze`) + cài LSPosed module **[ByteJuno/fcmfix-coloros](https://github.com/ByteJuno/fcmfix-coloros)** (chọn Scope: **System Framework (`android`)** + **Battery (`com.oplus.battery`)**).
3. **Tối ưu giao diện & vá lỗi SMS**:
   * **[fankes/ColorOSNotifyIcon](https://github.com/fankes/ColorOSNotifyIcon)** (chuẩn hóa icon thông báo) · **[luckyzyx/LuckyTool](https://github.com/luckyzyx/LuckyTool)** / **[suqi8/OShin](https://github.com/suqi8/OShin)** · **[yuuouu/ColorOS-CVE-2025-10184](https://github.com/yuuouu/ColorOS-CVE-2025-10184)** (bảo vệ lỗ hổng SMS).
4. **Play Integrity & App Ngân hàng Việt Nam**:
   * **Zygisk Next** (ẩn root) + **Play Integrity Fix (PIF)** + **TrickyStore** (kèm keybox hợp lệ nếu cần `STRONG_INTEGRITY`) + **Hide My Applist (HMA)** để ẩn các app root/LSPosed khỏi VNeID, VCB, Techcombank, MB, MoMo.
