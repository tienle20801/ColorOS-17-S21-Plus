package android.hardware.biometrics.face;

import android.hardware.keymaster.HardwareAuthToken;
import android.os.IInterface;
import android.os.RemoteException;

public interface ISessionCallback extends IInterface {
    void onChallengeGenerated(long challenge) throws RemoteException;
    void onChallengeRevoked(long challenge) throws RemoteException;
    void onAuthenticationFrame(AuthenticationFrame frame) throws RemoteException;
    void onEnrollmentFrame(EnrollmentFrame frame) throws RemoteException;
    void onError(byte error, int vendorCode) throws RemoteException;
    void onEnrollmentProgress(int enrollmentId, int remaining) throws RemoteException;
    void onAuthenticationSucceeded(int enrollmentId, HardwareAuthToken hat) throws RemoteException;
    void onAuthenticationFailed() throws RemoteException;
    void onLockoutTimed(long durationMillis) throws RemoteException;
    void onLockoutPermanent() throws RemoteException;
    void onLockoutCleared() throws RemoteException;
    void onInteractionDetected() throws RemoteException;
    void onEnrollmentsEnumerated(int[] enrollmentIds) throws RemoteException;
    void onFeaturesRetrieved(byte[] features) throws RemoteException;
    void onFeatureSet(byte feature) throws RemoteException;
    void onEnrollmentsRemoved(int[] enrollmentIds) throws RemoteException;
    void onAuthenticatorIdRetrieved(long authenticatorId) throws RemoteException;
    void onAuthenticatorIdInvalidated(long newAuthenticatorId) throws RemoteException;
    void onSessionClosed() throws RemoteException;
    int getInterfaceVersion() throws RemoteException;
    String getInterfaceHash() throws RemoteException;
}
