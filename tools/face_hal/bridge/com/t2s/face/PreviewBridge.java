package com.t2s.face;

import android.os.IBinder;
import android.os.Parcel;
import android.os.ServiceManager;
import android.view.Surface;

/**
 * Forwards the enrollment preview Surface from system_server FaceEnrollClient
 * to the HIDL t2s_face_hal daemon's "t2s.face.preview" binder service.
 */
public final class PreviewBridge {
    private PreviewBridge() {}

    public static void send(Surface surface) {
        if (surface == null) return;
        try {
            IBinder b = ServiceManager.getService("t2s.face.preview");
            if (b == null) return;
            Parcel data = Parcel.obtain();
            Parcel reply = Parcel.obtain();
            try {
                data.writeInt(1);
                surface.writeToParcel(data, 0);
                b.transact(1, data, reply, 0);
            } finally {
                reply.recycle();
                data.recycle();
            }
        } catch (Throwable ignored) {
        }
    }
}
