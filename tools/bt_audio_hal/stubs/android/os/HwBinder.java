package android.os;

public abstract class HwBinder implements IHwBinder {
    public static IHwBinder getService(String iface, String serviceName, boolean retry) throws RemoteException {
        return null;
    }
    public void registerService(String serviceName) throws RemoteException {}
    public abstract void onTransact(int code, HwParcel request, HwParcel reply, int flags) throws RemoteException;
    @Override
    public void transact(int code, HwParcel request, HwParcel reply, int flags) throws RemoteException {}
}
