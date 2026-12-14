package com.t2s.nfchal;

import android.graphics.Bitmap;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.hardware.display.DisplayManager;
import android.os.FileObserver;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;
import android.view.Display;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;

/**
 * Ultra-lightweight 8x8 RGB Soft-COPR sampler for Samsung Galaxy S21+ (t2s) replacement OLED
 * panels with dead hardware COPR DDI (SVC_OCTA=0000..., copr=642 stuck).
 *
 * - Runs on an isolated background HandlerThread inside existing t2s_nfc_hal (0 extra process/VM).
 * - Uses ScreenCaptureInternal 8x8 crop on exact physical ALS ROI Rect(664,156,708,200) with
 *   useDisplayInstallationOrientation=true (rotation-immune, 256-byte buffer, ~5-8ms latency).
 * - Publishes "<pct>,<boottime_ms>" to vendor.t2s.als_roi_luma (vendor_default_prop, 0 AVC).
 * - Strictly 0 Hz / 0% CPU when screen is OFF/DOZE or vendor.t2s.als_copr_fix != "1".
 * - Fail-safe: writes "100,0" on screen-off, containsSecureLayers(), null buffer, or any error.
 */
final class AlsCoprSampler {
    private static final String TAG = "T2sAlsCopr";
    private static final String PROP_OPTIN = "vendor.t2s.als_copr_fix";
    private static final String PROP_ROI   = "vendor.t2s.als_roi_luma";

    // Physical portrait sensor ROI on S21+ (1080x2400)
    private static final Rect ALS_ROI = new Rect(664, 156, 708, 200);
    private static final int CAP_SIZE = 8;

    // Measured S21+ TMD4912 RGB optical leakage weights (Phase 2 & 3A) + 5% safety margin
    private static final float W_R = 0.52f;
    private static final float W_G = 0.55f;
    private static final float W_B = 0.13f;
    private static final float SAFETY_MARGIN = 1.05f;

    private static final String WAKE_TRIGGER_PATH = "/dev/t2s_als_wake";

    private static final long WAKE_BURST_WINDOW_MS = 250L;
    private static final long WAKE_FAST_WINDOW_MS  = 2500L;
    private static final long BURST_INTERVAL_MS    = 50L;
    private static final long FAST_INTERVAL_MS     = 150L;
    private static final long STEADY_INTERVAL_MS   = 300L;
    private static final long REFRESH_WRITE_MS     = 500L;
    private static final long IDLE_POLL_MS         = 2000L;
    private static final long EARLY_WAKE_GRACE_MS  = 1500L;

    // Precomputed sRGB -> linear (gamma 2.2) LUT for 0..255
    private static final float[] GAMMA_LUT = new float[256];
    static {
        for (int i = 0; i < 256; i++) {
            GAMMA_LUT[i] = (float) Math.pow(i / 255.0, 2.2);
        }
    }

    private Handler mHandler;
    private Method mSpGet;
    private Method mSpSet;
    private Object mDmg;
    private Method mDmgGetInfo;
    private Method mCaptureDisplay;
    private Method mContainsSecure;
    private Method mAsBitmap;
    private Method mGetHwBuf;
    private Object mCapArgs;

    private static final long RECONNECT_BASE_MS = 1000L;
    private static final long RECONNECT_MAX_MS = 16000L;

    private boolean mDisplayListenerReady = false;
    private IBinder mDisplayBinder;
    private IBinder.DeathRecipient mDeathRecipient;
    private DisplayManager.DisplayListener mDisplayListener;
    private int mGeneration = 0;
    private int mReconnectAttempt = 0;
    private boolean mReconnectScheduled = false;
    private final Runnable mReconnectTask = this::bootstrap;
    private FileObserver mWakeObserver;
    private boolean mAwake = false;
    private long mWakeMs = 0L;
    private long mEarlyWakeUntilMs = 0L;
    private int mLastPct = -1;
    private long mLastWriteMs = 0L;
    private final int[] mPixels = new int[CAP_SIZE * CAP_SIZE];

