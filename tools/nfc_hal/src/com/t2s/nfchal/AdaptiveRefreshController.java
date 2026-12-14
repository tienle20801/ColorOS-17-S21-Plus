package com.t2s.nfchal;

import android.content.AttributionSource;
import android.database.ContentObserver;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Process;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileReader;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/**
 * Smart Touch-Boost & 4-Band Adaptive Refresh Rate controller (T2sSmartVrr).
 *
 * - Strictly honors ColorOS Screen refresh rate setting (secure/oplus_customize_screen_refresh_rate):
 *   - 0 (Auto select): active — steps across all 4 hardware HWC modes on S21+ (120 -> 96 -> 60 -> 48 Hz)
 *     using IOplusScreenMode base vote + DisplayModeDirector system/peak_refresh_rate.
 *   - 2 (Standard 60Hz) / 3 (High 120Hz): releases vote and stays inactive.
 * - Never writes to secure/oplus_customize_screen_refresh_rate.
 */
final class AdaptiveRefreshController {
    private static final String TAG = "T2sSmartVrr";

    private static final int SETTING_MODE_AUTO = 0;
    private static final int SETTING_MODE_60 = 2;
    private static final int SETTING_MODE_120 = 3;

    private static final int VOTE_NONE = 0;
    private static final int RATE_ID_120 = 3;

    private static final int HZ_NONE = 0;
    private static final int HZ_48 = 48;
    private static final int HZ_60 = 60;
    private static final int HZ_96 = 96;
    private static final int HZ_120 = 120;

    private static final String PEAK_48 = "48.000004";
    private static final String PEAK_60 = "60.000004";
    private static final String PEAK_96 = "96.00001";
    private static final String PEAK_120 = "120.00001";

    private static final String PROP_ENABLE = "persist.t2s.vrr.enable";
    private static final String PROP_MIN_HZ = "persist.t2s.vrr.min_hz";
    private static final String PROP_HOLD_120_MS = "persist.t2s.vrr.hold_120_ms";
    private static final String PROP_HOLD_96_MS = "persist.t2s.vrr.hold_96_ms";
    private static final String PROP_HOLD_60_MS = "persist.t2s.vrr.hold_60_ms";
    private static final String PROP_FLING_120_MS = "persist.t2s.vrr.fling_120_ms";
    private static final String PROP_FLING_96_MS = "persist.t2s.vrr.fling_96_ms";
    private static final String PROP_WAKE_120_MS = "persist.t2s.vrr.wake_120_ms";
    private static final String PROP_LP_60_MS = "persist.t2s.vrr.lp_60_ms";

    private static final long DEFAULT_HOLD_120_MS = 1000L;
    private static final long DEFAULT_HOLD_96_MS = 1500L;
    private static final long DEFAULT_HOLD_60_MS = 3500L;
    private static final long DEFAULT_FLING_120_MS = 1800L;
    private static final long DEFAULT_FLING_96_MS = 1800L;
    private static final long DEFAULT_WAKE_120_MS = 2000L;
    private static final long DEFAULT_LP_60_MS = 2000L;

    private static final int EV_SYN = 0x00;
    private static final int EV_KEY = 0x01;
    private static final int EV_ABS = 0x03;

    private static final int BTN_TOUCH = 0x014a;
    private static final int KEY_DT2W_LPM = 0x01c7;
    private static final int ABS_MT_POSITION_X = 0x0035;
    private static final int ABS_MT_POSITION_Y = 0x0036;
    private static final int ABS_MT_TRACKING_ID = 0x0039;

    private static final int INPUT_EVENT_SIZE = 24;
    private static final int READ_EVENTS_BATCH = 16;

    private static final int FLING_DIST_PX = 180;
    private static final long FLING_MAX_DT_MS = 380L;

    private static volatile AdaptiveRefreshController sInstance;

    private Handler mHandler;

    private boolean mScreenOn = false;
    private boolean mTouching = false;
    private int mAppliedVoteRate = VOTE_NONE;
    private int mAppliedPeakHz = HZ_NONE;
    private int mPendingNextHz = HZ_NONE;
    private boolean mLastTouchWasFling = false;
    private int mUserSettingMode = SETTING_MODE_AUTO;
    private boolean mLowPower = false;

