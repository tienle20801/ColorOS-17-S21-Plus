package com.aiunit.aon;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Bundle;
import android.os.IBinder;
import android.os.RemoteException;
import android.util.Log;
import android.view.Surface;

import com.aiunit.aon.utils.IAONEventListener;
import com.aiunit.aon.utils.IAONService;

import java.util.Iterator;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Bound + Foreground AON service implementing com.aiunit.aon.utils.IAONService
 * for ColorOS OplusGestureUI Air Gesture support on Galaxy S21+ (t2s).
 */
public class AONService extends Service implements CameraAonEngine.EventSink {
    private static final String TAG = "T2sAonService";
    private static final String CHANNEL_ID = "t2s_aon_channel";
    private static final int NOTIF_ID = 1001;

    private CameraAonEngine mEngine;
    private final Set<Integer> mStartedEngines = ConcurrentHashMap.newKeySet();
    private final ConcurrentHashMap<Integer, Set<IAONEventListener>> mListeners = new ConcurrentHashMap<>();

    private final IAONService.Stub mBinder = new IAONService.Stub() {
        @Override
        public String getServerState() {
            return mStartedEngines.isEmpty() ? "IDLE" : "RUNNING";
        }

        @Override
        public String getVersionInfo() {
            return "t2s-aon-1.0.0";
        }

        @Override
        public int start(int aonType) {
            Log.i(TAG, "start engine=" + aonType);
            mStartedEngines.add(aonType);
            ensureCameraState();
            return 0;
        }

        @Override
        public int stop(int aonType) {
            Log.i(TAG, "stop engine=" + aonType);
            mStartedEngines.remove(aonType);
            ensureCameraState();
            return 0;
        }

        @Override
        public int registerListener(IAONEventListener listener, int aonType) {
            if (listener == null) return -1;
            Log.i(TAG, "registerListener engine=" + aonType);
            Set<IAONEventListener> set = mListeners.computeIfAbsent(aonType, k -> ConcurrentHashMap.newKeySet());
            set.add(listener);
            mStartedEngines.add(aonType);
            try {
                listener.asBinder().linkToDeath(() -> {
                    set.remove(listener);
                    if (set.isEmpty()) {
                        mStartedEngines.remove(aonType);
                        ensureCameraState();
                    }
                }, 0);
            } catch (RemoteException ignored) {}
            ensureCameraState();
            return 0;
        }

        @Override
        public int unRegisterListener(IAONEventListener listener, int aonType) {
            Log.i(TAG, "unRegisterListener engine=" + aonType);
            Set<IAONEventListener> set = mListeners.get(aonType);
            if (set != null && listener != null) {
                IBinder target = listener.asBinder();
                Iterator<IAONEventListener> it = set.iterator();
                while (it.hasNext()) {
                    if (it.next().asBinder() == target) {
                        it.remove();
                    }
                }
                if (set.isEmpty()) {
                    mStartedEngines.remove(aonType);
                }
            } else {
                mStartedEngines.remove(aonType);
            }
            ensureCameraState();
            return 0;
        }

        @Override
        public int setGestureCourseState(int state) {
            if (mEngine != null) mEngine.setCourseState(state);
            return 0;
        }

        @Override
        public int getEnrolledFaceCount(int userId, String packageName) {
            return 0;
        }

        @Override
        public int enroll(int userId, String packageName, Surface previewSurface) {
            return -1;
        }

        @Override
        public int remove(int userId, String packageName) {
            return 0;
        }

        @Override
        public int notifyAON(int type, Bundle data) {
            Log.d(TAG, "notifyAON type=" + type);
            return 0;
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        Log.i(TAG, "onCreate");
        mEngine = new CameraAonEngine(this, this);
        promoteForegroundIfNeeded();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        promoteForegroundIfNeeded();
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        Log.i(TAG, "onBind intent=" + intent);
        return mBinder;
    }

    @Override
    public void onDestroy() {
        Log.i(TAG, "onDestroy");
        if (mEngine != null) {
            mEngine.stopCamera();
        }
        mStartedEngines.clear();
        mListeners.clear();
        super.onDestroy();
    }

    private void promoteForegroundIfNeeded() {
        try {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null) {
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL_ID, "Air Gestures", NotificationManager.IMPORTANCE_MIN);
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
            Notification n = new Notification.Builder(this, CHANNEL_ID)
                    .setContentTitle("Air Gestures active")
                    .setSmallIcon(android.R.drawable.ic_menu_camera)
                    .setOngoing(true)
                    .build();
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA);
        } catch (Throwable t) {
            Log.w(TAG, "startForeground skipped: " + t.getMessage());
        }
    }

    private void ensureCameraState() {
        if (mEngine == null) return;
        boolean needCamera = false;
        for (Integer engine : mStartedEngines) {
            Set<IAONEventListener> set = mListeners.get(engine);
            if (set != null && !set.isEmpty()) {
                needCamera = true;
                break;
            }
        }
        if (needCamera) {
            mEngine.startCamera();
        } else {
            mEngine.stopCamera();
        }
    }

    @Override
    public void onEngineEvent(int engineType, int eventId) {
        Set<IAONEventListener> set = mListeners.get(engineType);
        if (set == null || set.isEmpty()) return;
        for (IAONEventListener listener : set) {
            try {
                listener.onEvent(engineType, eventId);
            } catch (RemoteException e) {
                set.remove(listener);
            }
        }
    }
}
