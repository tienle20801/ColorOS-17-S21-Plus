package android.os;

public class HwBlob {
    public HwBlob(int size) {}
    public final void putInt8(long offset, byte val) {}
    public final void putInt32(long offset, int val) {}
    public final void putInt64(long offset, long val) {}
    public final void putBlob(long offset, HwBlob blob) {}
    public final void putString(long offset, String val) {}
    public final long handle() { return 0L; }
    public static HwBlob wrapArray(byte[] array) { return new HwBlob(0); }
}
