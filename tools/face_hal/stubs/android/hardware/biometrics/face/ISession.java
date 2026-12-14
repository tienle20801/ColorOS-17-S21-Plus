package android.hardware.biometrics.face;

import android.hardware.biometrics.common.ICancellationSignal;
import android.hardware.biometrics.common.OperationContext;
import android.hardware.common.NativeHandle;
import android.hardware.keymaster.HardwareAuthToken;
import android.os.Binder;
import android.os.IBinder;
import android.os.IInterface;
import android.os.RemoteException;

public interface ISession extends IInterface {
    int VERSION = 4;
    String HASH = "c43fbb9be4a662cc9ace640dba21cccdb84c6c21";

    void generateChallenge() throws RemoteException;
    void revokeChallenge(long challenge) throws RemoteException;
    EnrollmentStageConfig[] getEnrollmentConfig(byte enrollmentType) throws RemoteException;
    ICancellationSignal enroll(HardwareAuthToken hat, byte type, byte[] features, NativeHandle previewSurface) throws RemoteException;
    ICancellationSignal authenticate(long operationId) throws RemoteException;
    ICancellationSignal detectInteraction() throws RemoteException;
    void enumerateEnrollments() throws RemoteException;
    void removeEnrollments(int[] enrollmentIds) throws RemoteException;
    void getFeatures() throws RemoteException;
    void setFeature(HardwareAuthToken hat, byte feature, boolean enabled) throws RemoteException;
    void getAuthenticatorId() throws RemoteException;
    void invalidateAuthenticatorId() throws RemoteException;
    void resetLockout(HardwareAuthToken hat) throws RemoteException;
    void close() throws RemoteException;
    ICancellationSignal authenticateWithContext(long operationId, OperationContext context) throws RemoteException;
    ICancellationSignal enrollWithContext(HardwareAuthToken hat, byte type, byte[] features, NativeHandle previewSurface, OperationContext context) throws RemoteException;
    ICancellationSignal detectInteractionWithContext(OperationContext context) throws RemoteException;
    void onContextChanged(OperationContext context) throws RemoteException;
    ICancellationSignal enrollWithOptions(FaceEnrollOptions options) throws RemoteException;
    int getInterfaceVersion() throws RemoteException;
    String getInterfaceHash() throws RemoteException;

    abstract class Stub extends Binder implements ISession {
        public Stub() {}
        @Override
        public IBinder asBinder() { return this; }
    }
}
