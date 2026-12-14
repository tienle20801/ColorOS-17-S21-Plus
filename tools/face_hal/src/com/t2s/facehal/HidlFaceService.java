package com.t2s.facehal;

import android.content.Context;
import android.hardware.biometrics.face.Error;
import android.hardware.biometrics.face.V1_0.IBiometricsFace;
import android.hardware.biometrics.face.V1_0.IBiometricsFaceClientCallback;
import android.hardware.biometrics.face.V1_0.OptionalBool;
import android.hardware.biometrics.face.V1_0.OptionalUint64;
import android.os.Binder;
import android.os.Parcel;
import android.os.RemoteException;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.util.Log;
import android.view.Surface;

import java.io.File;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.List;

/**
 * Implements HIDL android.hardware.biometrics.face@1.0::IBiometricsFace/default
 * backed by Front Camera ("1") Camera2 + FaceDetector + 32x32 intensity/Sobel matcher.
 */
public final class HidlFaceService extends IBiometricsFace.Stub {
    private static final String TAG = "T2sFaceHal";
    private static final String STORE_DIR = "/data/vendor_de/t2s_face";
    private static final long DEVICE_ID = 1L;
    private static final int FACE_ID = 0x10000001; // Distinguishes as Face in OplusFaceManager
    private static final int STATUS_OK = 0;

    private final CameraFaceEngine mEngine;
    private final SecureRandom mRng = new SecureRandom();

    private IBiometricsFaceClientCallback mCallback;
    private int mUserId = 0;
    private final FaceGalleryStore mStore;
    private CameraFaceEngine.TaskHandle mActiveTask = null;
    private volatile Surface mPendingPreviewSurface = null;

    public HidlFaceService(Context context) {
        mEngine = new CameraFaceEngine(context);
        mStore = new FaceGalleryStore(new File(STORE_DIR, "user_0.dat"));
        mStore.loadIfNeeded();
        registerPreviewBridge();
    }