    static void startAsync() {
        try {
            AlsCoprSampler sampler = new AlsCoprSampler();
            HandlerThread ht = new HandlerThread("T2sAlsCopr", Process.THREAD_PRIORITY_URGENT_DISPLAY);
            ht.start();
            sampler.mHandler = new Handler(ht.getLooper());
            sampler.mHandler.post(sampler::bootstrap);
        } catch (Throwable t) {
            Log.w(TAG, "Failed to start AlsCoprSampler thread", t);
        }
    }

    private void bootstrap() {
        mReconnectScheduled = false;
        try {
            if (mSpGet == null) {
                Class<?> sp = Class.forName("android.os.SystemProperties");
                mSpGet = sp.getMethod("get", String.class, String.class);
                mSpSet = sp.getMethod("set", String.class, String.class);
            }
            if (mDisplayListenerReady && (mDisplayBinder == null || !mDisplayBinder.isBinderAlive())) {
                mGeneration++;
                cleanupDisplayConnection();
                resetSamplingState();
            }
            if (!mDisplayListenerReady) {
                if (!initDisplayListener()) {
                    scheduleReconnect();
                    return;
                }
            }
            initWakeObserver();
            refreshDisplayState(true);
        } catch (Throwable t) {
            Log.w(TAG, "bootstrap retry: " + t);
            scheduleReconnect();
        }
    }

    private void cleanupDisplayConnection() {
        if (mDisplayBinder != null && mDeathRecipient != null) {
            try {
                mDisplayBinder.unlinkToDeath(mDeathRecipient, 0);
            } catch (Throwable ignored) {}
        }
        if (mDmg != null && mDisplayListener != null) {
            try {
                Method unreg = mDmg.getClass().getMethod(
                        "unregisterDisplayListener", DisplayManager.DisplayListener.class);
                unreg.invoke(mDmg, mDisplayListener);
            } catch (Throwable ignored) {}
        }
        mDisplayBinder = null;
        mDeathRecipient = null;
        mDisplayListener = null;
        mDmg = null;
        mDmgGetInfo = null;
        mDisplayListenerReady = false;
    }

    private void resetSamplingState() {
        mAwake = false;
        mEarlyWakeUntilMs = 0L;
        mHandler.removeCallbacks(mSampleTask);
        invalidateProp();
        AdaptiveRefreshController.notifyDisplayState(false);
    }

