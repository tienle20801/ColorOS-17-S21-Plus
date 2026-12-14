package android.hardware.biometrics.face;

import android.os.Parcel;
import android.os.Parcelable;

public class EnrollmentFrame implements Parcelable {
    public Cell cell;
    public byte stage;
    public BaseFrame data;
    public static final Creator<EnrollmentFrame> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
