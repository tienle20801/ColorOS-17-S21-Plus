package com.t2s.facehal;

import android.hardware.biometrics.common.ICancellationSignal;
import android.hardware.biometrics.common.OperationContext;
import android.hardware.biometrics.face.AcquiredInfo;
import android.hardware.biometrics.face.AuthenticationFrame;
import android.hardware.biometrics.face.BaseFrame;
import android.hardware.biometrics.face.Cell;
import android.hardware.biometrics.face.EnrollmentFrame;
import android.hardware.biometrics.face.EnrollmentStage;
import android.hardware.biometrics.face.EnrollmentStageConfig;
import android.hardware.biometrics.face.Error;
import android.hardware.biometrics.face.FaceEnrollOptions;
import android.hardware.biometrics.face.Feature;
import android.hardware.biometrics.face.ISession;
import android.hardware.biometrics.face.ISessionCallback;
import android.hardware.common.NativeHandle;
import android.hardware.keymaster.HardwareAuthToken;
import android.hardware.keymaster.Timestamp;
import android.os.RemoteException;
import android.os.SystemClock;
import android.util.Log;
import android.view.Surface;

import java.io.File;
import java.security.SecureRandom;
import java.util.List;

/**
 * Per-user AIDL biometric session handling enrollment persistence, authentication, and cancellation.
 */
public final class SessionImpl extends ISession.Stub {
    private static final String TAG = "T2sFaceHal";
    private static final String STORE_DIR = "/data/vendor_de/t2s_face";
    // Non-zero high nibble (0x10000001) satisfies OplusFaceManager.distinguishFacesAndPalm() == 1 (Face).
    private static final int FACE_ENROLLMENT_ID = 0x10000001;
    private static final int HW_AUTH_FACE = 4;

    private final int mSensorId;
    private final int mUserId;
    private final ISessionCallback mCb;
    private final CameraFaceEngine mEngine;
    private final SecureRandom mRng = new SecureRandom();
    private final File mStoreFile;
    private final FaceGalleryStore mStore;

    private long mActiveChallenge = 0L;
    private volatile boolean mClosed = false;

    public SessionImpl(int sensorId, int userId, ISessionCallback cb, CameraFaceEngine engine) {
        mSensorId = sensorId;
        mUserId = userId;
        mCb = cb;
        mEngine = engine;
        File dir = new File(STORE_DIR);
        if (!dir.exists()) {
            dir.mkdirs();
        }
        mStoreFile = new File(dir, "user_" + userId + ".dat");
        mStore = new FaceGalleryStore(mStoreFile);
        mStore.loadIfNeeded();
    }

    private long nextNonZeroRandom() {
        long v = 0;
        while (v == 0) {
            v = mRng.nextLong() & 0x7FFFFFFFFFFFFFFFL;
        }
        return v;
    }

    @Override
    public void generateChallenge() throws RemoteException {
        mActiveChallenge = nextNonZeroRandom();
        Log.d(TAG, "generateChallenge -> " + mActiveChallenge);
        mCb.onChallengeGenerated(mActiveChallenge);
    }

    @Override
    public void revokeChallenge(long challenge) throws RemoteException {
        if (mActiveChallenge == challenge) {
            mActiveChallenge = 0L;
        }
        Log.d(TAG, "revokeChallenge(" + challenge + ")");
        mCb.onChallengeRevoked(challenge);
    }

    @Override
    public EnrollmentStageConfig[] getEnrollmentConfig(byte enrollmentType) {
        return new EnrollmentStageConfig[0];
    }

    @Override
    public ICancellationSignal enroll(HardwareAuthToken hat, byte type, byte[] features, NativeHandle previewSurface) {
        return startEnrollInternal(null);
    }

    @Override
    public ICancellationSignal enrollWithContext(
            HardwareAuthToken hat, byte type, byte[] features, NativeHandle previewSurface, OperationContext context) {
        return startEnrollInternal(null);
    }

