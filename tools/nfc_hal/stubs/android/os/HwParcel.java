package android.os;

import java.util.ArrayList;

public class HwParcel {
    public static final int STATUS_SUCCESS = 0;

    public final void writeInterfaceToken(String interfaceName) {}
    public final void enforceInterface(String interfaceName) {}
    public final void writeStatus(int status) {}
    public final void verifySuccess() {}
    public final void releaseTemporaryStorage() {}
    public final void release() {}
    public final void send() {}

    public final void writeBool(boolean val) {}
    public final void writeInt8(byte val) {}
    public final void writeInt32(int val) {}
    public final void writeInt64(long val) {}
    public final void writeString(String val) {}
    public final void writeInt8Vector(ArrayList<Byte> val) {}
    public final void writeStringVector(ArrayList<String> val) {}
    public final void writeStrongBinder(IHwBinder binder) {}
    public final void writeBuffer(HwBlob blob) {}

    public final byte readInt8() { return 0; }
    public final int readInt32() { return 0; }
    public final long readInt64() { return 0L; }
    public final String readString() { return ""; }
    public final ArrayList<Byte> readInt8Vector() { return new ArrayList<>(); }
    public final IHwBinder readStrongBinder() { return null; }
    public final HwBlob readBuffer(long expectedSize) { return new HwBlob(0); }
    public final HwBlob readEmbeddedBuffer(long expectedSize, long parentHandle, long offset, boolean nullable) {
        return new HwBlob(0);
    }
    public final NativeHandle readEmbeddedNativeHandle(long parentHandle, long offset) {
        return null;
    }
}