    private Method mSpGet;

    // SettingsProvider Binder cache
    private final IBinder mClientToken = new Binder();
    private Object mSettingsProvider;
    private IBinder mSettingsBinder;
    private IBinder.DeathRecipient mSettingsDeath;
    private Method mProviderCallMethod;
    private int mProviderCallParamCount = 0;
    private AttributionSource mAttributionSource;

    private final Bundle mPutPeak120Args = new Bundle();
    private final Bundle mPutPeak96Args = new Bundle();
    private final Bundle mPutPeak60Args = new Bundle();
    private final Bundle mPutPeak48Args = new Bundle();

    // IOplusScreenMode Binder cache
    private final IBinder mVoteToken = new Binder();
    private Object mScreenMode;
    private IBinder mScreenModeBinder;
    private IBinder.DeathRecipient mScreenModeDeath;
    private Method mRequestRateMethod;

    // IContentService observer cache
    private IBinder mContentBinder;
    private IBinder.DeathRecipient mContentDeath;
    private ContentObserver mSettingsObserver;
    private boolean mObserverRegistered = false;
    private boolean mObserverUnsupported = false;

    private final Runnable mPostTapSyncTask = new Runnable() {
        @Override
        public void run() {
            if (!mScreenOn || mTouching) return;
            handleSettingsChanged();
        }
    };

    private final Runnable mStepDownTask = new Runnable() {
        @Override
        public void run() {
            if (!mScreenOn || mTouching) return;
            if (!mObserverRegistered) {
                mUserSettingMode = readUserSettingMode();
                mLowPower = readLowPowerMode();
            }
            if (!isAutoModeActive()) {
                releaseAutoControl("non_auto_step", mUserSettingMode != SETTING_MODE_60);
                return;
            }
            int targetHz = mPendingNextHz;
            mPendingNextHz = HZ_NONE;
            if (targetHz == HZ_NONE) return;
            if (mLowPower && targetHz > HZ_60) {
                targetHz = HZ_60;
            }
            applyAutoBand(targetHz, "step_down_" + targetHz);

            if (targetHz == HZ_96) {
                long delay = mLastTouchWasFling
                        ? getPropLong(PROP_FLING_96_MS, DEFAULT_FLING_96_MS)
                        : getPropLong(PROP_HOLD_96_MS, DEFAULT_HOLD_96_MS);
                scheduleNextStep(HZ_60, delay);
            } else if (targetHz == HZ_60 && getMinHz() <= HZ_48) {
                long delay = mLowPower
                        ? getPropLong(PROP_LP_60_MS, DEFAULT_LP_60_MS)
                        : getPropLong(PROP_HOLD_60_MS, DEFAULT_HOLD_60_MS);
                scheduleNextStep(HZ_48, delay);
            }
        }
    };

    private AdaptiveRefreshController() {
        mPutPeak120Args.putString("value", PEAK_120);
        mPutPeak96Args.putString("value", PEAK_96);
        mPutPeak60Args.putString("value", PEAK_60);
        mPutPeak48Args.putString("value", PEAK_48);
    }

    static void startAsync() {
        if (sInstance != null) return;
        try {
            AdaptiveRefreshController ctrl = new AdaptiveRefreshController();
            HandlerThread ht = new HandlerThread("T2sSmartVrr", Process.THREAD_PRIORITY_URGENT_DISPLAY);
            ht.start();
            ctrl.mHandler = new Handler(ht.getLooper());
            sInstance = ctrl;
            ctrl.mHandler.post(ctrl::initOnHandler);
        } catch (Throwable t) {
            Log.w(TAG, "Failed to start AdaptiveRefreshController", t);
        }
    }

    static void notifyEarlyWake() {
        AdaptiveRefreshController ctrl = sInstance;
        if (ctrl == null || ctrl.mHandler == null) return;
        ctrl.mHandler.postAtFrontOfQueue(() -> ctrl.handleScreenState(true, "early_wake"));
    }