    @Override
    public ICancellationSignal enrollWithOptions(FaceEnrollOptions options) {
        Surface preview = (options != null) ? options.surfacePreview : null;
        return startEnrollInternal(preview);
    }

    private ICancellationSignal startEnrollInternal(Surface previewSurface) {
        Log.i(TAG, "startEnrollInternal user=" + mUserId + " preview=" + previewSurface);
        final CameraFaceEngine.TaskHandle handle = mEngine.startEnroll(previewSurface, new CameraFaceEngine.EnrollListener() {
            @Override
            public void onAcquire(byte acquiredInfo) {
                try {
                    EnrollmentFrame frame = new EnrollmentFrame();
                    frame.cell = new Cell();
                    frame.stage = EnrollmentStage.HOLD_STILL_IN_CENTER;
                    BaseFrame bf = new BaseFrame();
                    bf.acquiredInfo = acquiredInfo;
                    bf.vendorCode = 0;
                    bf.distance = 0.0f;
                    bf.pan = 0.0f;
                    bf.tilt = 0.0f;
                    bf.isCancellable = false;
                    frame.data = bf;
                    mCb.onEnrollmentFrame(frame);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onProgress(int remaining) {
                try {
                    Log.i(TAG, "Enroll progress remaining=" + remaining);
                    mCb.onEnrollmentProgress(FACE_ENROLLMENT_ID, remaining);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onComplete(List<FaceGalleryStore.Entry> coreEntries) {
                long newAuthId = nextNonZeroRandom();
                mStore.saveEnrollment(coreEntries, newAuthId, mStore.isRequireAttention());
                try {
                    Log.i(TAG, "Enroll complete -> id=" + FACE_ENROLLMENT_ID + " core=" + coreEntries.size());
                    mCb.onEnrollmentProgress(FACE_ENROLLMENT_ID, 0);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onError(byte error) {
                try {
                    Log.w(TAG, "Enroll error=" + error);
                    mCb.onError(error, 0);
                } catch (RemoteException ignored) {}
            }
        });
        return new CancelSignalImpl(handle);
    }

    @Override
    public ICancellationSignal authenticate(long operationId) {
        return startAuthInternal(operationId);
    }

    @Override
    public ICancellationSignal authenticateWithContext(long operationId, OperationContext context) {
        return startAuthInternal(operationId);
    }

    private ICancellationSignal startAuthInternal(final long operationId) {
        final long authId;
        synchronized (this) {
            authId = mStore.getAuthenticatorId();
        }
        if (!mStore.hasTemplates()) {
            Log.w(TAG, "authenticate requested with no enrolled face for user " + mUserId);
            CameraFaceEngine.TaskHandle noop = new CameraFaceEngine.TaskHandle();
            try {
                mCb.onError(Error.UNABLE_TO_PROCESS, 0);
            } catch (RemoteException ignored) {}
            return new CancelSignalImpl(noop);
        }

        Log.i(TAG, "startAuthInternal user=" + mUserId + " opId=" + operationId
                + " total=" + mStore.getTemplateCount() + " core=" + mStore.getCoreCount());
        final CameraFaceEngine.TaskHandle handle = mEngine.startAuth(mStore, new CameraFaceEngine.AuthListener() {
            @Override
            public void onAcquire(byte acquiredInfo) {
                try {
                    AuthenticationFrame frame = new AuthenticationFrame();
                    BaseFrame bf = new BaseFrame();
                    bf.acquiredInfo = acquiredInfo;
                    bf.vendorCode = 0;
                    bf.isCancellable = false;
                    frame.data = bf;
                    mCb.onAuthenticationFrame(frame);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onSuccess(float score) {
                HardwareAuthToken hat = new HardwareAuthToken();
                hat.challenge = operationId;
                hat.userId = 0L;
                hat.authenticatorId = authId;
                hat.authenticatorType = HW_AUTH_FACE;
                Timestamp ts = new Timestamp();
                ts.milliSeconds = SystemClock.elapsedRealtime();
                hat.timestamp = ts;
                hat.mac = new byte[32];
                try {
                    Log.i(TAG, "Auth succeeded (score=" + score + ") id=" + FACE_ENROLLMENT_ID);
                    mCb.onAuthenticationSucceeded(FACE_ENROLLMENT_ID, hat);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onFailed() {
                try {
                    Log.i(TAG, "Auth failed (timeout / mismatch)");
                    mCb.onAuthenticationFailed();
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onError(byte error) {
                try {
                    Log.w(TAG, "Auth error=" + error);
                    mCb.onError(error, 0);
                } catch (RemoteException ignored) {}
            }
        });
        return new CancelSignalImpl(handle);
    }

    @Override
    public ICancellationSignal detectInteraction() {
        return startAuthInternal(0L);
    }

    @Override
    public ICancellationSignal detectInteractionWithContext(OperationContext context) {
        return startAuthInternal(0L);
    }

    @Override
    public synchronized void enumerateEnrollments() throws RemoteException {
        int[] ids = mStore.hasTemplates() ? new int[]{ FACE_ENROLLMENT_ID } : new int[0];
        Log.i(TAG, "enumerateEnrollments user=" + mUserId + " count=" + ids.length);
        mCb.onEnrollmentsEnumerated(ids);
    }

    @Override
    public synchronized void removeEnrollments(int[] enrollmentIds) throws RemoteException {
        Log.i(TAG, "removeEnrollments user=" + mUserId);
        mStore.delete();
        mCb.onEnrollmentsRemoved(enrollmentIds != null ? enrollmentIds : new int[0]);
    }

    @Override
    public synchronized void getFeatures() throws RemoteException {
        byte[] feats = (mStore.hasTemplates() && mStore.isRequireAttention()) ? new byte[]{ Feature.REQUIRE_ATTENTION } : new byte[0];
        mCb.onFeaturesRetrieved(feats);
    }

    @Override
    public synchronized void setFeature(HardwareAuthToken hat, byte feature, boolean enabled) throws RemoteException {
        if (feature == Feature.REQUIRE_ATTENTION) {
            mStore.setRequireAttention(enabled);
        }
        mCb.onFeatureSet(feature);
    }

    @Override
    public synchronized void getAuthenticatorId() throws RemoteException {
        mCb.onAuthenticatorIdRetrieved(mStore.getAuthenticatorId());
    }

    @Override
    public synchronized void invalidateAuthenticatorId() throws RemoteException {
        long newId = mStore.hasTemplates() ? mStore.invalidateAuthenticatorId(nextNonZeroRandom()) : 0L;
        mCb.onAuthenticatorIdInvalidated(newId);
    }

    @Override
    public void resetLockout(HardwareAuthToken hat) throws RemoteException {
        mCb.onLockoutCleared();
    }

    @Override
    public void onContextChanged(OperationContext context) {
        // No-op
    }

    @Override
    public void close() throws RemoteException {
        mClosed = true;
        mEngine.cancelAll();
        mCb.onSessionClosed();
    }

    @Override
    public int getInterfaceVersion() {
        return ISession.VERSION;
    }

    @Override
    public String getInterfaceHash() {
        return ISession.HASH;
    }

    private final class CancelSignalImpl extends ICancellationSignal.Stub {
        private final CameraFaceEngine.TaskHandle mHandle;

        CancelSignalImpl(CameraFaceEngine.TaskHandle handle) {
            mHandle = handle;
        }

        @Override
        public void cancel() throws RemoteException {
            Log.i(TAG, "CancellationSignal.cancel()");
            if (mEngine.cancel(mHandle)) {
                mCb.onError(Error.CANCELED, 0);
            }
        }

        @Override
        public int getInterfaceVersion() {
            return ICancellationSignal.VERSION;
        }

        @Override
        public String getInterfaceHash() {
            return ICancellationSignal.HASH;
        }
    }
}
