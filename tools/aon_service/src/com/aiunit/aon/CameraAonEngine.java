package com.aiunit.aon;

import android.content.Context;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.Collections;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Lightweight front-camera Air Gesture detector for S21+ (t2s).
 * Processes low-res Y-plane frames into coarse 24x32 portrait upright grid,
 * tracking center motion energy + vertical/horizontal optical centroid shifts
 * to emit Oppo/ColorOS AON gesture and answer-phone events.
 */
public final class CameraAonEngine {
    private static final String TAG = "T2sAonEngine";

    // Engine IDs from com.aiunit.aon.AON.constants.AONEventType
    public static final int ENGINE_PHONE_GESTURE = 393220;
    public static final int ENGINE_GESTURE = 393221;
    public static final int ENGINE_GESTURE_COURSE = 393222;
    public static final int ENGINE_GESTURE_PRESS = 393224;

    // Phone call events (393220)
    public static final int PHONE_NO_HAND = 262145;
    public static final int PHONE_HAND_FRONT = 262147;
    public static final int PHONE_HAND_BACK = 262148;
    public static final int PHONE_TURNUP = 262149;
    public static final int PHONE_TURNDOWN = 262150;
    public static final int PHONE_MUTE = 262151;
    public static final int PHONE_MUTE_READY = 262152;

    // Scroll / course / press events (393221 / 393222 / 393224)
    public static final int GESTURE_NO_HAND = 327681;
    public static final int GESTURE_HAND_FRONT = 327683;
    public static final int GESTURE_HAND_BACK = 327684;
    public static final int GESTURE_TURNUP = 327685;
    public static final int GESTURE_TURNDOWN = 327686;
    public static final int GESTURE_FALSE_PREPARE = 327687;
    public static final int GESTURE_PRESS_READY = 327689;
    public static final int GESTURE_PRESS = 327690;

    // Portrait upright analysis dimensions
    private static final int PW = 24;
    private static final int PH = 32;

    public interface EventSink {
        void onEngineEvent(int engineType, int eventId);
    }

    private final Context mContext;
    private final EventSink mSink;
    private final Object mLock = new Object();

    private HandlerThread mThread;
    private Handler mHandler;
    private CameraDevice mCamera;
    private CameraCaptureSession mSession;
    private ImageReader mReader;
    private final AtomicBoolean mRunning = new AtomicBoolean(false);

    private int mSensorOrientation = 270;
    private volatile int mCourseState = 0;

    // Motion & gesture state
    private float[] mPrevGrid;
    private float[] mBgGrid;
    private int mState = STATE_IDLE;
    private long mStateStartMs = 0L;
    private long mCooldownUntilMs = 0L;
    private float mStartCy = 0.5f;
    private float mPeakUpShift = 0f;
    private float mPeakDownShift = 0f;
    private int mReadyHoldFrames = 0;

    private static final int STATE_IDLE = 0;
    private static final int STATE_READY = 1;

    public CameraAonEngine(Context context, EventSink sink) {
        mContext = context.getApplicationContext();
        mSink = sink;
    }

    public void setCourseState(int state) {
        mCourseState = state;
        Log.d(TAG, "setCourseState=" + state);
    }

    public void startCamera() {
        synchronized (mLock) {
            if (mRunning.getAndSet(true)) {
                return;
            }
            mThread = new HandlerThread("T2sAonCam");
            mThread.start();
            mHandler = new Handler(mThread.getLooper());
            resetState();
            mHandler.post(this::openFrontCamera);
        }
    }

    public void stopCamera() {
        synchronized (mLock) {
            if (!mRunning.getAndSet(false)) {
                return;
            }
            closeCameraLocked();
            if (mThread != null) {
                mThread.quitSafely();
                mThread = null;
                mHandler = null;
            }
            resetState();
        }
    }