    static void notifyDisplayState(boolean screenOn) {
        AdaptiveRefreshController ctrl = sInstance;
        if (ctrl == null || ctrl.mHandler == null) return;
        ctrl.mHandler.postAtFrontOfQueue(() -> ctrl.handleScreenState(screenOn, screenOn ? "display_on" : "display_off"));
    }

    private void initOnHandler() {
        initSystemProperties();
        ensureSettingsProvider();
        ensureScreenModeService();
        registerSettingsObservers();
        mUserSettingMode = readUserSettingMode();
        mLowPower = readLowPowerMode();

        Thread touchThread = new Thread(this::runEvdevLoop, "T2sTouchEvdev");
        touchThread.setDaemon(true);
        touchThread.start();
        Log.i(TAG, "Initialized T2sSmartVrr 4-band (mode=" + mUserSettingMode + ", lowPower=" + mLowPower
                + ", minHz=" + getMinHz() + ", observer=" + mObserverRegistered + ")");

        if (mScreenOn) {
            handleScreenState(true, "init_screen_on");
        }
    }

    private boolean isAutoModeActive() {
        return isVrrEnabled() && mUserSettingMode == SETTING_MODE_AUTO;
    }

    private int getMinHz() {
        long val = getPropLong(PROP_MIN_HZ, HZ_48);
        return (val >= HZ_60) ? HZ_60 : HZ_48;
    }

    private void handleSettingsChanged() {
        int oldMode = mUserSettingMode;
        boolean oldLowPower = mLowPower;
        int newMode = readUserSettingMode();
        boolean newLowPower = readLowPowerMode();
        mUserSettingMode = newMode;
        mLowPower = newLowPower;

        if (oldMode == newMode && oldLowPower == newLowPower) {
            return;
        }
        if (oldMode != newMode) {
            Log.i(TAG, "User refresh_rate_mode changed: " + oldMode + " -> " + newMode);
        }

        if (!isAutoModeActive()) {
            releaseAutoControl("mode_" + newMode, newMode != SETTING_MODE_60);
            return;
        }

        if (mScreenOn) {
            if (mLowPower) {
                applyAutoBand(HZ_60, "low_power");
                if (!mTouching && getMinHz() <= HZ_48) {
                    scheduleNextStep(HZ_48, getPropLong(PROP_LP_60_MS, DEFAULT_LP_60_MS));
                }
            } else {
                mLastTouchWasFling = false;
                applyAutoBand(HZ_120, "mode_auto");
                if (!mTouching) {
                    scheduleNextStep(HZ_96, getPropLong(PROP_HOLD_120_MS, DEFAULT_HOLD_120_MS));
                }
            }
        }
    }

    private void handleScreenState(boolean screenOn, String reason) {
        mScreenOn = screenOn;
        if (!screenOn) {
            mTouching = false;
            mHandler.removeCallbacks(mPostTapSyncTask);
            releaseAutoControl("display_off", true);
            return;
        }
        if (!mObserverRegistered && !mObserverUnsupported) {
            registerSettingsObservers();
        }
        mUserSettingMode = readUserSettingMode();
        mLowPower = readLowPowerMode();

        if (!isAutoModeActive()) {
            releaseAutoControl("non_auto_wake", mUserSettingMode != SETTING_MODE_60);
            return;
        }
        if (mLowPower) {
            applyAutoBand(HZ_60, "low_power_wake");
            if (getMinHz() <= HZ_48) {
                scheduleNextStep(HZ_48, getPropLong(PROP_LP_60_MS, DEFAULT_LP_60_MS));
            }
            return;
        }
        mLastTouchWasFling = false;
        applyAutoBand(HZ_120, reason);
        scheduleNextStep(HZ_96, getPropLong(PROP_WAKE_120_MS, DEFAULT_WAKE_120_MS));
    }

    private void handleTouchDown() {
        if (!mScreenOn) return;
        mTouching = true;
        mHandler.removeCallbacks(mPostTapSyncTask);
        mHandler.removeCallbacks(mStepDownTask);
        mPendingNextHz = HZ_NONE;

        if (!mObserverRegistered) {
            mUserSettingMode = readUserSettingMode();
            mLowPower = readLowPowerMode();
        }
        if (!isAutoModeActive()) {
            releaseAutoControl("non_auto_touch", mUserSettingMode != SETTING_MODE_60);
            return;
        }
        if (mLowPower) {
            applyAutoBand(HZ_60, "low_power_touch");
            return;
        }
        applyAutoBand(HZ_120, "touch_down");
    }