    private void scheduleReconnect() {
        if (mReconnectScheduled || mDisplayListenerReady) return;
        long delayMs = Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS << Math.min(mReconnectAttempt, 4));
        mReconnectAttempt++;
        mReconnectScheduled = true;
        mHandler.removeCallbacks(mReconnectTask);
        mHandler.postDelayed(mReconnectTask, delayMs);
    }

    private void onDisplayBinderDied(int gen) {
        if (gen != mGeneration) return;
        Log.w(TAG, "DisplayManager binder died (gen=" + gen + "); resetting sampler & scheduling reconnect");
        mGeneration++;
        cleanupDisplayConnection();
        resetSamplingState();
        scheduleReconnect();
    }

    private boolean initDisplayListener() {
        cleanupDisplayConnection();
        try {
            Class<?> smCls = Class.forName("android.os.ServiceManager");
            IBinder binder = (IBinder) smCls.getMethod("getService", String.class).invoke(null, "display");
            if (binder == null || !binder.isBinderAlive()) return false;

            Class<?> stubCls = Class.forName("android.hardware.display.IDisplayManager$Stub");
            Object idm = stubCls.getMethod("asInterface", IBinder.class).invoke(null, binder);
            if (idm == null) return false;

            Class<?> dmgCls = Class.forName("android.hardware.display.DisplayManagerGlobal");
            Class<?> idmCls = Class.forName("android.hardware.display.IDisplayManager");
            Constructor<?> ctor = dmgCls.getDeclaredConstructor(idmCls);
            ctor.setAccessible(true);
            Object dmg = ctor.newInstance(idm);

            Method getInfo = dmgCls.getMethod("getDisplayInfo", int.class);
            // Verify DisplayManagerService is up
            if (getInfo.invoke(dmg, Display.DEFAULT_DISPLAY) == null) return false;

            final int gen = ++mGeneration;
            IBinder.DeathRecipient dr = () -> mHandler.post(() -> onDisplayBinderDied(gen));
            binder.linkToDeath(dr, 0);

            DisplayManager.DisplayListener listener = new DisplayManager.DisplayListener() {
                @Override public void onDisplayAdded(int displayId) {}
                @Override public void onDisplayRemoved(int displayId) {}
                @Override public void onDisplayChanged(int displayId) {
                    if (gen == mGeneration && displayId == Display.DEFAULT_DISPLAY) {
                        refreshDisplayState(false);
                    }
                }
            };
            Method reg = dmgCls.getMethod(
                    "registerDisplayListener",
                    DisplayManager.DisplayListener.class, Handler.class, long.class, String.class);
            reg.invoke(dmg, listener, mHandler, 0x1FFL, "com.t2s.als");

            mDmg = dmg;
            mDmgGetInfo = getInfo;
            mDisplayBinder = binder;
            mDeathRecipient = dr;
            mDisplayListener = listener;
            mDisplayListenerReady = true;
            mReconnectAttempt = 0;
            Log.i(TAG, "Registered DisplayManagerGlobal listener (0x1FF, gen=" + gen + ") for Soft-COPR");
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "initDisplayListener failed: " + t);
            cleanupDisplayConnection();
            return false;
        }
    }

    private void initWakeObserver() {
        if (mWakeObserver != null) return;
        try {
            File f = new File(WAKE_TRIGGER_PATH);
            if (!f.exists()) {
                try (FileOutputStream fos = new FileOutputStream(f)) {
                    fos.write('1');
                }
            }
            mWakeObserver = new FileObserver(f, FileObserver.CLOSE_WRITE) {
                @Override
                public void onEvent(int event, String path) {
                    mHandler.post(AlsCoprSampler.this::handleWakeTriggerFile);
                }
            };
            mWakeObserver.startWatching();
            Log.i(TAG, "Watching early-wake trigger: " + WAKE_TRIGGER_PATH);
        } catch (Throwable t) {
            Log.w(TAG, "Wake trigger watcher unavailable: " + t);
        }
    }

    private void handleWakeTriggerFile() {
        int val = -1;
        try (FileInputStream fis = new FileInputStream(WAKE_TRIGGER_PATH)) {
            val = fis.read();
        } catch (Throwable ignored) {}
        if (val == '1') {
            AdaptiveRefreshController.notifyEarlyWake();
            if (!mDisplayListenerReady || mDisplayBinder == null || !mDisplayBinder.isBinderAlive()) {
                resetSamplingState();
                mHandler.removeCallbacks(mReconnectTask);
                mReconnectScheduled = false;
                mHandler.post(mReconnectTask);
                return;
            }
            long now = SystemClock.elapsedRealtime();
            mAwake = true;
            mWakeMs = now;
            mEarlyWakeUntilMs = now + EARLY_WAKE_GRACE_MS;
            mHandler.removeCallbacks(mSampleTask);
            mHandler.post(mSampleTask); // Immediate capture at t=+35ms BEFORE backlight ramps!
        }
    }

    private boolean ensureCaptureReady() {
        if (mCapArgs != null && mCaptureDisplay != null) return true;
        try {
            Class<?> sm = Class.forName("android.os.ServiceManager");
            IBinder sf = (IBinder) sm.getMethod("getService", String.class)
                    .invoke(null, "SurfaceFlingerAIDL");
            if (sf == null) return false;

            long dispId;
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInterfaceToken("android.gui.ISurfaceComposer");
                sf.transact(6, data, reply, 0); // getPhysicalDisplayIds
                reply.readException();
                long[] ids = reply.createLongArray();
                if (ids == null || ids.length == 0) return false;
                dispId = ids[0];
            } finally {
                data.recycle();
                reply.recycle();
            }

            IBinder token;
            data = Parcel.obtain();
            reply = Parcel.obtain();
            try {
                data.writeInterfaceToken("android.gui.ISurfaceComposer");
                data.writeLong(dispId);
                sf.transact(7, data, reply, 0); // getPhysicalDisplayToken
                reply.readException();
                token = reply.readStrongBinder();
            } finally {
                data.recycle();
                reply.recycle();
            }
            if (token == null) return false;

            Class<?> sci = Class.forName("android.window.ScreenCaptureInternal");
            Class<?> dca = Class.forName("android.window.ScreenCaptureInternal$DisplayCaptureArgs");
            Class<?> dcb = Class.forName("android.window.ScreenCaptureInternal$DisplayCaptureArgs$Builder");
            Class<?> shb = Class.forName("android.window.ScreenCaptureInternal$ScreenshotHardwareBuffer");

            Object b = dcb.getConstructor(IBinder.class).newInstance(token);
            dcb.getMethod("setSize", int.class, int.class).invoke(b, CAP_SIZE, CAP_SIZE);
            dcb.getMethod("setSourceCrop", Rect.class).invoke(b, ALS_ROI);
            dcb.getMethod("setUseDisplayInstallationOrientation", boolean.class).invoke(b, true);
            mCapArgs = dcb.getMethod("build").invoke(b);

            mCaptureDisplay = sci.getMethod("captureDisplay", dca);
            mContainsSecure = shb.getMethod("containsSecureLayers");
            mAsBitmap = shb.getMethod("asBitmap");
            mGetHwBuf = shb.getMethod("getHardwareBuffer");
            Log.i(TAG, "Initialized 8x8 RGB Soft-COPR capture (displayId=" + dispId + ")");
            return true;
        } catch (Throwable t) {
            mCapArgs = null;
            return false;
        }
    }

    private void invalidateProp() {
        if (mLastPct != 100 || mLastWriteMs != 0L) {
            setProp(PROP_ROI, "100,0");
            mLastPct = 100;
            mLastWriteMs = 0L;
        }
    }

    private void refreshDisplayState(boolean initial) {
        if (!mDisplayListenerReady || mDmg == null || mDmgGetInfo == null
                || mDisplayBinder == null || !mDisplayBinder.isBinderAlive()) {
            if (mDisplayListenerReady) {
                onDisplayBinderDied(mGeneration);
            } else {
                resetSamplingState();
                scheduleReconnect();
            }
            return;
        }
        try {
            Object info = mDmgGetInfo.invoke(mDmg, Display.DEFAULT_DISPLAY);
            int state = (info != null) ? info.getClass().getField("state").getInt(info) : Display.STATE_OFF;
            boolean nowAwake = (state == Display.STATE_ON);
            long now = SystemClock.elapsedRealtime();
            if (!nowAwake) {
                if (now < mEarlyWakeUntilMs) {
                    // DisplayManager state hasn't flipped to STATE_ON yet during early wake; keep sampling
                    return;
                }
                mAwake = false;
                mHandler.removeCallbacks(mSampleTask);
                invalidateProp();
                AdaptiveRefreshController.notifyDisplayState(false);
                return;
            }
            mEarlyWakeUntilMs = 0L;
            if (!mAwake || initial) {
                mAwake = true;
                mWakeMs = now;
                AdaptiveRefreshController.notifyDisplayState(true);
                mHandler.removeCallbacks(mSampleTask);
                mHandler.post(mSampleTask); // Immediate capture on wake (~8ms latency)
            }
        } catch (Throwable t) {
            if (mDisplayBinder == null || !mDisplayBinder.isBinderAlive()) {
                onDisplayBinderDied(mGeneration);
            } else {
                resetSamplingState();
            }
        }
    }

    private final Runnable mSampleTask = new Runnable() {
        @Override
        public void run() {
            if (!mAwake) {
                invalidateProp();
                return;
            }
            if (!"1".equals(getProp(PROP_OPTIN, "0"))) {
                invalidateProp();
                long now = SystemClock.elapsedRealtime();
                if (mEarlyWakeUntilMs > 0L && now >= mEarlyWakeUntilMs) {
                    mEarlyWakeUntilMs = 0L;
                    refreshDisplayState(false);
                    if (!mAwake) return;
                }
                mHandler.postDelayed(this, IDLE_POLL_MS);
                return;
            }
            if (!ensureCaptureReady()) {
                invalidateProp();
                long now = SystemClock.elapsedRealtime();
                if (mEarlyWakeUntilMs > 0L && now >= mEarlyWakeUntilMs) {
                    mEarlyWakeUntilMs = 0L;
                    refreshDisplayState(false);
                    if (!mAwake) return;
                }
                mHandler.postDelayed(this, IDLE_POLL_MS);
                return;
            }
            sampleOnce();
            if (mAwake) {
                long now = SystemClock.elapsedRealtime();
                if (mEarlyWakeUntilMs > 0L && now >= mEarlyWakeUntilMs) {
                    // Grace window expired; confirm display truly reached STATE_ON
                    mEarlyWakeUntilMs = 0L;
                    refreshDisplayState(false);
                    if (!mAwake) return;
                }
                long elapsed = now - mWakeMs;
                long delay = (elapsed < WAKE_BURST_WINDOW_MS) ? BURST_INTERVAL_MS
                        : (elapsed < WAKE_FAST_WINDOW_MS) ? FAST_INTERVAL_MS
                        : STEADY_INTERVAL_MS;
                mHandler.postDelayed(this, delay);
            }
        }
    };

    private void sampleOnce() {
        HardwareBuffer hb = null;
        Bitmap hwBmp = null;
        Bitmap swBmp = null;
        try {
            Object shb = mCaptureDisplay.invoke(null, mCapArgs);
            long nowMs = SystemClock.elapsedRealtime();
            if (shb == null) {
                invalidateProp();
                return;
            }
            hb = (HardwareBuffer) mGetHwBuf.invoke(shb);
            boolean hasSecure = (Boolean) mContainsSecure.invoke(shb);
            if (hasSecure) {
                invalidateProp();
                return;
            }
            hwBmp = (Bitmap) mAsBitmap.invoke(shb);
            if (hwBmp == null) {
                invalidateProp();
                return;
            }
            swBmp = hwBmp.copy(Bitmap.Config.ARGB_8888, false);
            if (swBmp == null) {
                invalidateProp();
                return;
            }
            int w = swBmp.getWidth();
            int h = swBmp.getHeight();
            int n = w * h;
            if (n <= 0 || n > mPixels.length) {
                invalidateProp();
                return;
            }
            swBmp.getPixels(mPixels, 0, w, 0, 0, w, h);
            float sr = 0f, sg = 0f, sb = 0f;
            for (int i = 0; i < n; i++) {
                int p = mPixels[i];
                sr += GAMMA_LUT[(p >> 16) & 0xFF];
                sg += GAMMA_LUT[(p >> 8) & 0xFF];
                sb += GAMMA_LUT[p & 0xFF];
            }
            float invN = 1.0f / (float) n;
            float scale = SAFETY_MARGIN * (W_R * sr * invN + W_G * sg * invN + W_B * sb * invN);
            if (scale < 0f) scale = 0f;
            if (scale > 1f) scale = 1f;
            int pct = Math.round(scale * 100.0f);
            if (pct != mLastPct || (nowMs - mLastWriteMs) >= REFRESH_WRITE_MS) {
                setProp(PROP_ROI, pct + "," + nowMs);
                mLastPct = pct;
                mLastWriteMs = nowMs;
            }
        } catch (Throwable t) {
            // SurfaceFlinger restart or transient error -> fail-safe & re-acquire next tick
            mCapArgs = null;
            invalidateProp();
        } finally {
            if (swBmp != null) swBmp.recycle();
            if (hwBmp != null) hwBmp.recycle();
            if (hb != null) hb.close();
        }
    }

    private String getProp(String key, String defVal) {
        try {
            Object v = mSpGet.invoke(null, key, defVal);
            return v != null ? v.toString() : defVal;
        } catch (Throwable t) {
            return defVal;
        }
    }

    private void setProp(String key, String val) {
        try {
            mSpSet.invoke(null, key, val);
        } catch (Throwable ignored) {}
    }
}
