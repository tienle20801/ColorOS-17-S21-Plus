package android.hardware.biometrics.face;

import android.os.Parcel;
import android.os.Parcelable;

public class BaseFrame implements Parcelable {
    public byte acquiredInfo;
    public int vendorCode;
    public float pan;
    public float tilt;
    public float distance;
    public boolean isCancellable;
    public static final Creator<BaseFrame> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
