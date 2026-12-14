package com.t2s.facehal;

import android.app.ActivityThread;
import android.content.Context;
import android.os.Looper;
import android.os.Process;
import android.os.ServiceManager;
import android.util.Log;

/**
 * Entry point for the standalone Face HAL daemon under app_process.
 * Defaults to HIDL android.hardware.biometrics.face@1.0::IBiometricsFace/default
 * (already declared in stock vendor VINTF manifest), with optional --aidl mode.
 */
public final class FaceHalDaemon {
    private static final String TAG = "T2sFaceHal";
    private static final String AIDL_SERVICE_NAME = "android.hardware.biometrics.face.IFace/default";

    public static void main(String[] args) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_DISPLAY);
        Looper.prepareMainLooper();

        boolean useAidl = false;
        if (args != null) {
            for (String a : args) {
                if ("--aidl".equals(a)) useAidl = true;
            }
        }

        Context context = null;
        try {
            ActivityThread at = ActivityThread.systemMain();
            if (at != null) {
                context = at.getSystemContext();
            }
        } catch (Throwable t) {
            Log.e(TAG, "Failed to init ActivityThread.systemMain()", t);
        }

        if (context == null) {
            Log.e(TAG, "Null system context, aborting");
            System.exit(1);
            return;
        }

        try {
            if (useAidl) {
                FaceServiceImpl service = new FaceServiceImpl(context);
                ServiceManager.addService(AIDL_SERVICE_NAME, service.asBinder());
                Log.i(TAG, "Registered AIDL service: " + AIDL_SERVICE_NAME);
            } else {
                HidlFaceService hidl = new HidlFaceService(context);
                hidl.registerAsService("default");
                Log.i(TAG, "Registered HIDL android.hardware.biometrics.face@1.0::IBiometricsFace/default (uid="
                        + Process.myUid() + ", pid=" + Process.myPid() + ")");
            }
        } catch (Throwable t) {
            Log.e(TAG, "Failed to register Face HAL service", t);
            System.exit(2);
            return;
        }

        Looper.loop();
    }
}
