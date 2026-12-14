package android.hardware.biometrics.common;

import android.os.Parcel;
import android.os.Parcelable;

public class ComponentInfo implements Parcelable {
    public String componentId;
    public String hardwareVersion;
    public String firmwareVersion;
    public String serialNumber;
    public String softwareVersion;
    public static final Creator<ComponentInfo> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
