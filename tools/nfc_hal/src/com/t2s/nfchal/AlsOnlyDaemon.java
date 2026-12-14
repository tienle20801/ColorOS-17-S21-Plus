package com.t2s.nfchal;

import android.os.Looper;
import android.os.Process;
import android.util.Log;

/**
 * Standalone ALS Soft-COPR daemon entrypoint when NFC background services are disabled.
 * Keeps AlsCoprSampler running without registering any NFC HIDL services.
 */
public final class AlsOnlyDaemon {
    private static final String TAG = "T2sAlsCopr";

    public static void main(String[] args) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
        Looper.prepareMainLooper();
        Log.i(TAG, "Starting ALS-only Soft-COPR daemon (NFC disabled, pid=" + Process.myPid() + ")");
        AlsCoprSampler.startAsync();
        AdaptiveRefreshController.startAsync();
        Looper.loop();
    }
}