    private void resetState() {
        mPrevGrid = null;
        mBgGrid = null;
        mState = STATE_IDLE;
        mStateStartMs = 0L;
        mCooldownUntilMs = 0L;
        mReadyHoldFrames = 0;
        mPeakUpShift = 0f;
        mPeakDownShift = 0f;
    }

    private void openFrontCamera() {
        if (!mRunning.get()) return;
        try {
            CameraManager cm = (CameraManager) mContext.getSystemService(Context.CAMERA_SERVICE);
            if (cm == null) {
                Log.w(TAG, "CameraManager null");
                return;
            }
            String frontId = findFrontCameraId(cm);
            CameraCharacteristics cc = cm.getCameraCharacteristics(frontId);
            Integer ori = cc.get(CameraCharacteristics.SENSOR_ORIENTATION);
            if (ori != null) {
                mSensorOrientation = ori;
            }
            Size best = pickPreviewSize(cc);
            Log.i(TAG, "Opening front camera=" + frontId + " size=" + best + " sensorOri=" + mSensorOrientation);

            mReader = ImageReader.newInstance(best.getWidth(), best.getHeight(), ImageFormat.YUV_420_888, 2);
            mReader.setOnImageAvailableListener(this::onImageAvailable, mHandler);

            cm.openCamera(frontId, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice camera) {
                    synchronized (mLock) {
                        if (!mRunning.get()) {
                            camera.close();
                            return;
                        }
                        mCamera = camera;
                        startPreviewSession();
                    }
                }

                @Override
                public void onDisconnected(CameraDevice camera) {
                    Log.w(TAG, "Camera disconnected");
                    synchronized (mLock) {
                        closeCameraLocked();
                    }
                }

                @Override
                public void onError(CameraDevice camera, int error) {
                    Log.w(TAG, "Camera error=" + error);
                    synchronized (mLock) {
                        closeCameraLocked();
                    }
                }
            }, mHandler);
        } catch (SecurityException | CameraAccessException e) {
            Log.e(TAG, "openFrontCamera failed", e);
        }
    }

    private String findFrontCameraId(CameraManager cm) throws CameraAccessException {
        for (String id : cm.getCameraIdList()) {
            CameraCharacteristics cc = cm.getCameraCharacteristics(id);
            Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
            if (facing != null && facing == CameraCharacteristics.LENS_FACING_FRONT) {
                return id;
            }
        }
        return "1";
    }

    private Size pickPreviewSize(CameraCharacteristics cc) {
        StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        if (map == null) return new Size(640, 480);
        Size[] sizes = map.getOutputSizes(ImageFormat.YUV_420_888);
        Size best = new Size(640, 480);
        int bestArea = Integer.MAX_VALUE;
        for (Size s : sizes) {
            int area = s.getWidth() * s.getHeight();
            if (s.getWidth() >= 320 && s.getHeight() >= 240 && area < bestArea) {
                best = s;
                bestArea = area;
            }
        }
        return best;
    }

    private void startPreviewSession() {
        try {
            if (mCamera == null || mReader == null) return;
            Surface surface = mReader.getSurface();
            final CaptureRequest.Builder req = mCamera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            req.addTarget(surface);
            req.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO);
            req.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, new Range<>(15, 15));

            mCamera.createCaptureSession(Collections.singletonList(surface), new CameraCaptureSession.StateCallback() {
                @Override
                public void onConfigured(CameraCaptureSession session) {
                    synchronized (mLock) {
                        if (!mRunning.get() || mCamera == null) return;
                        mSession = session;
                        try {
                            session.setRepeatingRequest(req.build(), null, mHandler);
                            Log.i(TAG, "AON camera streaming started");
                        } catch (CameraAccessException e) {
                            Log.e(TAG, "setRepeatingRequest failed", e);
                        }
                    }
                }

                @Override
                public void onConfigureFailed(CameraCaptureSession session) {
                    Log.e(TAG, "createCaptureSession failed");
                }
            }, mHandler);
        } catch (CameraAccessException e) {
            Log.e(TAG, "startPreviewSession failed", e);
        }
    }

    private void closeCameraLocked() {
        if (mSession != null) {
            try { mSession.close(); } catch (Throwable ignored) {}
            mSession = null;
        }
        if (mCamera != null) {
            try { mCamera.close(); } catch (Throwable ignored) {}
            mCamera = null;
        }
        if (mReader != null) {
            try { mReader.close(); } catch (Throwable ignored) {}
            mReader = null;
        }
    }

    private void onImageAvailable(ImageReader reader) {
        Image image = null;
        try {
            image = reader.acquireLatestImage();
            if (image == null || !mRunning.get()) return;
            analyzeFrame(image);
        } catch (Throwable t) {
            Log.w(TAG, "analyze error", t);
        } finally {
            if (image != null) image.close();
        }
    }

    private void analyzeFrame(Image image) {
        int w = image.getWidth();
        int h = image.getHeight();
        Image.Plane yPlane = image.getPlanes()[0];
        ByteBuffer buf = yPlane.getBuffer();
        int rowStride = yPlane.getRowStride();
        int pixStride = yPlane.getPixelStride();

        float[] grid = new float[PW * PH];
        for (int py = 0; py < PH; py++) {
            for (int px = 0; px < PW; px++) {
                // Map upright normalized (u, v) to sensor pixel according to front sensor orientation.
                float u = (px + 0.5f) / PW;
                float v = (py + 0.5f) / PH;
                int sx, sy;
                if (mSensorOrientation == 270) {
                    sx = Math.min(w - 1, Math.max(0, (int) ((1.0f - v) * w)));
                    sy = Math.min(h - 1, Math.max(0, (int) ((1.0f - u) * h)));
                } else if (mSensorOrientation == 90) {
                    sx = Math.min(w - 1, Math.max(0, (int) (v * w)));
                    sy = Math.min(h - 1, Math.max(0, (int) (u * h)));
                } else {
                    sx = Math.min(w - 1, Math.max(0, (int) (u * w)));
                    sy = Math.min(h - 1, Math.max(0, (int) (v * h)));
                }
                int idx = sy * rowStride + sx * pixStride;
                grid[py * PW + px] = (buf.get(idx) & 0xFF);
            }
        }

        if (mPrevGrid == null || mBgGrid == null) {
            mPrevGrid = grid;
            mBgGrid = grid.clone();
            return;
        }

        long now = android.os.SystemClock.uptimeMillis();
        float bgDiffSum = 0f;
        float bgWeightedY = 0f;
        float frameDiffSum = 0f;
        float frameWeightedY = 0f;
        int fgCount = 0;

        for (int py = 3; py < PH - 3; py++) {
            for (int px = 3; px < PW - 3; px++) {
                int i = py * PW + px;
                float bgd = Math.abs(grid[i] - mBgGrid[i]);
                float fd = Math.abs(grid[i] - mPrevGrid[i]);

                if (bgd > 18f) {
                    bgDiffSum += bgd;
                    bgWeightedY += bgd * ((float) py / PH);
                    fgCount++;
                }
                if (fd > 10f) {
                    frameDiffSum += fd;
                    frameWeightedY += fd * ((float) py / PH);
                }

                // Slow adaptive background model
                mBgGrid[i] = mBgGrid[i] * 0.96f + grid[i] * 0.04f;
            }
        }

        mPrevGrid = grid;

        if (now < mCooldownUntilMs) {
            return;
        }

        float fgRatio = (float) fgCount / ((PW - 6) * (PH - 6));
        float curCy = bgDiffSum > 1f ? (bgWeightedY / bgDiffSum) : 0.5f;
        float motionCy = frameDiffSum > 1f ? (frameWeightedY / frameDiffSum) : curCy;

        if (mState == STATE_IDLE) {
            // Detect hand/palm brought in front of front sensor
            if (fgRatio > 0.18f && fgRatio < 0.85f && frameDiffSum > 220f) {
                mReadyHoldFrames++;
                if (mReadyHoldFrames >= 3) {
                    mState = STATE_READY;
                    mStateStartMs = now;
                    mStartCy = curCy;
                    mPeakUpShift = 0f;
                    mPeakDownShift = 0f;
                    mReadyHoldFrames = 0;
                    Log.d(TAG, "Gesture READY fg=" + fgRatio + " cy=" + curCy);
                    emitReady();
                }
            } else {
                mReadyHoldFrames = 0;
            }
            return;
        }

        // STATE_READY
        if (now - mStateStartMs > 2800L) {
            mState = STATE_IDLE;
            emitNoHand();
            return;
        }

        // Hold steady over camera triggers press / mute if requested by active press/phone engines
        long heldMs = now - mStateStartMs;
        if (heldMs > 650L && fgRatio > 0.25f && frameDiffSum < 450f) {
            if (triggerPressOrMute()) {
                mState = STATE_IDLE;
                mCooldownUntilMs = now + 900L;
                return;
            }
        }

        float dy = curCy - mStartCy;
        float mdy = motionCy - mStartCy;
        float combined = (dy + mdy) * 0.5f;
        if (combined < mPeakUpShift) mPeakUpShift = combined;
        if (combined > mPeakDownShift) mPeakDownShift = combined;

        // Vertical swipe threshold
        if (mPeakUpShift < -0.10f) {
            Log.i(TAG, "Detected TURNUP shift=" + mPeakUpShift + " courseState=" + mCourseState);
            emitTurnUp();
            mState = STATE_IDLE;
            mCooldownUntilMs = now + 900L;
        } else if (mPeakDownShift > 0.10f) {
            Log.i(TAG, "Detected TURNDOWN shift=" + mPeakDownShift + " courseState=" + mCourseState);
            emitTurnDown();
            mState = STATE_IDLE;
            mCooldownUntilMs = now + 900L;
        } else if (fgRatio < 0.06f && heldMs > 400L) {
            mState = STATE_IDLE;
            emitNoHand();
        }
    }

    private void emitReady() {
        mSink.onEngineEvent(ENGINE_GESTURE, GESTURE_HAND_FRONT);
        mSink.onEngineEvent(ENGINE_GESTURE_COURSE, GESTURE_HAND_FRONT);
        mSink.onEngineEvent(ENGINE_GESTURE_PRESS, GESTURE_PRESS_READY);
        mSink.onEngineEvent(ENGINE_PHONE_GESTURE, PHONE_HAND_FRONT);
    }

    private void emitNoHand() {
        mSink.onEngineEvent(ENGINE_GESTURE, GESTURE_NO_HAND);
        mSink.onEngineEvent(ENGINE_GESTURE_COURSE, GESTURE_NO_HAND);
        mSink.onEngineEvent(ENGINE_GESTURE_PRESS, GESTURE_NO_HAND);
        mSink.onEngineEvent(ENGINE_PHONE_GESTURE, PHONE_NO_HAND);
    }

    private void emitTurnUp() {
        mSink.onEngineEvent(ENGINE_GESTURE, GESTURE_TURNUP);
        mSink.onEngineEvent(ENGINE_GESTURE_COURSE, GESTURE_TURNUP);
        mSink.onEngineEvent(ENGINE_PHONE_GESTURE, PHONE_TURNUP);
    }

    private void emitTurnDown() {
        mSink.onEngineEvent(ENGINE_GESTURE, GESTURE_TURNDOWN);
        mSink.onEngineEvent(ENGINE_GESTURE_COURSE, GESTURE_TURNDOWN);
        mSink.onEngineEvent(ENGINE_PHONE_GESTURE, PHONE_TURNDOWN);
    }

    private boolean triggerPressOrMute() {
        mSink.onEngineEvent(ENGINE_GESTURE_PRESS, GESTURE_PRESS);
        mSink.onEngineEvent(ENGINE_PHONE_GESTURE, PHONE_MUTE);
        return true;
    }
}
