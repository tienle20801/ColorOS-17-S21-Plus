package com.t2s.facehal;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.ImageFormat;
import android.graphics.PointF;
import android.graphics.Rect;
import android.hardware.biometrics.face.AcquiredInfo;
import android.hardware.biometrics.face.Error;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.Face;
import android.media.FaceDetector;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;
import android.util.Range;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Camera2 Front Camera ("1") face recognition engine for S21+ (t2s):
 *  - Decoupled Camera2 thread (mCamHandler) & conflating CV worker thread (mWorkerHandler)
 *    with strict StateCallback.onClosed() serialization to prevent Exynos HAL hangs/deadlocks.
 *  - Contrast-enhanced + multi-angle FaceDetector with Camera2 HW STATISTICS_FACES fallback.
 *  - Integral-image O(1) Tan-Triggs 24x24 + 5x5x8 Root-HOG + 4x4x16 Root-CS-LBP descriptor
 *    and coarse-to-fine (scale, dx, dy, roll) alignment sweep + sliding-window decision.
 */
public final class CameraFaceEngine {
    private static final String TAG = "T2sFaceHal";
    private static final String FRONT_CAM_ID = "1";

    private static final int ENROLL_CAP_W = 1088;
    private static final int ENROLL_CAP_H = 1088;
    private static final int AUTH_CAP_W = 640;
    private static final int AUTH_CAP_H = 480;

    // Canonical 40x40 inner-face grid with 1px border (42x42) for clean Sobel & CS-LBP
    private static final int FACE_GRID = 40;
    private static final int PAD_GRID = FACE_GRID + 2;
    private static final int INT_DIM = FaceGalleryStore.INT_DIM;
    private static final int HOG_CELLS = FaceGalleryStore.HOG_CELLS;
    private static final int HOG_BINS = FaceGalleryStore.HOG_BINS;
    private static final int LBP_CELLS = FaceGalleryStore.LBP_CELLS;
    private static final int LBP_BINS = FaceGalleryStore.LBP_BINS;
    private static final int INT_LEN = FaceGalleryStore.INT_LEN;
    private static final int HOG_LEN = FaceGalleryStore.HOG_LEN;
    private static final int LBP_LEN = FaceGalleryStore.LBP_LEN;
    public static final int VECTOR_LEN = FaceGalleryStore.VECTOR_LEN;

    private static final int ENROLL_STAGES = 5;
    private static final int ENROLL_SAMPLES_PER_STAGE = 3; // 15 templates total (<=32 limit)
    private static final long ENROLL_WARMUP_MS = 450L;
    private static final long ENROLL_STAGE_MIN_MS = 800L;
    private static final long ENROLL_SAMPLE_GAP_MS = 180L;
    private static final long ENROLL_HINT_DELAY_MS = 2200L;
    private static final long ENROLL_STAGE_FALLBACK_MS = 3800L;
    private static final long ENROLL_TIMEOUT_MS = 28000L;
    private static final float ENROLL_MIN_NOVELTY = 0.045f;
    private static final float ENROLL_MIN_POSE_SHIFT = 0.055f;
    private static final float ENROLL_MIN_SCALE_DELTA = 0.08f;

    private static final long AUTH_TIMEOUT_MS = 5200L;
    private static final long CAMERA_OPEN_WATCHDOG_MS = 2400L;
    private static final long CAMERA_CLOSE_TIMEOUT_MS = 900L;

    private static final float MATCH_STRONG = 0.70f;
    private static final float MATCH_WINDOW_HIGH = 0.62f;
    private static final float MATCH_WINDOW_MED = 0.58f;
    private static final int SCORE_WINDOW_SIZE = 6;
    private static final long SCORE_WINDOW_AGE_MS = 1400L;

    private static final int CAM_IDLE = 0;
    private static final int CAM_OPENING = 1;
    private static final int CAM_ACTIVE = 2;
    private static final int CAM_CLOSING = 3;

    private static final float[] ELLIPSE_MASK = buildEllipseMask();

    public interface EnrollListener {
        void onAcquire(byte acquiredInfo);
        void onProgress(int remaining);
        void onComplete(List<FaceGalleryStore.Entry> coreEntries);
        void onError(byte error);
    }

    public interface AuthListener {
        void onAcquire(byte acquiredInfo);
        void onSuccess(float score);
        void onFailed();
        void onError(byte error);
    }

    public static final class TaskHandle {
        final long seq;
        volatile boolean canceled = false;
        final AtomicBoolean terminal = new AtomicBoolean(false);

        TaskHandle() {
            this.seq = 0L;
        }

        TaskHandle(long seq) {
            this.seq = seq;
        }

        public boolean isFinished() {
            return terminal.get();
        }

        public boolean tryFinish() {
            return terminal.compareAndSet(false, true);
        }
    }

    private interface FrameConsumer { void accept(UprightFrame uf, TaskHandle task); }
    private interface ErrorConsumer { void onErr(int code); }

    private final Context mContext;
    private final HandlerThread mCamThread;
    private final Handler mCamHandler;
    private final HandlerThread mWorkerThread;
    private final Handler mWorkerHandler;
    private final Object mStateLock = new Object();
    private final AtomicBoolean mWorkerBusy = new AtomicBoolean(false);

    private CameraManager mCamMgr;
    private int mCamState = CAM_IDLE;
    private long mSessionSeq = 0L;
    private CameraDevice mCameraDevice;
    private CameraCaptureSession mSession;
    private ImageReader mImageReader;
    private Surface mActivePreviewSurface;
    private TaskHandle mActiveTask;
    private Runnable mPendingStart;
    private Runnable mCloseTimeoutRunnable;
    private byte[] mYCopyBuf = null;

    private volatile int mSensorOrientation = 270;
    private volatile Rect mActiveArraySize = new Rect(0, 0, 3648, 2736);
    private volatile boolean mHwFaceDetectSupported = false;
    private volatile Range<Integer> mPreferredFpsRange = null;
    private volatile boolean mCharsLoaded = false;

    private volatile Face[] mLatestHwFaces = null;
    private volatile Rect mLatestCropRegion = null;
    private volatile long mLatestHwFaceTimeMs = 0L;

    public CameraFaceEngine(Context context) {
        mContext = context;
        mCamThread = new HandlerThread("T2sFaceCam", Process.THREAD_PRIORITY_DISPLAY);
        mCamThread.start();
        mCamHandler = new Handler(mCamThread.getLooper());

        mWorkerThread = new HandlerThread("T2sFaceWorker", Process.THREAD_PRIORITY_FOREGROUND);
        mWorkerThread.start();
        mWorkerHandler = new Handler(mWorkerThread.getLooper());
    }

    private static float[] buildEllipseMask() {
        float[] mask = new float[FACE_GRID * FACE_GRID];
        float cx = (FACE_GRID - 1) * 0.5f;
        float cy = (FACE_GRID - 1) * 0.51f;
        float rx = FACE_GRID * 0.46f;
        float ry = FACE_GRID * 0.49f;
        for (int y = 0; y < FACE_GRID; y++) {
            for (int x = 0; x < FACE_GRID; x++) {
                float dx = (x - cx) / rx;
                float dy = (y - cy) / ry;
                float d2 = dx * dx + dy * dy;
                float w;
                if (d2 <= 0.78f) w = 1.0f;
                else if (d2 >= 1.0f) w = 0.0f;
                else w = 1.0f - (d2 - 0.78f) / 0.22f;
                mask[y * FACE_GRID + x] = w;
            }
        }
        return mask;
    }

    private CameraManager ensureCameraManager() {
        if (mCamMgr == null) {
            mCamMgr = (CameraManager) mContext.getSystemService(Context.CAMERA_SERVICE);
        }
        if (mCamMgr != null && !mCharsLoaded) {
            try {
                CameraCharacteristics cc = mCamMgr.getCameraCharacteristics(FRONT_CAM_ID);
                Integer ori = cc.get(CameraCharacteristics.SENSOR_ORIENTATION);
                if (ori != null) mSensorOrientation = ori;

                Rect active = cc.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
                if (active != null && active.width() > 0 && active.height() > 0) {
                    mActiveArraySize = active;
                }

                int[] fdModes = cc.get(CameraCharacteristics.STATISTICS_INFO_AVAILABLE_FACE_DETECT_MODES);
                if (fdModes != null) {
                    for (int m : fdModes) {
                        if (m == CameraCharacteristics.STATISTICS_FACE_DETECT_MODE_SIMPLE) {
                            mHwFaceDetectSupported = true;
                            break;
                        }
                    }
                }

                @SuppressWarnings("unchecked")
                Range<Integer>[] ranges = cc.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
                if (ranges != null) {
                    Range<Integer> best = null;
                    for (Range<Integer> r : ranges) {
                        if (r.getUpper() == 30) {
                            if (best == null || r.getLower() > best.getLower()) {
                                best = r;
                            }
                        }
                    }
                    mPreferredFpsRange = best;
                }
                mCharsLoaded = true;
                Log.i(TAG, "Front cam chars: ori=" + mSensorOrientation + " active=" + mActiveArraySize
                        + " hwFaceDetect=" + mHwFaceDetectSupported + " fps=" + mPreferredFpsRange);
            } catch (Throwable t) {
                Log.w(TAG, "Unable to read camera characteristics for id=" + FRONT_CAM_ID, t);
            }
        }
        return mCamMgr;
    }

