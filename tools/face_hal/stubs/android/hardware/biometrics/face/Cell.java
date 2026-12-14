package android.hardware.biometrics.face;

import android.os.Parcel;
import android.os.Parcelable;

public class Cell implements Parcelable {
    public int x;
    public int y;
    public int z;
    public static final Creator<Cell> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
