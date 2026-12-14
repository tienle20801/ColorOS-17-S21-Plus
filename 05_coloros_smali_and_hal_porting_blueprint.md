# Bản thiết kế Kỹ thuật: Vá Smali, HAL Bridge `QBT2600` & Tương thích `VNDK 30` cho ColorOS trên `SM-G996N`

Tài liệu dành cho trường hợp bạn muốn đi xa hơn mức GSI (tự dựng ROM Port ColorOS hoặc vá sâu các lỗi mà module/ADB không chạm tới được như **Vân tay siêu âm `QBT2600`**, **GMS Restriction ở tầng `oplus-services.jar`**, **AOD / MyDevice**, **NFC `VNDK 30`**, và **SELinux `30.0.cil`**).

---

## 1. Kiến trúc 3 lớp để sửa lỗi ColorOS trên phần cứng không phải OPPO

Tham chiếu từ mô hình thực chiến của **`ACLaniakea/coloros-pad-fixes`** (40+ bản vá ColorOS 16 trên phần cứng Lenovo) và **`toraidl/coloros_port`** (`COS16/OOS16`):

| Tầng | Phạm vi can thiệp | Các lỗi chỉ giải quyết được ở tầng này |
| :--- | :--- | :--- |
| **Lớp 1: Kernel & Recovery** | `boot.img`, `vendor_boot.img`, `recovery.img` | `CONFIG_EROFS_FS`, `CONFIG_BPF*`, `SELinux Permissive` hoặc nạp `30.0.cil` + `sepolicy`, Hotspot (`HariKernel`), `fastbootd` trên dynamic partitions (`Johx22/Patch-Recovery`). |
| **Lớp 2: Root Module & RRO Overlay** | Magisk / KernelSU (`post-fs-data.sh`, `service.sh`, `system.prop`, `overlay/*.apk`) | `seccomp` `c2-base-policy`, sysfs TSP/Flash/PowerShare, đường cong độ sáng 460 điểm `t2s`, `PhhIms` + `AudioModeHelper`, xóa `iptables` chặn GMS, props `disableJpegR` / `a2dp_offload`. |
| **Lớp 3: Java Framework / Smali / LSPosed** | `services.jar`, `framework.jar`, `oplus-services.jar`, `SystemUI.apk`, hoặc LSPosed Hook | Gỡ `OplusBgSceneManager.isGmsRestricted`, vá `OplusIdentityFramework` (`blSpoofPatch`), vá `SystemUI` AOD/MyDevice, `fcmfix-coloros`, `AmbientColorSensorBridge`. |

---

## 2. Giải pháp cho Vân tay siêu âm `QBT2600` (Vì sao GSI không chạy & cách dựng Bridge 3 lớp)

Từ mã nguồn **`LineageOS/android_hardware_samsung/aidl/fingerprint`** (`LegacyHAL.cpp`, `Session.cpp`) và **`Exynos-2100/android_device_samsung_universal2100-common`** (`init.udfps.rc`, `t2s/vendor.prop`):

1. **Cơ chế phần cứng thực tế trên `SM-G996N`**:
   * Cảm biến là **Qualcomm 3D Sonic Gen 2 (`QBT2600`)**, tọa độ `FOD rect: 426,1743,654,1971` (tâm chuẩn AOSP: `550|1915|140`).
   * Thư viện vendor Samsung là **`libbauthserver.so`** (hoặc `libsfp_sensor.so`), xuất các hàm `ss_fingerprint_*` và `ss_fingerprint_request(cmd, ...)`.
   * Khi đăng ký/quét vân tay, HAL **bắt buộc** gọi:
     * Khởi tạo TSP khi boot (`init.udfps.rc`): `write /sys/class/sec/tsp/cmd "fod_enable,1,1,0"`
     * Trước enroll/auth: `ss_fingerprint_request(SEM_REQUEST_FORCE_CBGE, ..., 1)`
     * Khi chạm ngón tay (`onPointerDown`): `ss_fingerprint_request(SEM_REQUEST_TOUCH_EVENT, ..., 2)`
     * Khi nhấc ngón tay (`onPointerUp`): `ss_fingerprint_request(SEM_REQUEST_TOUCH_EVENT, ..., 1)`