    public TaskHandle startEnroll(final Surface previewSurface, final EnrollListener listener) {
        final TaskHandle task;
        synchronized (mStateLock) {
            if (mActiveTask != null) {
                mActiveTask.canceled = true;
                mActiveTask.tryFinish();
            }
            task = new TaskHandle(++mSessionSeq);
            mActiveTask = task;
            mPendingStart = () -> runEnrollSession(task, previewSurface, listener);
        }
        mCamHandler.post(() -> pumpPendingStart(task.seq));
        return task;
    }

    public TaskHandle startAuth(final FaceGalleryStore store, final AuthListener listener) {
        final FaceGalleryStore.Profile profile = (store != null) ? store.snapshot() : null;
        final TaskHandle task;
        synchronized (mStateLock) {
            if (mActiveTask != null) {
                mActiveTask.canceled = true;
                mActiveTask.tryFinish();
            }
            task = new TaskHandle(++mSessionSeq);
            mActiveTask = task;
            mPendingStart = () -> runAuthSession(task, store, profile, listener);
        }
        mCamHandler.post(() -> pumpPendingStart(task.seq));
        return task;
    }

    public boolean cancel(final TaskHandle task) {
        if (task == null) return false;
        task.canceled = true;
        boolean wonTerminal = task.tryFinish();
        synchronized (mStateLock) {
            if (mActiveTask == task) {
                mPendingStart = null;
                mActiveTask = null;
            }
        }
        mCamHandler.post(() -> {
            synchronized (mStateLock) {
                if (mCamState == CAM_OPENING || mCamState == CAM_ACTIVE) {
                    beginCloseCameraLocked();
                }
            }
        });
        return wonTerminal;
    }

    public TaskHandle cancelAll() {
        final TaskHandle prev;
        synchronized (mStateLock) {
            prev = mActiveTask;
            if (prev != null) {
                prev.canceled = true;
            }
            mActiveTask = null;
            mPendingStart = null;
        }
        mCamHandler.post(() -> {
            synchronized (mStateLock) {
                if (mCamState == CAM_OPENING || mCamState == CAM_ACTIVE) {
                    beginCloseCameraLocked();
                }
            }
        });
        return prev;
    }

    private void pumpPendingStart(long seq) {
        Runnable toRun = null;
        synchronized (mStateLock) {
            if (mPendingStart == null || mActiveTask == null || mActiveTask.seq != seq) {
                return;
            }
            if (mCamState == CAM_IDLE) {
                toRun = mPendingStart;
                mPendingStart = null;
            } else if (mCamState == CAM_OPENING || mCamState == CAM_ACTIVE) {
                beginCloseCameraLocked();
                // mPendingStart will run as soon as onClosed() transitions CAM_CLOSING -> CAM_IDLE
            }
            // If CAM_CLOSING, keep mPendingStart queued until onClosed() fires
        }
        if (toRun != null) {
            toRun.run();
        }
    }

    private void releaseTaskCamera(long seq) {
        mCamHandler.post(() -> {
            synchronized (mStateLock) {
                if (mActiveTask != null && mActiveTask.seq == seq) {
                    mActiveTask = null;
                }
                if (mCamState == CAM_OPENING || mCamState == CAM_ACTIVE) {
                    beginCloseCameraLocked();
                }
            }
        });
    }

    private void beginCloseCameraLocked() {
        mLatestHwFaces = null;
        mLatestCropRegion = null;
        mLatestHwFaceTimeMs = 0L;

        CameraCaptureSession sess = mSession;
        mSession = null;
        if (sess != null) {
            try { sess.stopRepeating(); } catch (Throwable ignored) {}
            try { sess.abortCaptures(); } catch (Throwable ignored) {}
        }

        CameraDevice dev = mCameraDevice;
        mCameraDevice = null;

        if (dev != null) {
            mCamState = CAM_CLOSING;
            try {
                dev.close();
            } catch (Throwable t) {
                Log.w(TAG, "CameraDevice.close exception", t);
                onCameraFullyClosedLocked();
                return;
            }
            if (mCloseTimeoutRunnable != null) {
                mCamHandler.removeCallbacks(mCloseTimeoutRunnable);
            }
            final Runnable timeoutCb = () -> {
                Runnable next = null;
                synchronized (mStateLock) {
                    if (mCamState == CAM_CLOSING) {
                        Log.w(TAG, "Camera onClosed() timeout -> resetting to CAM_IDLE");
                        next = onCameraFullyClosedLocked();
                    }
                }
                if (next != null) next.run();
            };
            mCloseTimeoutRunnable = timeoutCb;
            mCamHandler.postDelayed(timeoutCb, CAMERA_CLOSE_TIMEOUT_MS);
        } else {
            ImageReader reader = mImageReader;
            mImageReader = null;
            if (reader != null) {
                try { reader.close(); } catch (Throwable ignored) {}
            }
            mCamState = CAM_IDLE;
        }
    }

    private Runnable onCameraFullyClosedLocked() {
        if (mCloseTimeoutRunnable != null) {
            mCamHandler.removeCallbacks(mCloseTimeoutRunnable);
            mCloseTimeoutRunnable = null;
        }
        mCamState = CAM_IDLE;
        mCameraDevice = null;
        mSession = null;
        if (mImageReader != null) {
            try { mImageReader.close(); } catch (Throwable ignored) {}
            mImageReader = null;
        }
        if (mPendingStart == null && mActivePreviewSurface != null) {
            try { mActivePreviewSurface.release(); } catch (Throwable ignored) {}
            mActivePreviewSurface = null;
        }
        Runnable next = mPendingStart;
        mPendingStart = null;
        return next;
    }

    private static final class EnrollSample {
        final float[] vec;
        final float cx, cy, eyeDist, sharpness, meanLuma, detConf;
        EnrollSample(float[] v, float cx, float cy, float eyeDist, float sharp, float luma, float conf) {
            this.vec = v;
            this.cx = cx;
            this.cy = cy;
            this.eyeDist = eyeDist;
            this.sharpness = sharp;
            this.meanLuma = luma;
            this.detConf = conf;
        }

        FaceGalleryStore.Entry toCoreEntry(long nowMs) {
            float sNorm = Math.min(1.0f, Math.max(0.0f, (sharpness - 4.0f) / 14.0f));
            float q = 0.50f * sNorm + 0.50f * Math.min(1.0f, Math.max(0.0f, detConf));
            return new FaceGalleryStore.Entry(vec, FaceGalleryStore.FLAG_CORE, q, meanLuma, 1, nowMs);
        }
    }

    private void runEnrollSession(final TaskHandle task, final Surface previewSurface, final EnrollListener listener) {
        final List<FaceGalleryStore.Entry> collected = new ArrayList<>(ENROLL_STAGES * ENROLL_SAMPLES_PER_STAGE);
        final long startMs = SystemClock.uptimeMillis();
        final long[] firstFrameMs = { 0L };
        final long[] stageStartMs = { 0L };
        final long[] lastSampleMs = { 0L };
        final long[] lastHintMs = { 0L };
        final int[] stageIndex = { 0 };
        final int[] capturedInStage = { 0 };
        final boolean[] hintSentThisStage = { false };
        final float[] anchorPose = { 0.5f, 0.5f, 0.25f };
        final EnrollSample[] bestFallbackInStage = { null };

        mCamHandler.postDelayed(() -> {
            if (!task.canceled && task.tryFinish()) {
                releaseTaskCamera(task.seq);
                listener.onError(Error.TIMEOUT);
            }
        }, ENROLL_TIMEOUT_MS);

        Surface validPreview = (previewSurface != null && previewSurface.isValid()) ? previewSurface : null;
        synchronized (mStateLock) {
            if (mActivePreviewSurface != null && mActivePreviewSurface != previewSurface) {
                try { mActivePreviewSurface.release(); } catch (Throwable ignored) {}
            }
            mActivePreviewSurface = validPreview;
        }
        openCameraWithReader(task, ENROLL_CAP_W, ENROLL_CAP_H, validPreview, (uf, t) -> {
            if (t.canceled || t.isFinished()) return;
            long now = SystemClock.uptimeMillis();
            if (now - startMs > ENROLL_TIMEOUT_MS) return;

            if (firstFrameMs[0] == 0L) {
                firstFrameMs[0] = now;
                stageStartMs[0] = now;
                Log.i(TAG, "First enroll frame " + uf.width + "x" + uf.height
                        + " meanLuma=" + uf.meanLuma + " hwFaces=" + (mLatestHwFaces != null ? mLatestHwFaces.length : -1));
                listener.onAcquire(AcquiredInfo.GOOD);
            }

            if (now - firstFrameMs[0] < ENROLL_WARMUP_MS) {
                return;
            }

            if (uf.meanLuma < 14f) {
                if (now - lastHintMs[0] > 2800L && !hintSentThisStage[0]) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(AcquiredInfo.TOO_DARK);
                }
                return;
            }
            if (uf.meanLuma > 245f) {
                if (now - lastHintMs[0] > 2800L && !hintSentThisStage[0]) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(AcquiredInfo.TOO_BRIGHT);
                }
                return;
            }

            DetectedFace df = detectBestFace(uf, true, true);
            if (df == null) {
                if (now - stageStartMs[0] > ENROLL_HINT_DELAY_MS && !hintSentThisStage[0] && now - lastHintMs[0] > 2800L) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(AcquiredInfo.NOT_DETECTED);
                }
                return;
            }

