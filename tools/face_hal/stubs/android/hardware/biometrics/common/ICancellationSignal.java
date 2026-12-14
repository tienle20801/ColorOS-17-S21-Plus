package android.hardware.biometrics.common;

import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.RemoteException;

public interface ICancellationSignal extends IInterface {
    int VERSION = 4;
    String HASH = "8a6cd86630181a4df6f20056259ec200ffe39209";
    void cancel() throws RemoteException;
    int getInterfaceVersion() throws RemoteException;
    String getInterfaceHash() throws RemoteException;

    abstract class Stub extends Binder implements ICancellationSignal {
        public Stub() {}
        @Override
        public IBinder asBinder() { return this; }
    }
}