    private void registerPreviewBridge() {
        try {
            ServiceManager.addService("t2s.face.preview", new Binder() {
                @Override
                protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
                    if (code == 1) {
                        try {
                            if (data.readInt() != 0) {
                                Surface incoming = Surface.CREATOR.createFromParcel(data);
                                Surface prev = mPendingPreviewSurface;
                                mPendingPreviewSurface = incoming;
                                if (prev != null && prev != incoming) {
                                    try { prev.release(); } catch (Throwable ignored) {}
                                }
                                Log.i(TAG, "Received preview Surface via t2s.face.preview: " + incoming);
                            }
                            if (reply != null) reply.writeNoException();
                        } catch (Throwable t) {
                            Log.w(TAG, "Failed to read preview Surface", t);
                        }
                        return true;
                    }
                    return false;
                }
            });
        } catch (Throwable t) {
            Log.w(TAG, "Failed to register t2s.face.preview", t);
        }
    }

    private long nextNonZeroRandom() {
        long v = 0;
        while (v == 0) v = mRng.nextLong() & 0x7FFFFFFFFFFFFFFFL;
        return v;
    }

    @Override
    public synchronized OptionalUint64 setCallback(IBiometricsFaceClientCallback clientCallback) {
        mCallback = clientCallback;
        OptionalUint64 res = new OptionalUint64();
        res.status = STATUS_OK;
        res.value = DEVICE_ID;
        Log.i(TAG, "HIDL setCallback registered");
        return res;
    }

    @Override
    public synchronized int setActiveUser(int userId, String storePath) {
        mUserId = userId;
        mStore.setStoreFile(new File(STORE_DIR, "user_" + userId + ".dat"));
        boolean loaded = mStore.loadIfNeeded();
        Log.i(TAG, "HIDL setActiveUser user=" + userId + " templates=" + mStore.getTemplateCount()
                + " core=" + mStore.getCoreCount() + " loaded=" + loaded);
        return STATUS_OK;
    }

    @Override
    public OptionalUint64 generateChallenge(int challengeTimeoutSec) {
        OptionalUint64 res = new OptionalUint64();
        res.status = STATUS_OK;
        res.value = nextNonZeroRandom();
        Log.d(TAG, "HIDL generateChallenge -> " + res.value);
        return res;
    }

    @Override
    public int revokeChallenge() {
        return STATUS_OK;
    }

    @Override
    public int enroll(ArrayList<Byte> hat, int timeoutSec, ArrayList<Integer> disabledFeatures) {
        final IBiometricsFaceClientCallback cb;
        final int userId;
        synchronized (this) {
            cb = mCallback;
            userId = mUserId;
        }
        final Surface previewSurface = mPendingPreviewSurface;
        mPendingPreviewSurface = null;
        Log.i(TAG, "HIDL enroll user=" + userId + " timeout=" + timeoutSec + " preview=" + (previewSurface != null));
        mActiveTask = mEngine.startEnroll(previewSurface, new CameraFaceEngine.EnrollListener() {
            @Override
            public void onAcquire(byte aidlAcquired) {
                if (cb == null) return;
                int hidlAcq = Math.max(0, aidlAcquired - 1);
                try { cb.onAcquired(DEVICE_ID, userId, hidlAcq, 0); } catch (RemoteException ignored) {}
            }

            @Override
            public void onProgress(int remaining) {
                if (cb == null) return;
                try {
                    Log.i(TAG, "HIDL onEnrollResult id=" + FACE_ID + " rem=" + remaining);
                    cb.onEnrollResult(DEVICE_ID, FACE_ID, userId, remaining);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onComplete(List<FaceGalleryStore.Entry> coreEntries) {
                long newAuthId = nextNonZeroRandom();
                mStore.saveEnrollment(coreEntries, newAuthId, mStore.isRequireAttention());
                if (cb != null) {
                    try {
                        Log.i(TAG, "HIDL onEnrollResult COMPLETE id=" + FACE_ID + " core=" + coreEntries.size());
                        cb.onEnrollResult(DEVICE_ID, FACE_ID, userId, 0);
                    } catch (RemoteException ignored) {}
                }
            }

            @Override
            public void onError(byte err) {
                if (cb == null) return;
                try { cb.onError(DEVICE_ID, userId, err, 0); } catch (RemoteException ignored) {}
            }
        });
        return STATUS_OK;
    }

    @Override
    public int authenticate(final long operationId) {
        final IBiometricsFaceClientCallback cb;
        final int userId;
        final long authId;
        synchronized (this) {
            cb = mCallback;
            userId = mUserId;
            authId = mStore.getAuthenticatorId();
        }
        if (!mStore.hasTemplates()) {
            Log.w(TAG, "HIDL authenticate with no enrolled face");
            if (cb != null) {
                try { cb.onError(DEVICE_ID, userId, Error.UNABLE_TO_PROCESS, 0); } catch (RemoteException ignored) {}
            }
            return STATUS_OK;
        }
        Log.i(TAG, "HIDL authenticate user=" + userId + " opId=" + operationId
                + " total=" + mStore.getTemplateCount() + " core=" + mStore.getCoreCount());
        mActiveTask = mEngine.startAuth(mStore, new CameraFaceEngine.AuthListener() {
            @Override
            public void onAcquire(byte aidlAcquired) {
                if (cb == null) return;
                int hidlAcq = Math.max(0, aidlAcquired - 1);
                try { cb.onAcquired(DEVICE_ID, userId, hidlAcq, 0); } catch (RemoteException ignored) {}
            }

            @Override
            public void onSuccess(float score) {
                if (cb == null) return;
                ArrayList<Byte> token = buildHatBytes(operationId, authId);
                try {
                    Log.i(TAG, "HIDL onAuthenticated SUCCESS score=" + score + " id=" + FACE_ID);
                    cb.onAuthenticated(DEVICE_ID, FACE_ID, userId, token);
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onFailed() {
                if (cb == null) return;
                try {
                    Log.i(TAG, "HIDL onAuthenticated FAILED (0)");
                    cb.onAuthenticated(DEVICE_ID, 0, userId, new ArrayList<>());
                } catch (RemoteException ignored) {}
            }

            @Override
            public void onError(byte err) {
                if (cb == null) return;
                try { cb.onError(DEVICE_ID, userId, err, 0); } catch (RemoteException ignored) {}
            }
        });
        return STATUS_OK;
    }

    private static ArrayList<Byte> buildHatBytes(long challenge, long authId) {
        byte[] raw = new byte[69];
        raw[0] = 0; // version
        putLongLE(raw, 1, challenge);
        putLongLE(raw, 9, 0L); // userId
        putLongLE(raw, 17, authId);
        putIntBE(raw, 25, 4); // HW_AUTH_FACE = 4 (network byte order per hw_auth_token_t)
        putLongBE(raw, 29, SystemClock.elapsedRealtime());
        ArrayList<Byte> out = new ArrayList<>(69);
        for (byte b : raw) out.add(b);
        return out;
    }

    private static void putLongLE(byte[] dst, int off, long v) {
        for (int i = 0; i < 8; i++) dst[off + i] = (byte) ((v >>> (i * 8)) & 0xFF);
    }

    private static void putLongBE(byte[] dst, int off, long v) {
        for (int i = 0; i < 8; i++) dst[off + i] = (byte) ((v >>> (56 - i * 8)) & 0xFF);
    }

    private static void putIntBE(byte[] dst, int off, int v) {
        dst[off] = (byte) ((v >>> 24) & 0xFF);
        dst[off + 1] = (byte) ((v >>> 16) & 0xFF);
        dst[off + 2] = (byte) ((v >>> 8) & 0xFF);
        dst[off + 3] = (byte) (v & 0xFF);
    }

    @Override
    public int cancel() {
        Log.i(TAG, "HIDL cancel()");
        final CameraFaceEngine.TaskHandle t;
        final IBiometricsFaceClientCallback cb;
        final int userId;
        synchronized (this) {
            t = mActiveTask;
            mActiveTask = null;
            cb = mCallback;
            userId = mUserId;
        }
        boolean sendCanceled = (t != null) && mEngine.cancel(t);
        if (t == null) {
            mEngine.cancelAll();
        }
        if (sendCanceled && cb != null) {
            try { cb.onError(DEVICE_ID, userId, Error.CANCELED, 0); } catch (RemoteException ignored) {}
        }
        return STATUS_OK;
    }

    @Override
    public synchronized int enumerate() {
        ArrayList<Integer> ids = new ArrayList<>();
        if (mStore.hasTemplates()) ids.add(FACE_ID);
        Log.i(TAG, "HIDL enumerate count=" + ids.size());
        if (mCallback != null) {
            try { mCallback.onEnumerate(DEVICE_ID, ids, mUserId); } catch (RemoteException ignored) {}
        }
        return STATUS_OK;
    }

    @Override
    public synchronized int remove(int faceId) {
        Log.i(TAG, "HIDL remove(" + faceId + ")");
        ArrayList<Integer> removed = new ArrayList<>();
        if (mStore.hasTemplates() && (faceId == 0 || faceId == FACE_ID)) {
            removed.add(FACE_ID);
            mStore.delete();
        }
        if (mCallback != null) {
            try { mCallback.onRemoved(DEVICE_ID, removed, mUserId); } catch (RemoteException ignored) {}
        }
        return STATUS_OK;
    }

    @Override
    public synchronized int setFeature(int feature, boolean enabled, ArrayList<Byte> hat, int faceId) {
        if (feature == 1) { // REQUIRE_ATTENTION in HIDL Feature::REQUIRE_ATTENTION = 1
            mStore.setRequireAttention(enabled);
        }
        return STATUS_OK;
    }

    @Override
    public synchronized OptionalBool getFeature(int feature, int faceId) {
        OptionalBool res = new OptionalBool();
        res.status = STATUS_OK;
        res.value = (feature == 1) ? mStore.isRequireAttention() : false;
        return res;
    }

    @Override
    public synchronized OptionalUint64 getAuthenticatorId() {
        OptionalUint64 res = new OptionalUint64();
        res.status = STATUS_OK;
        res.value = mStore.getAuthenticatorId();
        return res;
    }

    @Override
    public int userActivity() {
        return STATUS_OK;
    }

    @Override
    public synchronized int resetLockout(ArrayList<Byte> hat) {
        Log.i(TAG, "HIDL resetLockout()");
        if (mCallback != null) {
            try {
                mCallback.onLockoutChanged(0L);
            } catch (RemoteException ignored) {}
        }
        return STATUS_OK;
    }
}