            float minEyes = uf.width * 0.11f;
            if (df.eyesDist < minEyes) {
                if (now - stageStartMs[0] > ENROLL_HINT_DELAY_MS && !hintSentThisStage[0] && now - lastHintMs[0] > 2800L) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(AcquiredInfo.TOO_FAR);
                }
                return;
            }
            if (df.eyesDist > uf.width * 0.48f) {
                if (now - stageStartMs[0] > ENROLL_HINT_DELAY_MS && !hintSentThisStage[0] && now - lastHintMs[0] > 2800L) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(AcquiredInfo.TOO_CLOSE);
                }
                return;
            }

            ExtractedPatch ep = extractDescriptorWithStats(uf, df.midX, df.midY, df.eyesDist, df.rollRad);
            long stageElapsed = now - stageStartMs[0];
            float minSharp = (stageElapsed > 2500L) ? 4.2f : 5.8f;
            if (ep == null || ep.sharpness < minSharp) {
                return;
            }

            float normCx = df.midX / uf.width;
            float normCy = df.midY / uf.height;
            float normScale = df.eyesDist / uf.width;
            EnrollSample cur = new EnrollSample(ep.vec, normCx, normCy, normScale, ep.sharpness, uf.meanLuma, df.conf);

            int st = stageIndex[0];
            if (st == 0) {
                boolean centered = Math.abs(normCx - 0.5f) < 0.25f && Math.abs(normCy - 0.48f) < 0.27f;
                if (!centered && stageElapsed < 2500L) {
                    if (stageElapsed > 1800L && !hintSentThisStage[0] && now - lastHintMs[0] > 2600L) {
                        hintSentThisStage[0] = true;
                        lastHintMs[0] = now;
                        listener.onAcquire(AcquiredInfo.POOR_GAZE);
                    }
                    return;
                }
                if (now - lastSampleMs[0] < ENROLL_SAMPLE_GAP_MS) return;

                collected.add(cur.toCoreEntry(System.currentTimeMillis()));
                lastSampleMs[0] = now;
                capturedInStage[0]++;
                if (capturedInStage[0] == 1) {
                    anchorPose[0] = cur.cx;
                    anchorPose[1] = cur.cy;
                    anchorPose[2] = cur.eyeDist;
                } else {
                    anchorPose[0] = (anchorPose[0] + cur.cx) * 0.5f;
                    anchorPose[1] = (anchorPose[1] + cur.cy) * 0.5f;
                    anchorPose[2] = (anchorPose[2] + cur.eyeDist) * 0.5f;
                }
                if (capturedInStage[0] >= ENROLL_SAMPLES_PER_STAGE) {
                    advanceEnrollStage(t, st, collected, stageIndex, capturedInStage, stageStartMs,
                            bestFallbackInStage, hintSentThisStage, lastSampleMs, now, listener);
                }
                return;
            }

            // Stages 1..4: Multi-angle scan
            float maxSim = maxEntrySimilarity(cur.vec, collected);
            float novelty = 1.0f - maxSim;
            float poseShift = (float) Math.hypot(normCx - anchorPose[0], normCy - anchorPose[1]);
            float scaleDelta = Math.abs(normScale - anchorPose[2]) / Math.max(0.1f, anchorPose[2]);
            boolean diverse = (novelty >= ENROLL_MIN_NOVELTY)
                    || (poseShift >= ENROLL_MIN_POSE_SHIFT)
                    || (scaleDelta >= ENROLL_MIN_SCALE_DELTA);

            if (bestFallbackInStage[0] == null
                    || novelty > (1.0f - maxEntrySimilarity(bestFallbackInStage[0].vec, collected))) {
                bestFallbackInStage[0] = cur;
            }

            if (stageElapsed < ENROLL_STAGE_MIN_MS) {
                return;
            }

            if (!diverse && stageElapsed < ENROLL_STAGE_FALLBACK_MS && capturedInStage[0] == 0) {
                if (stageElapsed > ENROLL_HINT_DELAY_MS && !hintSentThisStage[0] && now - lastHintMs[0] > 2600L) {
                    hintSentThisStage[0] = true;
                    lastHintMs[0] = now;
                    listener.onAcquire(pickStageDirectionHint(st));
                }
                return;
            }

            if (now - lastSampleMs[0] < ENROLL_SAMPLE_GAP_MS && stageElapsed < ENROLL_STAGE_FALLBACK_MS) {
                return;
            }

            EnrollSample toAdd = (capturedInStage[0] == 0 && !diverse && bestFallbackInStage[0] != null)
                    ? bestFallbackInStage[0]
                    : cur;
            collected.add(toAdd.toCoreEntry(System.currentTimeMillis()));
            lastSampleMs[0] = now;
            capturedInStage[0]++;

            if (capturedInStage[0] >= ENROLL_SAMPLES_PER_STAGE || stageElapsed >= ENROLL_STAGE_FALLBACK_MS) {
                Log.i(TAG, String.format("Enroll stage %d/%d captured: novelty=%.3f poseShift=%.3f scaleDelta=%.3f templates=%d",
                        st + 1, ENROLL_STAGES, novelty, poseShift, scaleDelta, collected.size()));
                advanceEnrollStage(t, st, collected, stageIndex, capturedInStage, stageStartMs,
                        bestFallbackInStage, hintSentThisStage, lastSampleMs, now, listener);
            }
        }, err -> {
            if (!task.canceled && task.tryFinish()) {
                releaseTaskCamera(task.seq);
                listener.onError(Error.HW_UNAVAILABLE);
            }
        });
    }

    private void advanceEnrollStage(
            TaskHandle task,
            int completedStage,
            List<FaceGalleryStore.Entry> collected,
            int[] stageIndex,
            int[] capturedInStage,
            long[] stageStartMs,
            EnrollSample[] bestFallbackInStage,
            boolean[] hintSentThisStage,
            long[] lastSampleMs,
            long now,
            EnrollListener listener) {
        int remaining = ENROLL_STAGES - (completedStage + 1);
        capturedInStage[0] = 0;
        bestFallbackInStage[0] = null;
        hintSentThisStage[0] = false;
        stageIndex[0] = completedStage + 1;
        stageStartMs[0] = now;
        lastSampleMs[0] = now;

        if (remaining > 0) {
            listener.onAcquire(AcquiredInfo.GOOD);
            listener.onProgress(remaining);
        } else if (task.tryFinish()) {
            listener.onComplete(collected);
            // Allow ColorOS 100% ring animation to finish before releasing preview camera, guarded by seq
            mCamHandler.postDelayed(() -> releaseTaskCamera(task.seq), 320L);
        }
    }

    private static byte pickStageDirectionHint(int stage) {
        switch (stage) {
            case 1: return AcquiredInfo.FACE_TOO_RIGHT;
            case 2: return AcquiredInfo.FACE_TOO_LEFT;
            case 3: return AcquiredInfo.FACE_TOO_LOW;
            default: return AcquiredInfo.FACE_TOO_HIGH;
        }
    }

    private static final class MatchEval {
        final FaceGalleryStore.ScoreResult score;
        final float[] alignedVec;
        MatchEval(FaceGalleryStore.ScoreResult s, float[] v) {
            score = s;
            alignedVec = v;
        }
    }

    private void runAuthSession(
            final TaskHandle task,
            final FaceGalleryStore store,
            final FaceGalleryStore.Profile profile,
            final AuthListener listener) {
        if (profile == null || profile.isEmpty()) {
            if (task.tryFinish()) {
                listener.onError(Error.UNABLE_TO_PROCESS);
            }
            return;
        }
        final long startMs = SystemClock.uptimeMillis();
        final long[] lastAcquireMs = { 0L };
        final int[] frameIdx = { 0 };
        final float[] recentScores = new float[SCORE_WINDOW_SIZE];
        final long[] recentTimes = new long[SCORE_WINDOW_SIZE];
        final int[] recentPtr = { 0 };
        final FaceGalleryStore.AdaptCandidate[] bestSessionCand = { null };

        mCamHandler.postDelayed(() -> {
            if (!task.canceled && task.tryFinish()) {
                releaseTaskCamera(task.seq);
                listener.onFailed();
            }
        }, AUTH_TIMEOUT_MS);

        openCameraWithReader(task, AUTH_CAP_W, AUTH_CAP_H, null, (uf, t) -> {
            if (t.canceled || t.isFinished()) return;
            long now = SystemClock.uptimeMillis();
            if (now - startMs > AUTH_TIMEOUT_MS) return;

            int fnum = frameIdx[0]++;
            if (uf.meanLuma < 10f) {
                if (now - lastAcquireMs[0] > 700L) {
                    lastAcquireMs[0] = now;
                    listener.onAcquire(AcquiredInfo.TOO_DARK);
                }
                return;
            }

            // Probe rotated angles only if upright misses (alternating +-14 deg to stay <15ms/frame)
            boolean tryMultiAngle = (fnum % 2 == 1);
            DetectedFace df = detectBestFace(uf, true, tryMultiAngle);
            if (df == null) {
                if (now - lastAcquireMs[0] > 700L && fnum >= 3) {
                    lastAcquireMs[0] = now;
                    listener.onAcquire(AcquiredInfo.NOT_DETECTED);
                }
                return;
            }

            ExtractedPatch basePatch = extractDescriptorWithStats(uf, df.midX, df.midY, df.eyesDist, df.rollRad);
            if (basePatch == null) return;

            // Coarse-to-fine scale, shift & roll alignment sweep (O(1) integral-image Tan-Triggs makes this <4ms!)
            MatchEval eval = findBestAlignedMatch(uf, df, basePatch, profile);
            float bestScore = eval.score.combinedScore;

            if (basePatch.sharpness >= 4.2f) {
                int slot = recentPtr[0] % SCORE_WINDOW_SIZE;
                recentScores[slot] = bestScore;
                recentTimes[slot] = now;
                recentPtr[0]++;

                FaceGalleryStore.AdaptCandidate curCand = new FaceGalleryStore.AdaptCandidate(
                        eval.alignedVec, bestScore, eval.score.coreTop1, eval.score.fullTop1,
                        eval.score.bestIdx, eval.score.bestDotInt, eval.score.bestDotHog, eval.score.bestDotLbp,
                        basePatch.sharpness, uf.meanLuma, df.conf, df.fromHwOnly);
                if (isBetterAdaptCandidate(curCand, bestSessionCand[0])) {
                    bestSessionCand[0] = curCand;
                }
            }

            int highHits = 0;
            int medHits = 0;
            float medSum = 0f;
            for (int i = 0; i < SCORE_WINDOW_SIZE; i++) {
                if (recentTimes[i] > 0 && (now - recentTimes[i]) <= SCORE_WINDOW_AGE_MS) {
                    if (recentScores[i] >= MATCH_WINDOW_HIGH) highHits++;
                    if (recentScores[i] >= MATCH_WINDOW_MED) {
                        medHits++;
                        medSum += recentScores[i];
                    }
                }
            }

            Log.i(TAG, String.format("Auth f=%d hw=%b conf=%.2f eye=%.1f roll=%.0f sharp=%.1f score=%.3f core=%.3f hi=%d med=%d",
                    fnum, df.fromHwOnly, df.conf, df.eyesDist, Math.toDegrees(df.rollRad),
                    basePatch.sharpness, bestScore, eval.score.coreTop1, highHits, medHits));

            boolean strongPass = (bestScore >= MATCH_STRONG && basePatch.sharpness >= 4.8f);
            boolean windowPass = (highHits >= 2) || (medHits >= 3 && (medSum / medHits) >= 0.60f);

            if ((strongPass || windowPass) && t.tryFinish()) {
                releaseTaskCamera(t.seq);
                listener.onSuccess(bestScore);
                if (store != null && bestSessionCand[0] != null) {
                    String adaptLog = store.recordSuccessAndAdapt(
                            profile.generation, bestSessionCand[0], System.currentTimeMillis());
                    Log.i(TAG, adaptLog);
                }
            }
        }, err -> {
            if (!task.canceled && task.tryFinish()) {
                releaseTaskCamera(task.seq);
                listener.onError(Error.HW_UNAVAILABLE);
            }
        });
    }

    private static boolean isBetterAdaptCandidate(
            FaceGalleryStore.AdaptCandidate cur, FaceGalleryStore.AdaptCandidate prev) {
        if (prev == null) return true;
        boolean curTrusted = !cur.fromHwOnly
                && cur.detConf >= FaceGalleryStore.ADAPT_MIN_CONF
                && cur.sharpness >= FaceGalleryStore.ADAPT_MIN_SHARP
                && cur.coreTop1 >= FaceGalleryStore.ADAPT_CORE_MIN;
        boolean prevTrusted = !prev.fromHwOnly
                && prev.detConf >= FaceGalleryStore.ADAPT_MIN_CONF
                && prev.sharpness >= FaceGalleryStore.ADAPT_MIN_SHARP
                && prev.coreTop1 >= FaceGalleryStore.ADAPT_CORE_MIN;
        if (curTrusted != prevTrusted) return curTrusted;
        return cur.bestScore > prev.bestScore;
    }

    private MatchEval findBestAlignedMatch(
            UprightFrame uf, DetectedFace df, ExtractedPatch basePatch, FaceGalleryStore.Profile profile) {
        FaceGalleryStore.ScoreResult bestRes = FaceGalleryStore.scoreProfile(basePatch.vec, profile);
        float[] bestVec = basePatch.vec;
        if (bestRes.combinedScore >= MATCH_STRONG && basePatch.sharpness >= 5.0f) {
            return new MatchEval(bestRes, bestVec);
        }

        // Stage 1: Coarse scale & roll grid to absorb FaceDetector eyesDistance/angle jitter
        float bestScale = 1.0f;
        float bestRoll = df.rollRad;
        float[] scales = df.fromHwOnly
                ? new float[]{ 0.84f, 0.94f, 1.06f, 1.18f }
                : new float[]{ 0.88f, 0.96f, 1.05f, 1.14f };

        for (float sc : scales) {
            ExtractedPatch ep = extractDescriptorWithStats(uf, df.midX, df.midY, df.eyesDist * sc, df.rollRad);
            if (ep == null) continue;
            FaceGalleryStore.ScoreResult sr = FaceGalleryStore.scoreProfile(ep.vec, profile);
            if (sr.combinedScore > bestRes.combinedScore) {
                bestRes = sr;
                bestVec = ep.vec;
                bestScale = sc;
            }
        }
        if (bestRes.combinedScore >= MATCH_STRONG) return new MatchEval(bestRes, bestVec);

        // Probe +-9 deg roll at best scale if head might be slightly tilted
        if (Math.abs(df.rollRad) < 0.05f) {
            float[] rolls = { -0.157f, 0.157f }; // +-9 deg
            for (float r : rolls) {
                ExtractedPatch ep = extractDescriptorWithStats(uf, df.midX, df.midY, df.eyesDist * bestScale, r);
                if (ep == null) continue;
                FaceGalleryStore.ScoreResult sr = FaceGalleryStore.scoreProfile(ep.vec, profile);
                if (sr.combinedScore > bestRes.combinedScore) {
                    bestRes = sr;
                    bestVec = ep.vec;
                    bestRoll = r;
                }
            }
            if (bestRes.combinedScore >= MATCH_STRONG) return new MatchEval(bestRes, bestVec);
        }

        // Stage 2: Fine center shift around best (scale, roll)
        float ed = df.eyesDist * bestScale;
        float[] dxs = { -0.055f * ed, 0.055f * ed, 0f, 0f };
        float[] dys = { 0f, 0f, -0.05f * ed, 0.05f * ed };
        float bestDx = 0f, bestDy = 0f;
        for (int i = 0; i < dxs.length; i++) {
            ExtractedPatch ep = extractDescriptorWithStats(uf, df.midX + dxs[i], df.midY + dys[i], ed, bestRoll);
            if (ep == null) continue;
            FaceGalleryStore.ScoreResult sr = FaceGalleryStore.scoreProfile(ep.vec, profile);
            if (sr.combinedScore > bestRes.combinedScore) {
                bestRes = sr;
                bestVec = ep.vec;
                bestDx = dxs[i];
                bestDy = dys[i];
            }
        }

        // Stage 3: Micro scale refine around best (dx, dy, scale, roll) if borderline
        if (bestRes.combinedScore >= 0.56f && bestRes.combinedScore < MATCH_STRONG) {
            float[] fineScales = { 0.96f, 1.04f };
            for (float fsc : fineScales) {
                ExtractedPatch ep = extractDescriptorWithStats(uf, df.midX + bestDx, df.midY + bestDy, ed * fsc, bestRoll);
                if (ep == null) continue;
                FaceGalleryStore.ScoreResult sr = FaceGalleryStore.scoreProfile(ep.vec, profile);
                if (sr.combinedScore > bestRes.combinedScore) {
                    bestRes = sr;
                    bestVec = ep.vec;
                }
            }
        }
        return new MatchEval(bestRes, bestVec);
    }

    private void openCameraWithReader(
            final TaskHandle task,
            final int capW,
            final int capH,
            final Surface previewSurface,
            final FrameConsumer consumer,
            final ErrorConsumer errConsumer) {
        openCameraAttempt(task, capW, capH, previewSurface, consumer, errConsumer, 0);
    }

    private void openCameraAttempt(
            final TaskHandle task,
            final int capW,
            final int capH,
            final Surface previewSurface,
            final FrameConsumer consumer,
            final ErrorConsumer errConsumer,
            final int attempt) {
        try {
            if (task.canceled || task.isFinished()) return;
            CameraManager cm = ensureCameraManager();
            if (cm == null) {
                Log.e(TAG, "CameraManager unavailable");
                errConsumer.onErr(-2);
                return;
            }

            final ImageReader reader = ImageReader.newInstance(capW, capH, ImageFormat.YUV_420_888, 3);
            final boolean[] gotFrame = { false };

            synchronized (mStateLock) {
                if (task.canceled || task.isFinished() || mActiveTask != task) {
                    reader.close();
                    return;
                }
                if (mImageReader != null) {
                    try { mImageReader.close(); } catch (Throwable ignored) {}
                }
                mImageReader = reader;
                mCamState = CAM_OPENING;
            }

            // Watchdog in case Camera2 open/session hangs without callback
            mCamHandler.postDelayed(() -> {
                if (!gotFrame[0] && !task.canceled && !task.isFinished()) {
                    Log.w(TAG, "Camera open/first-frame watchdog triggered (" + CAMERA_OPEN_WATCHDOG_MS + "ms)");
                    errConsumer.onErr(-6);
                }
            }, CAMERA_OPEN_WATCHDOG_MS);

            reader.setOnImageAvailableListener(r -> {
                Image img = null;
                try {
                    img = r.acquireLatestImage();
                    if (img == null || task.canceled || task.isFinished()) return;
                    gotFrame[0] = true;
                    // Drop frame cleanly if CV worker is busy so mCamHandler stays 0ms non-blocking
                    if (!mWorkerBusy.compareAndSet(false, true)) return;

                    final UprightFrame uf = extractUpright(img);
                    mWorkerHandler.post(() -> {
                        try {
                            if (!task.canceled && !task.isFinished()) {
                                consumer.accept(uf, task);
                            }
                        } catch (Throwable t) {
                            Log.w(TAG, "Worker frame processing exception", t);
                        } finally {
                            mWorkerBusy.set(false);
                        }
                    });
                } catch (Throwable t) {
                    mWorkerBusy.set(false);
                    Log.w(TAG, "ImageReader acquire exception", t);
                } finally {
                    if (img != null) img.close();
                }
            }, mCamHandler);

            cm.openCamera(FRONT_CAM_ID, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice camera) {
                    synchronized (mStateLock) {
                        if (task.canceled || task.isFinished() || mActiveTask != task) {
                            mCamState = CAM_CLOSING;
                            mCameraDevice = camera;
                            beginCloseCameraLocked();
                            return;
                        }
                        mCameraDevice = camera;
                        mCamState = CAM_ACTIVE;
                    }
                    startCaptureSession(task, camera, capW, capH, previewSurface, true, consumer, errConsumer);
                }

                @Override
                public void onClosed(CameraDevice camera) {
                    Runnable next = null;
                    synchronized (mStateLock) {
                        if (mCameraDevice == null || mCameraDevice == camera) {
                            next = onCameraFullyClosedLocked();
                        }
                    }
                    if (next != null) next.run();
                }

                @Override
                public void onDisconnected(CameraDevice camera) {
                    Log.w(TAG, "CameraDevice.onDisconnected");
                    synchronized (mStateLock) {
                        mCameraDevice = camera;
                        beginCloseCameraLocked();
                    }
                    errConsumer.onErr(-1);
                }

                @Override
                public void onError(CameraDevice camera, int error) {
                    Log.e(TAG, "CameraDevice.onError: " + error + " attempt=" + attempt);
                    synchronized (mStateLock) {
                        mCameraDevice = camera;
                        if (attempt < 1 && !task.canceled && !task.isFinished() && mActiveTask == task) {
                            final Surface validPrev = (previewSurface != null && previewSurface.isValid()) ? previewSurface : null;
                            mPendingStart = () -> openCameraAttempt(task, capW, capH, validPrev, consumer, errConsumer, attempt + 1);
                            beginCloseCameraLocked();
                            return;
                        }
                        beginCloseCameraLocked();
                    }
                    errConsumer.onErr(error);
                }
            }, mCamHandler);
        } catch (CameraAccessException cae) {
            if (attempt < 2 && !task.canceled && !task.isFinished()) {
                Log.w(TAG, "openCamera busy (reason=" + cae.getReason() + "), retrying...");
                mCamHandler.postDelayed(() -> openCameraAttempt(task, capW, capH, previewSurface, consumer, errConsumer, attempt + 1), 220L);
            } else {
                Log.e(TAG, "openCamera failed", cae);
                synchronized (mStateLock) { mCamState = CAM_IDLE; }
                errConsumer.onErr(-2);
            }
        } catch (Throwable t) {
            Log.e(TAG, "openCamera failed", t);
            synchronized (mStateLock) { mCamState = CAM_IDLE; }
            errConsumer.onErr(-2);
        }
    }

    private void startCaptureSession(
            final TaskHandle task,
            final CameraDevice camera,
            final int capW,
            final int capH,
            final Surface previewSurface,
            final boolean tryPreview,
            final FrameConsumer consumer,
            final ErrorConsumer errConsumer) {
        try {
            final ImageReader reader;
            synchronized (mStateLock) {
                reader = mImageReader;
                if (reader == null || task.canceled || task.isFinished() || mCameraDevice != camera) return;
            }
            final Surface readerSurface = reader.getSurface();
            final boolean usePreview = tryPreview && previewSurface != null && previewSurface.isValid();
            List<Surface> targets = usePreview ? Arrays.asList(readerSurface, previewSurface) : Arrays.asList(readerSurface);

            camera.createCaptureSession(targets, new CameraCaptureSession.StateCallback() {
                @Override
                public void onConfigured(CameraCaptureSession session) {
                    synchronized (mStateLock) {
                        if (task.canceled || task.isFinished() || mCameraDevice != camera) {
                            return;
                        }
                        mSession = session;
                    }
                    try {
                        CaptureRequest.Builder req = camera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                        req.addTarget(readerSurface);
                        if (usePreview) req.addTarget(previewSurface);
                        req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                        req.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON);
                        if (mHwFaceDetectSupported) {
                            req.set(CaptureRequest.STATISTICS_FACE_DETECT_MODE,
                                    CaptureRequest.STATISTICS_FACE_DETECT_MODE_SIMPLE);
                        }
                        if (mPreferredFpsRange != null) {
                            req.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, mPreferredFpsRange);
                        }
                        session.setRepeatingRequest(req.build(), new CameraCaptureSession.CaptureCallback() {
                            @Override
                            public void onCaptureCompleted(CameraCaptureSession s, CaptureRequest r, TotalCaptureResult res) {
                                if (task.canceled || task.isFinished()) return;
                                Face[] faces = res.get(CaptureResult.STATISTICS_FACES);
                                Rect crop = res.get(CaptureResult.SCALER_CROP_REGION);
                                if (faces != null) {
                                    mLatestHwFaces = faces;
                                    mLatestCropRegion = crop;
                                    mLatestHwFaceTimeMs = SystemClock.uptimeMillis();
                                }
                            }
                        }, mCamHandler);
                    } catch (Throwable t) {
                        Log.e(TAG, "setRepeatingRequest failed", t);
                        errConsumer.onErr(-3);
                    }
                }

                @Override
                public void onConfigureFailed(CameraCaptureSession session) {
                    Log.w(TAG, "createCaptureSession failed (cap=" + capW + "x" + capH + " usePreview=" + usePreview + ")");
                    if (usePreview && capW == ENROLL_CAP_W && capH == ENROLL_CAP_H) {
                        synchronized (mStateLock) {
                            if (!task.canceled && !task.isFinished() && mActiveTask == task) {
                                mPendingStart = () -> openCameraAttempt(task, AUTH_CAP_W, AUTH_CAP_H, previewSurface, consumer, errConsumer, 1);
                                beginCloseCameraLocked();
                                return;
                            }
                        }
                    } else if (usePreview) {
                        startCaptureSession(task, camera, capW, capH, null, false, consumer, errConsumer);
                        return;
                    }
                    errConsumer.onErr(-4);
                }
            }, mCamHandler);
        } catch (Throwable t) {
            Log.e(TAG, "startCaptureSession exception", t);
            if (tryPreview && previewSurface != null) {
                startCaptureSession(task, camera, capW, capH, null, false, consumer, errConsumer);
            } else {
                errConsumer.onErr(-5);
            }
        }
    }

    private static final class UprightFrame {
        final int width;
        final int height;
        final int srcW;
        final int srcH;
        final byte[] luma;
        final float meanLuma;
        UprightFrame(int w, int h, int sw, int sh, byte[] y, float m) {
            width = w; height = h; srcW = sw; srcH = sh; luma = y; meanLuma = m;
        }
    }

    private UprightFrame extractUpright(Image img) {
        Image.Plane yPlane = img.getPlanes()[0];
        ByteBuffer buf = yPlane.getBuffer();
        int rowStride = yPlane.getRowStride();
        int pixStride = yPlane.getPixelStride();
        int srcW = img.getWidth();
        int srcH = img.getHeight();
        int need = buf.remaining();
        if (mYCopyBuf == null || mYCopyBuf.length < need) {
            mYCopyBuf = new byte[need];
        }
        buf.get(mYCopyBuf, 0, need);
        byte[] raw = mYCopyBuf;

        // 2x2 box-filter decimation for >=960px streams (clean anti-aliased 544x544 matching 480x640 auth)
        int step = (srcW >= 960) ? 2 : 1;
        int rotW = (mSensorOrientation == 90 || mSensorOrientation == 270) ? srcH : srcW;
        int rotH = (mSensorOrientation == 90 || mSensorOrientation == 270) ? srcW : srcH;
        int outW = rotW / step;
        int outH = rotH / step;
        byte[] out = new byte[outW * outH];
        long sum = 0;

        if (step == 2) {
            for (int oy = 0; oy < outH; oy++) {
                int ry = oy * 2;
                for (int ox = 0; ox < outW; ox++) {
                    int rx = ox * 2;
                    int acc = 0;
                    for (int dy = 0; dy < 2; dy++) {
                        for (int dx = 0; dx < 2; dx++) {
                            int rrx = rx + dx;
                            int rry = ry + dy;
                            int sx, sy;
                            if (mSensorOrientation == 270) { sx = srcW - 1 - rry; sy = rrx; }
                            else if (mSensorOrientation == 90) { sx = rry; sy = srcH - 1 - rrx; }
                            else if (mSensorOrientation == 180) { sx = srcW - 1 - rrx; sy = srcH - 1 - rry; }
                            else { sx = rrx; sy = rry; }
                            int idx = sy * rowStride + sx * pixStride;
                            acc += (idx >= 0 && idx < need) ? (raw[idx] & 0xFF) : 0;
                        }
                    }
                    int v = acc >> 2;
                    out[oy * outW + ox] = (byte) v;
                    sum += v;
                }
            }
        } else {
            for (int oy = 0; oy < outH; oy++) {
                for (int ox = 0; ox < outW; ox++) {
                    int sx, sy;
                    if (mSensorOrientation == 270) { sx = srcW - 1 - oy; sy = ox; }
                    else if (mSensorOrientation == 90) { sx = oy; sy = srcH - 1 - ox; }
                    else if (mSensorOrientation == 180) { sx = srcW - 1 - ox; sy = srcH - 1 - oy; }
                    else { sx = ox; sy = oy; }
                    int idx = sy * rowStride + sx * pixStride;
                    int v = (idx >= 0 && idx < need) ? (raw[idx] & 0xFF) : 0;
                    out[oy * outW + ox] = (byte) v;
                    sum += v;
                }
            }
        }
        return new UprightFrame(outW, outH, srcW, srcH, out, sum / (float) out.length);
    }

    private static final class DetectedFace {
        final float midX, midY, eyesDist, conf, rollRad;
        final boolean fromHwOnly;
        DetectedFace(float x, float y, float d, float c, float roll, boolean hwOnly) {
            midX = x; midY = y; eyesDist = d; conf = c; rollRad = roll; fromHwOnly = hwOnly;
        }
    }

    private Rect mapHwBoundsToUpright(Rect hwBounds, UprightFrame uf) {
        Rect crop = mLatestCropRegion;
        if (crop == null || crop.width() <= 0 || crop.height() <= 0) {
            crop = mActiveArraySize;
        }
        float cropW = crop.width();
        float cropH = crop.height();
        float srcRatio = (float) uf.srcW / (float) uf.srcH;
        float cropRatio = cropW / cropH;
        float effLeft = crop.left;
        float effTop = crop.top;
        float effW = cropW;
        float effH = cropH;
        if (cropRatio > srcRatio + 0.01f) {
            effW = cropH * srcRatio;
            effLeft = crop.left + (cropW - effW) * 0.5f;
        } else if (cropRatio < srcRatio - 0.01f) {
            effH = cropW / srcRatio;
            effTop = crop.top + (cropH - effH) * 0.5f;
        }

        float u1 = (hwBounds.left - effLeft) / effW;
        float v1 = (hwBounds.top - effTop) / effH;
        float u2 = (hwBounds.right - effLeft) / effW;
        float v2 = (hwBounds.bottom - effTop) / effH;

        float nx1, ny1, nx2, ny2;
        if (mSensorOrientation == 270) {
            nx1 = v1; nx2 = v2;
            ny1 = 1f - u2; ny2 = 1f - u1;
        } else if (mSensorOrientation == 90) {
            nx1 = 1f - v2; nx2 = 1f - v1;
            ny1 = u1; ny2 = u2;
        } else if (mSensorOrientation == 180) {
            nx1 = 1f - u2; nx2 = 1f - u1;
            ny1 = 1f - v2; ny2 = 1f - v1;
        } else {
            nx1 = u1; nx2 = u2;
            ny1 = v1; ny2 = v2;
        }

        int l = Math.max(0, Math.round(Math.min(nx1, nx2) * uf.width));
        int t = Math.max(0, Math.round(Math.min(ny1, ny2) * uf.height));
        int r = Math.min(uf.width, Math.round(Math.max(nx1, nx2) * uf.width));
        int b = Math.min(uf.height, Math.round(Math.max(ny1, ny2) * uf.height));
        return new Rect(l, t, r, b);
    }

    private DetectedFace detectBestFace(UprightFrame uf, boolean allowHwFallback, boolean tryMultiAngle) {
        long now = SystemClock.uptimeMillis();
        Face[] hwFaces = (now - mLatestHwFaceTimeMs < 350L) ? mLatestHwFaces : null;
        if (hwFaces != null && hwFaces.length > 0) {
            Face bestHw = null;
            int bestArea = 0;
            for (Face f : hwFaces) {
                if (f == null || f.getBounds() == null) continue;
                Rect r = f.getBounds();
                int area = Math.max(0, r.width()) * Math.max(0, r.height());
                if (area > bestArea) {
                    bestArea = area;
                    bestHw = f;
                }
            }
            if (bestHw != null) {
                Rect ur = mapHwBoundsToUpright(bestHw.getBounds(), uf);
                if (ur.width() >= 48 && ur.height() >= 48) {
                    int padX = ur.width() / 4;
                    int padY = ur.height() / 4;
                    int rx0 = Math.max(0, ur.left - padX);
                    int ry0 = Math.max(0, ur.top - padY);
                    int rx1 = Math.min(uf.width, ur.right + padX);
                    int ry1 = Math.min(uf.height, ur.bottom + padY);
                    DetectedFace eyeFace = runFaceDetectorOnRoi(uf, rx0, ry0, rx1 - rx0, ry1 - ry0, 220, 0.22f, 0f);
                    if (eyeFace != null) {
                        return eyeFace;
                    }
                    if (tryMultiAngle) {
                        for (float ang : new float[]{ -0.244f, 0.244f }) { // +-14 deg
                            DetectedFace rotFace = runFaceDetectorOnRoi(uf, rx0, ry0, rx1 - rx0, ry1 - ry0, 180, 0.24f, ang);
                            if (rotFace != null) return rotFace;
                        }
                    }
                    // HW ISP fallback when eyes missed in dim/angled light (score>=1 covers HAL SIMPLE mode)
                    if (allowHwFallback && bestHw.getScore() >= 1) {
                        float eyeDist = ur.width() * 0.43f;
                        float midX = ur.exactCenterX();
                        float midY = ur.top + ur.height() * 0.38f;
                        return new DetectedFace(midX, midY, eyeDist, Math.max(0.4f, bestHw.getScore() / 100f), 0f, true);
                    }
                }
            }
        }

        // Full-frame contrast-normalized FaceDetector fallback
        DetectedFace full = runFaceDetectorOnRoi(uf, 0, 0, uf.width, uf.height, 260, 0.30f, 0f);
        if (full != null) return full;

        if (tryMultiAngle) {
            for (float ang : new float[]{ -0.244f, 0.244f }) {
                DetectedFace rot = runFaceDetectorOnRoi(uf, 0, 0, uf.width, uf.height, 220, 0.30f, ang);
                if (rot != null) return rot;
            }
        }
        return null;
    }

    private DetectedFace runFaceDetectorOnRoi(
            UprightFrame uf, int rx, int ry, int rw, int rh, int targetMaxDim, float minConf, float rotRad) {
        if (rw < 32 || rh < 32) return null;
        int maxDim = Math.max(rw, rh);
        float scale = (maxDim > targetMaxDim) ? (targetMaxDim / (float) maxDim) : 1.0f;
        int dw = Math.max(32, Math.round(rw * scale) & ~1);
        int dh = Math.max(32, Math.round(rh * scale));

        // Sample & compute percentile min/max for contrast-stretched RGB_565 (boosts dim/backlit detection)
        byte[] gray = new byte[dw * dh];
        int[] hist = new int[256];
        float rcx = rx + rw * 0.5f;
        float rcy = ry + rh * 0.5f;
        float cosA = (float) Math.cos(rotRad);
        float sinA = (float) Math.sin(rotRad);
        float invScaleX = rw / (float) dw;
        float invScaleY = rh / (float) dh;

        for (int y = 0; y < dh; y++) {
            float dy = (y + 0.5f - dh * 0.5f) * invScaleY;
            for (int x = 0; x < dw; x++) {
                float dx = (x + 0.5f - dw * 0.5f) * invScaleX;
                float fx = (rotRad == 0f) ? (rx + (x + 0.5f) * invScaleX) : (rcx + dx * cosA - dy * sinA);
                float fy = (rotRad == 0f) ? (ry + (y + 0.5f) * invScaleY) : (rcy + dx * sinA + dy * cosA);
                int ix = Math.max(0, Math.min(uf.width - 2, (int) Math.floor(fx)));
                int iy = Math.max(0, Math.min(uf.height - 2, (int) Math.floor(fy)));
                float wx = Math.max(0f, Math.min(1f, fx - ix));
                float wy = Math.max(0f, Math.min(1f, fy - iy));
                int i00 = iy * uf.width + ix;
                float p00 = uf.luma[i00] & 0xFF;
                float p10 = uf.luma[i00 + 1] & 0xFF;
                float p01 = uf.luma[i00 + uf.width] & 0xFF;
                float p11 = uf.luma[i00 + uf.width + 1] & 0xFF;
                int lum = Math.round((p00 * (1f - wx) + p10 * wx) * (1f - wy)
                        + (p01 * (1f - wx) + p11 * wx) * wy);
                if (lum < 0) lum = 0;
                else if (lum > 255) lum = 255;
                gray[y * dw + x] = (byte) lum;
                hist[lum]++;
            }
        }

        int total = dw * dh;
        int lowCut = total / 50;   // 2nd percentile
        int highCut = total * 49 / 50; // 98th percentile
        int acc = 0, pLow = 0, pHigh = 255;
        boolean gotLow = false;
        for (int i = 0; i < 256; i++) {
            acc += hist[i];
            if (!gotLow && acc >= lowCut) { pLow = i; gotLow = true; }
            if (acc >= highCut) { pHigh = i; break; }
        }
        float span = Math.max(24f, pHigh - pLow);

        int[] rgb = new int[total];
        for (int i = 0; i < total; i++) {
            int raw = gray[i] & 0xFF;
            float norm = (raw - pLow) / span;
            if (norm < 0f) norm = 0f;
            else if (norm > 1f) norm = 1f;
            // Mild gamma boost helps dark shadows without washing highlights
            int stretched = Math.round((0.55f * norm + 0.45f * (float) Math.sqrt(norm)) * 255f);
            rgb[i] = 0xFF000000 | (stretched << 16) | (stretched << 8) | stretched;
        }

        Bitmap bmp = Bitmap.createBitmap(rgb, dw, dh, Bitmap.Config.RGB_565);
        FaceDetector detector = new FaceDetector(dw, dh, 1);
        FaceDetector.Face[] faces = new FaceDetector.Face[1];
        int found = detector.findFaces(bmp, faces);
        bmp.recycle();
        if (found <= 0 || faces[0] == null) return null;
        float conf = faces[0].confidence();
        if (conf < minConf) return null;
        PointF mid = new PointF();
        faces[0].getMidPoint(mid);

        float fullEyeDist = (faces[0].eyesDistance() / dw) * rw;
        float fullMidX, fullMidY;
        if (rotRad == 0f) {
            fullMidX = rx + (mid.x / dw) * rw;
            fullMidY = ry + (mid.y / dh) * rh;
        } else {
            float dx = (mid.x - dw * 0.5f) * invScaleX;
            float dy = (mid.y - dh * 0.5f) * invScaleY;
            fullMidX = rcx + dx * cosA - dy * sinA;
            fullMidY = rcy + dx * sinA + dy * cosA;
        }
        return new DetectedFace(fullMidX, fullMidY, fullEyeDist, conf, rotRad, false);
    }

    private static final class ExtractedPatch {
        final float[] vec;
        final float sharpness;
        ExtractedPatch(float[] v, float s) { vec = v; sharpness = s; }
    }

    private ExtractedPatch extractDescriptorWithStats(
            UprightFrame uf, float midX, float midY, float eyeDist, float rollRad) {
        if (eyeDist < 22f) return null;
        float boxW = 1.96f * eyeDist;
        float boxH = 1.96f * eyeDist;
        float x0 = midX - 0.98f * eyeDist;
        float y0 = midY - 0.52f * eyeDist;

        // Require at least 85% of face box inside the image
        float ix0 = Math.max(0f, x0), iy0 = Math.max(0f, y0);
        float ix1 = Math.min(uf.width, x0 + boxW), iy1 = Math.min(uf.height, y0 + boxH);
        if ((ix1 - ix0) * (iy1 - iy0) < 0.85f * boxW * boxH) return null;

        float cosR = (rollRad == 0f) ? 1f : (float) Math.cos(rollRad);
        float sinR = (rollRad == 0f) ? 0f : (float) Math.sin(rollRad);

        // Bilinear resample into PAD_GRID x PAD_GRID (42x42)
        float[] raw = new float[PAD_GRID * PAD_GRID];
        double sum = 0, sum2 = 0;
        for (int py = 0; py < PAD_GRID; py++) {
            float offY = (-0.52f + ((py - 0.5f) / FACE_GRID) * 1.96f) * eyeDist;
            for (int px = 0; px < PAD_GRID; px++) {
                float offX = (-0.98f + ((px - 0.5f) / FACE_GRID) * 1.96f) * eyeDist;
                float fx = (rollRad == 0f) ? (midX + offX) : (midX + offX * cosR - offY * sinR);
                float fy = (rollRad == 0f) ? (midY + offY) : (midY + offX * sinR + offY * cosR);
                int ix = Math.max(0, Math.min(uf.width - 2, (int) Math.floor(fx)));
                int iy = Math.max(0, Math.min(uf.height - 2, (int) Math.floor(fy)));
                float wx = Math.max(0f, Math.min(1f, fx - ix));
                float wy = Math.max(0f, Math.min(1f, fy - iy));
                int i00 = iy * uf.width + ix;
                float p00 = uf.luma[i00] & 0xFF;
                float p10 = uf.luma[i00 + 1] & 0xFF;
                float p01 = uf.luma[i00 + uf.width] & 0xFF;
                float p11 = uf.luma[i00 + uf.width + 1] & 0xFF;
                float v = (p00 * (1f - wx) + p10 * wx) * (1f - wy)
                        + (p01 * (1f - wx) + p11 * wx) * wy;
                raw[py * PAD_GRID + px] = v;
                if (py >= 1 && py <= FACE_GRID && px >= 1 && px <= FACE_GRID) {
                    sum += v;
                    sum2 += v * v;
                }
            }
        }

        int fn = FACE_GRID * FACE_GRID;
        double rawMean = sum / fn;
        double rawVar = sum2 / fn - rawMean * rawMean;
        if (rawVar < 64.0) return null;

        float[] vec = new float[VECTOR_LEN];

        // 1. O(1) Integral-Image 7x7 Tan-Triggs local contrast normalization + elliptical mask -> 24x24
        float[] gamma = new float[PAD_GRID * PAD_GRID];
        for (int i = 0; i < gamma.length; i++) {
            gamma[i] = (float) Math.sqrt(Math.max(0f, raw[i]));
        }

        int satStride = FACE_GRID + 1;
        double[] sat = new double[satStride * satStride];
        double[] sat2 = new double[satStride * satStride];
        for (int y = 0; y < FACE_GRID; y++) {
            double rowS = 0.0, rowS2 = 0.0;
            for (int x = 0; x < FACE_GRID; x++) {
                double val = raw[(y + 1) * PAD_GRID + (x + 1)];
                rowS += val;
                rowS2 += val * val;
                int si = (y + 1) * satStride + (x + 1);
                sat[si] = sat[si - satStride] + rowS;
                sat2[si] = sat2[si - satStride] + rowS2;
            }
        }

        float[] locNorm = new float[fn];
        for (int y = 0; y < FACE_GRID; y++) {
            int yMin = Math.max(0, y - 3), yMax = Math.min(FACE_GRID - 1, y + 3) + 1;
            for (int x = 0; x < FACE_GRID; x++) {
                int xMin = Math.max(0, x - 3), xMax = Math.min(FACE_GRID - 1, x + 3) + 1;
                int cnt = (yMax - yMin) * (xMax - xMin);
                int a = yMin * satStride + xMin;
                int b = yMin * satStride + xMax;
                int c = yMax * satStride + xMin;
                int d = yMax * satStride + xMax;
                float mu = (float) ((sat[d] - sat[b] - sat[c] + sat[a]) / cnt);
                float mu2 = (float) ((sat2[d] - sat2[b] - sat2[c] + sat2[a]) / cnt);
                float var = Math.max(16f, mu2 - mu * mu);
                float norm = (raw[(y + 1) * PAD_GRID + (x + 1)] - mu) / (float) Math.sqrt(var);
                if (norm > 3f) norm = 3f;
                else if (norm < -3f) norm = -3f;
                locNorm[y * FACE_GRID + x] = norm * ELLIPSE_MASK[y * FACE_GRID + x];
            }
        }

        for (int iy = 0; iy < INT_DIM; iy++) {
            float fy = ((iy + 0.5f) / INT_DIM) * FACE_GRID - 0.5f;
            int y0i = Math.max(0, Math.min(FACE_GRID - 2, (int) Math.floor(fy)));
            float wy = Math.max(0f, Math.min(1f, fy - y0i));
            for (int ix = 0; ix < INT_DIM; ix++) {
                float fx = ((ix + 0.5f) / INT_DIM) * FACE_GRID - 0.5f;
                int x0i = Math.max(0, Math.min(FACE_GRID - 2, (int) Math.floor(fx)));
                float wx = Math.max(0f, Math.min(1f, fx - x0i));
                int idx = y0i * FACE_GRID + x0i;
                vec[iy * INT_DIM + ix] = (locNorm[idx] * (1f - wx) + locNorm[idx + 1] * wx) * (1f - wy)
                        + (locNorm[idx + FACE_GRID] * (1f - wx) + locNorm[idx + FACE_GRID + 1] * wx) * wy;
            }
        }
        FaceGalleryStore.zeroMeanAndUnitNorm(vec, 0, INT_LEN);

        // 2. Elliptical 5x5 Spatial Grid x 8-bin Unsigned HOG on gamma-compressed face (200 floats)
        int cellSizeHog = FACE_GRID / HOG_CELLS;
        float gradSum = 0f;
        int gradCnt = 0;
        for (int y = 0; y < FACE_GRID; y++) {
            int cy = Math.min(HOG_CELLS - 1, y / cellSizeHog);
            for (int x = 0; x < FACE_GRID; x++) {
                float mw = ELLIPSE_MASK[y * FACE_GRID + x];
                if (mw <= 0.01f) continue;
                int c = (y + 1) * PAD_GRID + (x + 1);
                float gx = (gamma[c + 1 - PAD_GRID] + 2f * gamma[c + 1] + gamma[c + 1 + PAD_GRID])
                         - (gamma[c - 1 - PAD_GRID] + 2f * gamma[c - 1] + gamma[c - 1 + PAD_GRID]);
                float gy = (gamma[c + PAD_GRID - 1] + 2f * gamma[c + PAD_GRID] + gamma[c + PAD_GRID + 1])
                         - (gamma[c - PAD_GRID - 1] + 2f * gamma[c - PAD_GRID] + gamma[c - PAD_GRID + 1]);
                float mag = (float) Math.hypot(gx, gy);
                if (y >= 8 && y < 32 && x >= 8 && x < 32) {
                    float rgx = raw[c + 1] - raw[c - 1];
                    float rgy = raw[c + PAD_GRID] - raw[c - PAD_GRID];
                    gradSum += (float) Math.hypot(rgx, rgy);
                    gradCnt++;
                }
                double ang = Math.atan2(gy, gx);
                if (ang < 0) ang += Math.PI;
                if (ang >= Math.PI) ang -= Math.PI;
                float binF = (float) (ang * (HOG_BINS / Math.PI));
                int b0 = ((int) Math.floor(binF)) % HOG_BINS;
                int b1 = (b0 + 1) % HOG_BINS;
                float f1 = binF - (float) Math.floor(binF);
                int cx = Math.min(HOG_CELLS - 1, x / cellSizeHog);
                int cellOff = INT_LEN + (cy * HOG_CELLS + cx) * HOG_BINS;
                float wMag = mag * mw;
                vec[cellOff + b0] += wMag * (1f - f1);
                vec[cellOff + b1] += wMag * f1;
            }
        }
        for (int i = INT_LEN; i < INT_LEN + HOG_LEN; i++) {
            vec[i] = (float) Math.sqrt(Math.max(0f, vec[i]));
        }
        FaceGalleryStore.zeroMeanAndUnitNorm(vec, INT_LEN, HOG_LEN);

        // 3. Elliptical 4x4 Spatial Grid x 16-bin Center-Symmetric LBP (256 floats)
        int lbpOff = INT_LEN + HOG_LEN;
        int cellSizeLbp = FACE_GRID / LBP_CELLS;
        for (int y = 0; y < FACE_GRID; y++) {
            int cy = Math.min(LBP_CELLS - 1, y / cellSizeLbp);
            for (int x = 0; x < FACE_GRID; x++) {
                float mw = ELLIPSE_MASK[y * FACE_GRID + x];
                if (mw <= 0.1f) continue;
                int c = (y + 1) * PAD_GRID + (x + 1);
                int code = 0;
                if (raw[c + 1] - raw[c - 1] > 2.0f) code |= 1;
                if (raw[c + PAD_GRID + 1] - raw[c - PAD_GRID - 1] > 2.0f) code |= 2;
                if (raw[c + PAD_GRID] - raw[c - PAD_GRID] > 2.0f) code |= 4;
                if (raw[c + PAD_GRID - 1] - raw[c - PAD_GRID + 1] > 2.0f) code |= 8;
                int cx = Math.min(LBP_CELLS - 1, x / cellSizeLbp);
                vec[lbpOff + (cy * LBP_CELLS + cx) * LBP_BINS + code] += mw;
            }
        }
        for (int i = lbpOff; i < VECTOR_LEN; i++) {
            vec[i] = (float) Math.sqrt(Math.max(0f, vec[i]));
        }
        FaceGalleryStore.zeroMeanAndUnitNorm(vec, lbpOff, LBP_LEN);

        float sharpness = (gradCnt > 0) ? (gradSum / gradCnt) : 0f;
        return new ExtractedPatch(vec, sharpness);
    }

    private static float maxEntrySimilarity(float[] probe, List<FaceGalleryStore.Entry> gallery) {
        float best = -1f;
        for (FaceGalleryStore.Entry e : gallery) {
            double dotInt = 0, dotHog = 0, dotLbp = 0;
            for (int i = 0; i < INT_LEN; i++) dotInt += probe[i] * e.vec[i];
            int hogEnd = INT_LEN + HOG_LEN;
            for (int i = INT_LEN; i < hogEnd; i++) dotHog += probe[i] * e.vec[i];
            for (int i = hogEnd; i < VECTOR_LEN; i++) dotLbp += probe[i] * e.vec[i];
            float s = (float) (FaceGalleryStore.DEFAULT_W_INT * dotInt
                    + FaceGalleryStore.DEFAULT_W_HOG * dotHog
                    + FaceGalleryStore.DEFAULT_W_LBP * dotLbp);
            if (s > best) best = s;
        }
        return best;
    }
}
