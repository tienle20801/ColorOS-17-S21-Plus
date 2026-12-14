package android.hardware.biometrics.face.V1_0;

import android.os.HwBinder;
import android.os.RemoteException;
import java.util.ArrayList;

public interface IBiometricsFace {
    OptionalUint64 setCallback(IBiometricsFaceClientCallback clientCallback) throws RemoteException;
    int setActiveUser(int userId, String storePath) throws RemoteException;
    OptionalUint64 generateChallenge(int challengeTimeoutSec) throws RemoteException;
    int enroll(ArrayList<Byte> hat, int timeoutSec, ArrayList<Integer> disabledFeatures) throws RemoteException;
    int revokeChallenge() throws RemoteException;
    int setFeature(int feature, boolean enabled, ArrayList<Byte> hat, int faceId) throws RemoteException;
    OptionalBool getFeature(int feature, int faceId) throws RemoteException;
    OptionalUint64 getAuthenticatorId() throws RemoteException;
    int cancel() throws RemoteException;
    int enumerate() throws RemoteException;
    int remove(int faceId) throws RemoteException;
    int authenticate(long operationId) throws RemoteException;
    int userActivity() throws RemoteException;
    int resetLockout(ArrayList<Byte> hat) throws RemoteException;

    abstract class Stub extends HwBinder implements IBiometricsFace {
        public Stub() {}
        public void registerAsService(String serviceName) throws RemoteException {}
    }
}
