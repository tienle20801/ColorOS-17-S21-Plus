package android.hardware.biometrics.face;

import android.os.Parcel;
import android.os.Parcelable;

public class AuthenticationFrame implements Parcelable {
    public BaseFrame data;
    public static final Creator<AuthenticationFrame> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
