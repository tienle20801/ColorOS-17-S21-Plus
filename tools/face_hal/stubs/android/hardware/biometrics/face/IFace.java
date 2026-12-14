package android.hardware.biometrics.face;

import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.RemoteException;

public interface IFace extends IInterface {
    String DESCRIPTOR = "android.hardware.biometrics.face.IFace";
    int VERSION = 4;
    String HASH = "c43fbb9be4a662cc9ace640dba21cccdb84c6c21";

    SensorProps[] getSensorProps() throws RemoteException;
    ISession createSession(int sensorId, int userId, ISessionCallback cb) throws RemoteException;
    int getInterfaceVersion() throws RemoteException;
    String getInterfaceHash() throws RemoteException;

    abstract class Stub extends Binder implements IFace {
        public Stub() {}
        @Override
        public IBinder asBinder() { return this; }
    }
}