2. **Tại sao ColorOS GSI gãy ở đây**:
   * ColorOS tìm dịch vụ `vendor.oplus.hardware.biometrics.fingerprint` và giả định màn hình dùng cảm biến quang học (đẩy HBM `mask_brightness` + kích `OplusFingerprint` UI).
   * Trên ColorOS không có sẵn code gửi `SEM_REQUEST_FORCE_CBGE` và `SEM_REQUEST_TOUCH_EVENT` tới `libbauthserver.so`.
3. **Lộ trình để sửa được 100% (cần môi trường build AOSP/APK trên Linux/macOS)**:
   * **Bước A (HAL)**: Compile dịch vụ AIDL/HIDL `android.hardware.biometrics.fingerprint-service.samsung` từ `LineageOS/android_hardware_samsung` với các prop `t2s`:
     ```ini
     ro.vendor.fingerprint.type=udfps
     ro.vendor.fingerprint.sensor_location=550|1915|140
     ro.vendor.fingerprint.force_calibrate=true
     ```
   * **Bước B (TSP)**: Bảo đảm `post-fs-data.sh` gửi `fod_enable,1,1,0` và `set_fod_rect,426,1743,654,1971` vào `/sys/class/sec/tsp/cmd`.
   * **Bước C (Framework / ColorOS SystemUI)**: Dùng `APKEditor` / LSPosed hook trên `SystemUI` & `framework` ColorOS để vô hiệu hóa lớp phủ HBM phát sáng xanh/trắng (vì siêu âm không cần phát sáng) và ánh xạ sự kiện chạm icon vân tay thành `onPointerDown` / `onPointerUp` chuẩn Android `IBiometricsFingerprint` / `ISession`.

---

## 3. Các bản vá Smali cốt lõi từ `toraidl/coloros_port` (`COS16/OOS16`)

Nếu bạn giải nén và sửa trực tiếp `system` / `system_ext` của ColorOS bằng `APKEditor.jar` / `apktool.jar` (theo đúng pipeline trong `port.sh` và `functions.sh`):

1. **Gỡ triệt để hạn chế Google Services ở tầng Java (`oplus-services.jar`)**:
   * Decode `oplus-services.jar` → tìm **`OplusBgSceneManager.smali`**.
   * Vá method **`isGmsRestricted`** luôn trả về `false` (`const/4 v0, 0x0; return v0`) → GMS không bị đóng băng nền ngay cả không cần module ngoài.
2. **Sửa nhận diện hệ thống & Spoof Bootloader cho Play Integrity (`framework.jar`)**:
   * Trong `ApplicationPackageManager.smali` (`hasSystemFeature`): móc qua `PropsHookUtils.hasSystemFeature(String, boolean)`.
   * Trong `Instrumentation.smali` (`onNewApplication`) và chuỗi chứng chỉ keystore: móc `OplusIdentityFramework.spoofCertificateChain` (`blSpoofPatch`).
3. **Sửa lỗi AOD, Thanh trạng thái & "Thiết bị của tôi" (`SystemUI.apk`)**:
   * Decode `SystemUI.apk` → kiểm tra các file:
     * `SmoothTransitionController.smali` (chuyển cảnh AOD)
     * `AODDisplayUtil.smali` (bật AOD toàn thời gian trên máy cũ)
     * `StatusBarFeatureOption.smali` & `FeatureOption.smali` (sửa crash/ẩn mục `MyDevice` và độ cao tai thỏ/camera đục lỗ `M 0,0 H -30 V 80 H 30 V 0 H 0 Z`).
4. **Sửa hiển thị pin & dung lượng (`Battery.apk` + `power_profile.xml`)**:
   * Kiểm tra hàm `getUIsohValue` trong `Battery.apk` (nếu báo sai/crash trang sức khỏe pin).
   * Thay `my_product/cust/CN/etc/power_profile/power_profile.xml` bằng `power_profile.xml` thật của `t2s` (pin 4800 mAh).