    private void handleTouchUp(boolean isFling) {
        mTouching = false;
        if (!mScreenOn) return;
        if (!mObserverRegistered) {
            mHandler.removeCallbacks(mPostTapSyncTask);
            mHandler.postDelayed(mPostTapSyncTask, 150L);
        }
        if (!isAutoModeActive()) {
            releaseAutoControl("non_auto_touch_up", mUserSettingMode != SETTING_MODE_60);
            return;
        }
        if (mLowPower) {
            applyAutoBand(HZ_60, "low_power_touch_up");
            if (getMinHz() <= HZ_48) {
                scheduleNextStep(HZ_48, getPropLong(PROP_LP_60_MS, DEFAULT_LP_60_MS));
            }
            return;
        }
        mLastTouchWasFling = isFling;
        applyAutoBand(HZ_120, isFling ? "fling_hold" : "touch_up");
        long delay = isFling
                ? getPropLong(PROP_FLING_120_MS, DEFAULT_FLING_120_MS)
                : getPropLong(PROP_HOLD_120_MS, DEFAULT_HOLD_120_MS);
        scheduleNextStep(HZ_96, delay);
    }

    private void scheduleNextStep(int nextHz, long delayMs) {
        mHandler.removeCallbacks(mStepDownTask);
        mPendingNextHz = nextHz;
        if (nextHz != HZ_NONE && delayMs > 0L) {
            mHandler.postDelayed(mStepDownTask, delayMs);
        }
    }

