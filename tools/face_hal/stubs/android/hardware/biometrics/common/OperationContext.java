package android.hardware.biometrics.common;

import android.os.Parcel;
import android.os.Parcelable;

public class OperationContext implements Parcelable {
    public int id;
    public boolean isAod;
    public boolean isCrypto;
    public int displayState;
    public int foldState;
    public static final Creator<OperationContext> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
