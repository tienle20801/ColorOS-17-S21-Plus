package android.hardware.biometrics.face.V1_0;

import android.os.RemoteException;
import java.util.ArrayList;

public interface IBiometricsFaceClientCallback {
    void onEnrollResult(long deviceId, int faceId, int userId, int remaining) throws RemoteException;
    void onAuthenticated(long deviceId, int faceId, int userId, ArrayList<Byte> token) throws RemoteException;
    void onAcquired(long deviceId, int userId, int acquiredInfo, int vendorCode) throws RemoteException;
    void onError(long deviceId, int userId, int error, int vendorCode) throws RemoteException;
    void onRemoved(long deviceId, ArrayList<Integer> removed, int userId) throws RemoteException;
    void onEnumerate(long deviceId, ArrayList<Integer> faceIds, int userId) throws RemoteException;
    void onLockoutChanged(long duration) throws RemoteException;
}
