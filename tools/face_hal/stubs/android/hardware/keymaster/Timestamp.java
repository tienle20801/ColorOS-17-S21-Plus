package android.hardware.keymaster;

import android.os.Parcel;
import android.os.Parcelable;

public class Timestamp implements Parcelable {
    public long milliSeconds;
    public static final Creator<Timestamp> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