    private void runEvdevLoop() {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY);
        } catch (Throwable ignored) {}

        final byte[] buf = new byte[INPUT_EVENT_SIZE * READ_EVENTS_BATCH];
        while (true) {
            String devPath = findTouchDevice();
            try (FileInputStream fis = new FileInputStream(devPath)) {
                Log.i(TAG, "Listening for touch events on " + devPath);
                boolean touchActive = false;
                boolean btnTouchSeen = false;
                long downMs = 0L;
                int startX = 0, startY = 0;
                int curX = 0, curY = 0;
                boolean hasStartX = false, hasStartY = false;

                while (true) {
                    int n = fis.read(buf);
                    if (n < 0) break;
                    int offset = 0;
                    while (offset + INPUT_EVENT_SIZE <= n) {
                        int type = (buf[offset + 16] & 0xFF) | ((buf[offset + 17] & 0xFF) << 8);
                        int code = (buf[offset + 18] & 0xFF) | ((buf[offset + 19] & 0xFF) << 8);
                        int value = (buf[offset + 20] & 0xFF)
                                | ((buf[offset + 21] & 0xFF) << 8)
                                | ((buf[offset + 22] & 0xFF) << 16)
                                | ((buf[offset + 23] & 0xFF) << 24);
                        offset += INPUT_EVENT_SIZE;

                        if (type == EV_KEY) {
                            if (code == KEY_DT2W_LPM) {
                                continue;
                            }
                            if (code == BTN_TOUCH) {
                                btnTouchSeen = true;
                                if (value == 1 && !touchActive) {
                                    touchActive = true;
                                    downMs = SystemClock.elapsedRealtime();
                                    hasStartX = false;
                                    hasStartY = false;
                                    if (mScreenOn) {
                                        mHandler.postAtFrontOfQueue(this::handleTouchDown);
                                    }
                                } else if (value == 0 && touchActive) {
                                    touchActive = false;
                                    long dt = SystemClock.elapsedRealtime() - downMs;
                                    int dx = hasStartX ? Math.abs(curX - startX) : 0;
                                    int dy = hasStartY ? Math.abs(curY - startY) : 0;
                                    final boolean isFling = (dx + dy) >= FLING_DIST_PX && dt <= FLING_MAX_DT_MS;
                                    if (mScreenOn) {
                                        mHandler.post(() -> handleTouchUp(isFling));
                                    }
                                }
                            }
                        } else if (type == EV_ABS) {
                            if (code == ABS_MT_POSITION_X) {
                                curX = value;
                                if (!hasStartX) {
                                    startX = value;
                                    hasStartX = true;
                                }
                            } else if (code == ABS_MT_POSITION_Y) {
                                curY = value;
                                if (!hasStartY) {
                                    startY = value;
                                    hasStartY = true;
                                }
                            } else if (code == ABS_MT_TRACKING_ID && !btnTouchSeen) {
                                if (value >= 0 && !touchActive) {
                                    touchActive = true;
                                    downMs = SystemClock.elapsedRealtime();
                                    hasStartX = false;
                                    hasStartY = false;
                                    if (mScreenOn) {
                                        mHandler.postAtFrontOfQueue(this::handleTouchDown);
                                    }
                                } else if (value == -1 && touchActive) {
                                    touchActive = false;
                                    long dt = SystemClock.elapsedRealtime() - downMs;
                                    int dx = hasStartX ? Math.abs(curX - startX) : 0;
                                    int dy = hasStartY ? Math.abs(curY - startY) : 0;
                                    final boolean isFling = (dx + dy) >= FLING_DIST_PX && dt <= FLING_MAX_DT_MS;
                                    if (mScreenOn) {
                                        mHandler.post(() -> handleTouchUp(isFling));
                                    }
                                }
                            }
                        } else if (type == EV_SYN) {
                            // No-op per frame sync
                        }
                    }
                }
            } catch (Throwable t) {
                Log.w(TAG, "Touch evdev reader error on " + devPath + ": " + t.getMessage());
            }
            SystemClock.sleep(1000L);
        }
    }

    private String findTouchDevice() {
        File inputDir = new File("/sys/class/input");
        File[] entries = inputDir.listFiles();
        if (entries != null) {
            for (File entry : entries) {
                String name = entry.getName();
                if (!name.startsWith("event")) continue;
                File nameFile = new File(entry, "device/name");
                if (!nameFile.canRead()) continue;
                try (BufferedReader br = new BufferedReader(new FileReader(nameFile))) {
                    String devName = br.readLine();
                    if ("sec_touchscreen".equals(devName != null ? devName.trim() : null)) {
                        String node = "/dev/input/" + name;
                        if (new File(node).exists()) {
                            return node;
                        }
                    }
                } catch (Throwable ignored) {}
            }
        }
        return "/dev/input/event8";
    }

    private Bundle bundleForHz(int hz) {
        switch (hz) {
            case HZ_48: return mPutPeak48Args;
            case HZ_60: return mPutPeak60Args;
            case HZ_96: return mPutPeak96Args;
            default: return mPutPeak120Args;
        }
    }

    private void applyAutoBand(int targetHz, String reason) {
        int minHz = getMinHz();
        if (targetHz < minHz) {
            targetHz = minHz;
        }
        applyBaseVote120(reason);
        if (mAppliedPeakHz == targetHz) return;

        long t0 = SystemClock.elapsedRealtime();
        Bundle args = bundleForHz(targetHz);
        boolean ok = invokeSettingsCall("PUT_system", "peak_refresh_rate", args) != null;
        if (!ok) {
            cleanupSettingsProvider();
            ok = invokeSettingsCall("PUT_system", "peak_refresh_rate", args) != null;
        }
        long dt = SystemClock.elapsedRealtime() - t0;
        if (ok) {
            mAppliedPeakHz = targetHz;
            Log.i(TAG, "Switched Auto VRR band=" + targetHz + "Hz reason=" + reason + " in " + dt + "ms");
        } else {
            Log.w(TAG, "Failed to switch Auto VRR band=" + targetHz + "Hz reason=" + reason + " in " + dt + "ms");
        }
    }

    private void releaseAutoControl(String reason, boolean restorePeak120) {
        mHandler.removeCallbacks(mStepDownTask);
        mPendingNextHz = HZ_NONE;
        releaseBaseVote(reason);
        if (restorePeak120 && mAppliedPeakHz != HZ_NONE && mAppliedPeakHz != HZ_120) {
            invokeSettingsCall("PUT_system", "peak_refresh_rate", mPutPeak120Args);
        }
        mAppliedPeakHz = HZ_NONE;
    }

    private void applyBaseVote120(String reason) {
        if (mAppliedVoteRate == RATE_ID_120) return;
        long t0 = SystemClock.elapsedRealtime();
        boolean ok = invokeScreenModeVote(true, RATE_ID_120);
        long dt = SystemClock.elapsedRealtime() - t0;
        if (ok) {
            mAppliedVoteRate = RATE_ID_120;
            Log.i(TAG, "Acquired Auto base 120Hz vote reason=" + reason + " in " + dt + "ms");
        } else {
            Log.w(TAG, "Failed to acquire Auto base 120Hz vote reason=" + reason + " in " + dt + "ms");
        }
    }

    private void releaseBaseVote(String reason) {
        if (mAppliedVoteRate == VOTE_NONE) return;
        long t0 = SystemClock.elapsedRealtime();
        boolean ok = invokeScreenModeVote(false, 0);
        long dt = SystemClock.elapsedRealtime() - t0;
        mAppliedVoteRate = VOTE_NONE;
        if (ok) {
            Log.i(TAG, "Released Auto VRR vote reason=" + reason + " in " + dt + "ms");
        } else {
            Log.w(TAG, "Release Auto VRR vote returned false/error reason=" + reason + " in " + dt + "ms");
        }
    }

    private boolean invokeScreenModeVote(boolean open, int rateId) {
        if (ensureScreenModeService()) {
            try {
                Object res = mRequestRateMethod.invoke(mScreenMode, open, rateId, mVoteToken);
                return Boolean.TRUE.equals(res);
            } catch (Throwable t) {
                Log.w(TAG, "requestRefreshRateWithToken(" + open + ", " + rateId + ") failed: " + t);
            }
        }
        cleanupScreenModeService();
        if (ensureScreenModeService()) {
            try {
                Object res = mRequestRateMethod.invoke(mScreenMode, open, rateId, mVoteToken);
                return Boolean.TRUE.equals(res);
            } catch (Throwable t) {
                Log.w(TAG, "requestRefreshRateWithToken retry failed: " + t);
            }
        }
        return false;
    }

    private boolean ensureScreenModeService() {
        if (mScreenMode != null && mScreenModeBinder != null && mScreenModeBinder.isBinderAlive()
                && mRequestRateMethod != null) {
            return true;
        }
        cleanupScreenModeService();
        try {
            Class<?> smCls = Class.forName("android.os.ServiceManager");
            IBinder binder = (IBinder) smCls.getMethod("getService", String.class).invoke(null, "oplusscreenmode");
            if (binder == null || !binder.isBinderAlive()) return false;

            Class<?> stubCls = Class.forName("com.oplus.screenmode.IOplusScreenMode$Stub");
            Object proxy = stubCls.getMethod("asInterface", IBinder.class).invoke(null, binder);
            if (proxy == null) return false;

            Method reqMethod = proxy.getClass().getMethod(
                    "requestRefreshRateWithToken", boolean.class, int.class, IBinder.class);

            IBinder.DeathRecipient dr = () -> {
                if (mHandler != null) {
                    mHandler.post(() -> {
                        cleanupScreenModeService();
                        mAppliedVoteRate = VOTE_NONE;
                    });
                }
            };
            binder.linkToDeath(dr, 0);

            mScreenMode = proxy;
            mScreenModeBinder = binder;
            mScreenModeDeath = dr;
            mRequestRateMethod = reqMethod;
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "ensureScreenModeService failed: " + t);
            cleanupScreenModeService();
            return false;
        }
    }

    private void cleanupScreenModeService() {
        if (mScreenModeBinder != null && mScreenModeDeath != null) {
            try {
                mScreenModeBinder.unlinkToDeath(mScreenModeDeath, 0);
            } catch (Throwable ignored) {}
        }
        mScreenMode = null;
        mScreenModeBinder = null;
        mScreenModeDeath = null;
        mRequestRateMethod = null;
    }

    private int readUserSettingMode() {
        Bundle res = invokeSettingsCall("GET_secure", "oplus_customize_screen_refresh_rate", new Bundle());
        if (res == null) {
            return mUserSettingMode;
        }
        String val = res.getString("value");
        if (val == null || val.trim().isEmpty()) {
            return SETTING_MODE_AUTO;
        }
        try {
            return Integer.parseInt(val.trim());
        } catch (NumberFormatException e) {
            return mUserSettingMode;
        }
    }

    private boolean readLowPowerMode() {
        Bundle res = invokeSettingsCall("GET_global", "low_power", new Bundle());
        if (res == null) {
            return mLowPower;
        }
        return "1".equals(res.getString("value"));
    }

    private void registerSettingsObservers() {
        if (mObserverRegistered && mContentBinder != null && mContentBinder.isBinderAlive()) {
            return;
        }
        cleanupContentService();
        try {
            Class<?> smCls = Class.forName("android.os.ServiceManager");
            IBinder binder = (IBinder) smCls.getMethod("getService", String.class).invoke(null, "content");
            if (binder == null || !binder.isBinderAlive()) return;

            Class<?> stubCls = Class.forName("android.content.IContentService$Stub");
            Object cs = stubCls.getMethod("asInterface", IBinder.class).invoke(null, binder);
            if (cs == null) return;

            if (mSettingsObserver == null) {
                mSettingsObserver = new ContentObserver(mHandler) {
                    @Override
                    public void onChange(boolean selfChange) {
                        handleSettingsChanged();
                    }
                };
            }

            Method getCO = ContentObserver.class.getMethod("getContentObserver");
            Object iObs = getCO.invoke(mSettingsObserver);
            if (iObs == null) return;

            Class<?> iObsCls = Class.forName("android.database.IContentObserver");
            Method reg5 = null;
            Method reg3 = null;
            try {
                reg5 = cs.getClass().getMethod("registerContentObserver",
                        Uri.class, boolean.class, iObsCls, int.class, int.class);
            } catch (NoSuchMethodException ignored) {
                reg3 = cs.getClass().getMethod("registerContentObserver",
                        Uri.class, boolean.class, iObsCls);
            }

            Uri rrUri = Settings.Secure.getUriFor("oplus_customize_screen_refresh_rate");
            Uri lpUri = Settings.Global.getUriFor("low_power");
            if (reg5 != null) {
                reg5.invoke(cs, rrUri, false, iObs, 0, 36);
                reg5.invoke(cs, lpUri, false, iObs, 0, 36);
            } else {
                reg3.invoke(cs, rrUri, false, iObs);
                reg3.invoke(cs, lpUri, false, iObs);
            }

            IBinder.DeathRecipient dr = () -> {
                if (mHandler != null) {
                    mHandler.post(() -> {
                        cleanupContentService();
                        mObserverRegistered = false;
                    });
                }
            };
            binder.linkToDeath(dr, 0);

            mContentBinder = binder;
            mContentDeath = dr;
            mObserverRegistered = true;
            Log.i(TAG, "Registered ContentObserver for refresh_rate & low_power");
        } catch (Throwable t) {
            Throwable cause = t.getCause();
            if (cause instanceof SecurityException) {
                mObserverUnsupported = true;
                Log.i(TAG, "ContentObserver unavailable for native daemon PID; using post-tap/wake sync");
            } else {
                Log.w(TAG, "registerSettingsObservers failed: " + (cause != null ? cause : t));
            }
            cleanupContentService();
            mObserverRegistered = false;
        }
    }

    private void cleanupContentService() {
        if (mContentBinder != null && mContentDeath != null) {
            try {
                mContentBinder.unlinkToDeath(mContentDeath, 0);
            } catch (Throwable ignored) {}
        }
        mContentBinder = null;
        mContentDeath = null;
    }

    private Bundle invokeSettingsCall(String method, String arg, Bundle extras) {
        if (!ensureSettingsProvider()) return null;
        try {
            Object res;
            if (mProviderCallParamCount == 5) {
                res = mProviderCallMethod.invoke(mSettingsProvider, mAttributionSource, "settings", method, arg, extras);
            } else {
                res = mProviderCallMethod.invoke(mSettingsProvider, "root", "settings", method, arg, extras);
            }
            if (res instanceof Bundle) {
                return (Bundle) res;
            }
            return (res != null) ? (Bundle) res : Bundle.EMPTY;
        } catch (Throwable t) {
            Log.w(TAG, "IContentProvider.call(" + method + ") failed: " + t);
            cleanupSettingsProvider();
            return null;
        }
    }

    private boolean ensureSettingsProvider() {
        if (mSettingsProvider != null && mSettingsBinder != null && mSettingsBinder.isBinderAlive()
                && mProviderCallMethod != null) {
            return true;
        }
        cleanupSettingsProvider();
        try {
            if (mAttributionSource == null) {
                mAttributionSource = new AttributionSource.Builder(0)
                        .setPackageName("root")
                        .build();
            }
            Class<?> smCls = Class.forName("android.os.ServiceManager");
            IBinder amBinder = (IBinder) smCls.getMethod("getService", String.class).invoke(null, "activity");
            if (amBinder == null || !amBinder.isBinderAlive()) return false;

            Class<?> iamStub = Class.forName("android.app.IActivityManager$Stub");
            Object iam = iamStub.getMethod("asInterface", IBinder.class).invoke(null, amBinder);
            if (iam == null) return false;

            Method getCp = iam.getClass().getMethod(
                    "getContentProviderExternal", String.class, int.class, IBinder.class, String.class);
            Object holder = getCp.invoke(iam, "settings", 0, mClientToken, "*t2s_vrr*");
            if (holder == null) return false;

            Field provField = holder.getClass().getField("provider");
            Object provider = provField.get(holder);
            if (!(provider instanceof IInterface)) return false;

            IBinder provBinder = ((IInterface) provider).asBinder();
            if (provBinder == null || !provBinder.isBinderAlive()) return false;

            Method call5 = null;
            Method call4 = null;
            for (Method m : provider.getClass().getMethods()) {
                if (!"call".equals(m.getName())) continue;
                int count = m.getParameterCount();
                if (count == 5 && m.getParameterTypes()[0] == AttributionSource.class) {
                    call5 = m;
                    break;
                } else if (count == 5 && call4 == null) {
                    call4 = m;
                }
            }
            if (call5 != null) {
                mProviderCallMethod = call5;
                mProviderCallParamCount = 5;
            } else if (call4 != null) {
                mProviderCallMethod = call4;
                mProviderCallParamCount = 4;
            } else {
                return false;
            }

            IBinder.DeathRecipient dr = () -> {
                if (mHandler != null) {
                    mHandler.post(this::cleanupSettingsProvider);
                }
            };
            provBinder.linkToDeath(dr, 0);

            mSettingsProvider = provider;
            mSettingsBinder = provBinder;
            mSettingsDeath = dr;
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "ensureSettingsProvider failed: " + t);
            cleanupSettingsProvider();
            return false;
        }
    }

    private void cleanupSettingsProvider() {
        if (mSettingsBinder != null && mSettingsDeath != null) {
            try {
                mSettingsBinder.unlinkToDeath(mSettingsDeath, 0);
            } catch (Throwable ignored) {}
        }
        mSettingsProvider = null;
        mSettingsBinder = null;
        mSettingsDeath = null;
        mProviderCallMethod = null;
        mProviderCallParamCount = 0;
    }

    private void initSystemProperties() {
        try {
            Class<?> sp = Class.forName("android.os.SystemProperties");
            mSpGet = sp.getMethod("get", String.class, String.class);
        } catch (Throwable ignored) {}
    }

    private boolean isVrrEnabled() {
        return !"0".equals(getProp(PROP_ENABLE, "1"));
    }

    private long getPropLong(String key, long defVal) {
        try {
            return Long.parseLong(getProp(key, String.valueOf(defVal)).trim());
        } catch (Throwable t) {
            return defVal;
        }
    }

    private String getProp(String key, String defVal) {
        if (mSpGet == null) return defVal;
        try {
            Object v = mSpGet.invoke(null, key, defVal);
            return v != null ? v.toString() : defVal;
        } catch (Throwable t) {
            return defVal;
        }
    }
}
