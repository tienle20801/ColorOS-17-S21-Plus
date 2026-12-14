package android.hardware.keymaster;

import android.os.Parcel;
import android.os.Parcelable;

public class HardwareAuthToken implements Parcelable {
    public long challenge;
    public long userId;
    public long authenticatorId;
    public int authenticatorType;
    public Timestamp timestamp;
    public byte[] mac;
    public static final Creator<HardwareAuthToken> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
