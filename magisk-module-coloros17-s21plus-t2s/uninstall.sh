#!/system/bin/sh
# Restore NFC packages disabled by the module on uninstall
pm enable --user 0 com.android.nfc 2>/dev/null || true
pm enable --user 0 com.oplus.nfcengineertest 2>/dev/null || true
pm enable --user 0 com.oplus.statistics.rom 2>/dev/null || true
pm enable --user 0 com.oplus.onetrace 2>/dev/null || true
pm enable --user 0 com.heytap.quicksearchbox 2>/dev/null || true
pm enable --user 0 com.heytap.mcs 2>/dev/null || true
pm enable --user 0 com.oplus.dmp 2>/dev/null || true
pm enable --user 0 com.oplus.tips 2>/dev/null || true
pm enable --user 0 com.heytap.accessory 2>/dev/null || true
pm enable --user 0 com.oplus.sau 2>/dev/null || true
pm enable --user 0 com.oplus.romupdate 2>/dev/null || true
pm enable --user 0 com.oplus.logkit 2>/dev/null || true
settings delete global device_idle_constants >/dev/null 2>&1 || true
settings put global wifi_scan_always_enabled 1 2>/dev/null || true
settings put global ble_scan_always_enabled 1 2>/dev/null || true
settings put secure oplus_customize_screen_refresh_rate 3 2>/dev/null || true
pm enable --user 0 com.oplus.gesture 2>/dev/null || true
