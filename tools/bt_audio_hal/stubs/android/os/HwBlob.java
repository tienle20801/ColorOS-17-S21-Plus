package android.os;

public class HwBlob {
    public HwBlob(int size) {}
    public final long handle() { return 0L; }
    public final byte getInt8(long offset) { return 0; }
    public final int getInt32(long offset) { return 0; }
    public final long getInt64(long offset) { return 0L; }
    public final void putInt8(long offset, byte val) {}
    public final void putInt32(long offset, int val) {}
    public final void putInt64(long offset, long val) {}
    public final void putBlob(long offset, HwBlob blob) {}
    public final void putNativeHandle(long offset, NativeHandle val) {}
    public final void copyToInt8Array(long offset, byte[] data, int size) {}
    public final void putInt8Array(long offset, byte[] data) {}
    public static HwBlob wrapArray(byte[] array) { return new HwBlob(0); }
}