5. **Tắt tính năng phần cứng OPPO không có trên Samsung**:
   * Xóa prop: `persist.oplus.software.audio.right_volume_key`, `persist.oplus.software.alertslider.location`, `persist.vendor.display.pxlw.iris_feature`, `ro.oplus.display.brightness.apollo*`, `persist.brightness.apollo`.
   * Xóa file: `my_product/vendor/etc/display_apollo_list.xml`, `my_product/etc/fusionlight_profile/*`, `my_product/etc/extension/sys_game_manager_config.json`, `sys_graphic_enhancement_config.json`.

---

## 4. Tương thích Vendor Android 11 (`VNDK 30`) & `super` 10.64 GiB của `SM-G996N`

1. **SELinux 30.0 Mapping (bắt buộc khi giữ SELinux Enforcing trên Android 15/16/17 + Vendor 11)**:
   * ColorOS 16/17 mới thường lược bỏ hoặc thiếu rule tương thích `30.0.cil` trong `system/etc/selinux/mapping/`, `system_ext/etc/selinux/mapping/`, `product/etc/selinux/mapping/`.
   * `toraidl/coloros_port` giải quyết bằng cách copy bộ `android11_vendor` mapping `30.0.cil` vào 3 thư mục trên và vá `vendor_file_contexts` để tránh nhãn SELinux cũ gây treo boot. (Khi chạy dạng GSI thông thường, dùng **HariKernel Permissive** + `sepolicy.rule` sẽ đơn giản hơn nhiều).
2. **NFC HIDL 1.2 trên VNDK 30**:
   * Stock `SM-G996N` dùng `android.hardware.nfc@1.2::INfc/default` (`NXP SN100U`). ColorOS Android 16/17 mặc định dùng `NfcNci` mới cho AIDL NFC nên sẽ không bật được NFC. Phải thay `system/priv-app/NfcNci` bằng gói `nfc_fix_a16_v2` hỗ trợ HIDL `1.2`.
3. **Bố cục 8 phân vùng Oplus vs `super` 10.64 GiB của `t2s`**:
   * ROM ColorOS gốc chia ra 8 phân vùng riêng (`MY_PRODUCT`, `MY_BIGBALL`, `MY_CARRIER`, `MY_ENGINEERING`, `MY_HEYTAP`, `MY_MANIFEST`, `MY_REGION`, `MY_STOCK`), trong khi `super` (`sda28`) của `SM-G996N` chỉ có **10.64 GiB** (`11,429,478,400` bytes) và bảng dynamic chỉ có `system`, `vendor`, `product`, `odm`.
   * Khi cài dạng **GSI**, toàn bộ `my_*` đã được gộp sẵn vào một ảnh `system.img` duy nhất. Khi muốn flash/resize ảnh lớn qua `fastbootd`, recovery Samsung cần được patch hỗ trợ `fastbootd` (như **`Johx22/Patch-Recovery`**).

---

## 5. Bộ LSPosed Modules khuyên dùng trên ColorOS 15/16/17

| Module LSPosed | Scope bắt buộc | Tác dụng |
| :--- | :--- | :--- |
| **[ByteJuno/fcmfix-coloros](https://github.com/ByteJuno/fcmfix-coloros)** | `android` (System Framework) + `com.oplus.battery` | Chống ColorOS chặn đẩy thông báo Google FCM khi tắt màn hình / vuốt đa nhiệm |
| **[fankes/ColorOSNotifyIcon](https://github.com/fankes/ColorOSNotifyIcon)** | `com.android.systemui` | Chuẩn hóa icon thông báo trên thanh trạng thái ColorOS |
| **[luckyzyx/LuckyTool](https://github.com/luckyzyx/LuckyTool)** hoặc **[suqi8/OShin](https://github.com/suqi8/OShin)** | `android`, `com.android.systemui`, `com.android.settings`, `com.oplus.battery`... | Mở khóa nhiều tùy chỉnh bị ẩn của ColorOS (tần số quét, xóa cảnh báo, giao diện, tối ưu hệ thống) |
| **Hide My Applist (HMA)** | `android` | Ẩn danh sách app Root/LSPosed khỏi app ngân hàng VN & VNeID |
