# RRO Overlay Nguồn cho Galaxy S21+ (`t2s`) trên ColorOS GSI

Thư mục này chứa mã nguồn Runtime Resource Overlay (RRO) hoàn chỉnh để sửa **độ sáng tự động (26 ngưỡng lux / 27 mức nits)**, **đường cong độ sáng 460 bước (`0..459` ↔ `2..900 nits`)**, **tai thỏ đục lỗ camera (`M 0,0 H -30 V 80 H 30 V 0 H 0 Z`)**, **chiều cao thanh trạng thái (`95px`)**, **120Hz mặc định**, **USB Tethering (`rndis0`)** và **5G SA/NSA** cho `SM-G996N` (`t2s`).

## Cách biên dịch thành APK overlay trên macOS (cần Android SDK `build-tools`)

```bash
SDK_PLAT="$HOME/Library/Android/sdk/platforms/android-35/android.jar"
AAPT2="$HOME/Library/Android/sdk/build-tools/35.0.0/aapt2"

mkdir -p build/compiled
"$AAPT2" compile --dir res -o build/compiled/res.zip
"$AAPT2" link \
  -o build/t2s-display-overlay-unsigned.apk \
  -I "$SDK_PLAT" \
  --manifest AndroidManifest.xml \
  build/compiled/res.zip

# Signing note: build without APK Signature Scheme v4. The SDK creates a
# sibling `.idsig` sidecar when v4 is enabled; Magisk/EROFS file replacement can
# stale this sidecar, and Android 17 then rejects the package before
# OverlayManager registers the RRO. The APK uses v2/v3 signatures, so v4 is
# unnecessary for a preinstalled overlay.

```

Sau khi đặt APK đã ký vào `system/product/overlay/`, chạy lại `./scripts/build_coloros_fix_module.sh` để gói luôn RRO overlay vào file ZIP Magisk/KernelSU.
