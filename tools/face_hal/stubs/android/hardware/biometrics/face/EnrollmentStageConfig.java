package android.hardware.biometrics.face;

import android.os.Parcel;
import android.os.Parcelable;
import java.util.List;

public class EnrollmentStageConfig implements Parcelable {
    public byte stage;
    public List<Cell> cells;
    public static final Creator<EnrollmentStageConfig> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
