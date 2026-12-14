package com.aiunit.aon.utils;

import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Parcel;
import android.os.RemoteException;
import com.aiunit.aon.utils.core.FaceInfo;

public interface IAONEventListener extends IInterface {
    String DESCRIPTOR = "com.aiunit.aon.utils.IAONEventListener";

    void onEvent(int engineType, int eventId) throws RemoteException;
    void onEventParam(int engineType, int eventId, FaceInfo faceInfo) throws RemoteException;

    abstract class Stub extends Binder implements IAONEventListener {
        static final int TRANSACTION_onEvent = 1;
        static final int TRANSACTION_onEventParam = 2;

        public static IAONEventListener asInterface(IBinder obj) {
            if (obj == null) return null;
            IInterface iin = obj.queryLocalInterface(DESCRIPTOR);
            if (iin instanceof IAONEventListener) return (IAONEventListener) iin;
            return new Proxy(obj);
        }

        @Override
        public IBinder asBinder() { return this; }

        private static final class Proxy implements IAONEventListener {
            private final IBinder mRemote;
            Proxy(IBinder remote) { mRemote = remote; }

            @Override
            public IBinder asBinder() { return mRemote; }

            @Override
            public void onEvent(int engineType, int eventId) throws RemoteException {
                Parcel data = Parcel.obtain();
                Parcel reply = Parcel.obtain();
                try {
                    data.writeInterfaceToken(DESCRIPTOR);
                    data.writeInt(engineType);
                    data.writeInt(eventId);
                    mRemote.transact(TRANSACTION_onEvent, data, reply, 0);
                    reply.readException();
                } finally {
                    reply.recycle();
                    data.recycle();
                }
            }

            @Override
            public void onEventParam(int engineType, int eventId, FaceInfo faceInfo) throws RemoteException {
                Parcel data = Parcel.obtain();
                Parcel reply = Parcel.obtain();
                try {
                    data.writeInterfaceToken(DESCRIPTOR);
                    data.writeInt(engineType);
                    data.writeInt(eventId);
                    if (faceInfo != null) {
                        data.writeInt(1);
                        faceInfo.writeToParcel(data, 0);
                    } else {
                        data.writeInt(0);
                    }
                    mRemote.transact(TRANSACTION_onEventParam, data, reply, 0);
                    reply.readException();
                } finally {
                    reply.recycle();
                    data.recycle();
                }
            }
        }
    }
}
