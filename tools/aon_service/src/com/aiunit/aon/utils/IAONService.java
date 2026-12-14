package com.aiunit.aon.utils;

import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.IInterface;
import android.os.Parcel;
import android.os.RemoteException;
import android.view.Surface;

public interface IAONService extends IInterface {
    String DESCRIPTOR = "com.aiunit.aon.utils.IAONService";

    String getServerState() throws RemoteException;
    String getVersionInfo() throws RemoteException;
    int start(int engineType) throws RemoteException;
    int stop(int engineType) throws RemoteException;
    int registerListener(IAONEventListener listener, int engineType) throws RemoteException;
    int unRegisterListener(IAONEventListener listener, int engineType) throws RemoteException;
    int setGestureCourseState(int state) throws RemoteException;
    int getEnrolledFaceCount(int engineType, String pkg) throws RemoteException;
    int enroll(int engineType, String pkg, Surface surface) throws RemoteException;
    int remove(int engineType, String pkg) throws RemoteException;
    int notifyAON(int type, Bundle data) throws RemoteException;

    abstract class Stub extends Binder implements IAONService {
        static final int TRANSACTION_getServerState = 1;
        static final int TRANSACTION_getVersionInfo = 2;
        static final int TRANSACTION_start = 3;
        static final int TRANSACTION_stop = 4;
        static final int TRANSACTION_registerListener = 5;
        static final int TRANSACTION_unRegisterListener = 6;
        static final int TRANSACTION_setGestureCourseState = 7;
        static final int TRANSACTION_getEnrolledFaceCount = 8;
        static final int TRANSACTION_enroll = 9;
        static final int TRANSACTION_remove = 10;
        static final int TRANSACTION_notifyAON = 11;

        public Stub() {
            attachInterface(this, DESCRIPTOR);
        }

        @Override
        public IBinder asBinder() { return this; }

        @Override
        protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
            if (code == INTERFACE_TRANSACTION) {
                reply.writeString(DESCRIPTOR);
                return true;
            }
            switch (code) {
                case TRANSACTION_getServerState: {
                    data.enforceInterface(DESCRIPTOR);
                    String res = getServerState();
                    reply.writeNoException();
                    reply.writeString(res);
                    return true;
                }
                case TRANSACTION_getVersionInfo: {
                    data.enforceInterface(DESCRIPTOR);
                    String res = getVersionInfo();
                    reply.writeNoException();
                    reply.writeString(res);
                    return true;
                }
                case TRANSACTION_start: {
                    data.enforceInterface(DESCRIPTOR);
                    int engine = data.readInt();
                    int res = start(engine);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_stop: {
                    data.enforceInterface(DESCRIPTOR);
                    int engine = data.readInt();
                    int res = stop(engine);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_registerListener: {
                    data.enforceInterface(DESCRIPTOR);
                    IAONEventListener l = IAONEventListener.Stub.asInterface(data.readStrongBinder());
                    int engine = data.readInt();
                    int res = registerListener(l, engine);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_unRegisterListener: {
                    data.enforceInterface(DESCRIPTOR);
                    IAONEventListener l = IAONEventListener.Stub.asInterface(data.readStrongBinder());
                    int engine = data.readInt();
                    int res = unRegisterListener(l, engine);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_setGestureCourseState: {
                    data.enforceInterface(DESCRIPTOR);
                    int state = data.readInt();
                    int res = setGestureCourseState(state);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_getEnrolledFaceCount: {
                    data.enforceInterface(DESCRIPTOR);
                    int engine = data.readInt();
                    String pkg = data.readString();
                    int res = getEnrolledFaceCount(engine, pkg);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_enroll: {
                    data.enforceInterface(DESCRIPTOR);
                    int engine = data.readInt();
                    String pkg = data.readString();
                    Surface surf = (data.readInt() != 0) ? Surface.CREATOR.createFromParcel(data) : null;
                    int res = enroll(engine, pkg, surf);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_remove: {
                    data.enforceInterface(DESCRIPTOR);
                    int engine = data.readInt();
                    String pkg = data.readString();
                    int res = remove(engine, pkg);
                    reply.writeNoException();
                    reply.writeInt(res);
                    return true;
                }
                case TRANSACTION_notifyAON: {
                    data.enforceInterface(DESCRIPTOR);
                    int type = data.readInt();
                    Bundle bundle = (data.readInt() != 0) ? Bundle.CREATOR.createFromParcel(data) : null;
                    int res = notifyAON(type, bundle);
                    reply.writeNoException();
                    reply.writeInt(res);
                    if (bundle != null) {
                        reply.writeInt(1);
                        bundle.writeToParcel(reply, android.os.Parcelable.PARCELABLE_WRITE_RETURN_VALUE);
                    } else {
                        reply.writeInt(0);
                    }
                    return true;
                }
                default:
                    return super.onTransact(code, data, reply, flags);
            }
        }
    }
}
