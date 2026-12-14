package android.hardware.biometrics.common;

import android.os.Parcel;
import android.os.Parcelable;

public class CommonProps implements Parcelable {
    public int sensorId;
    public byte sensorStrength;
    public int maxEnrollmentsPerUser;
    public ComponentInfo[] componentInfo;
    public static final Creator<CommonProps> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
