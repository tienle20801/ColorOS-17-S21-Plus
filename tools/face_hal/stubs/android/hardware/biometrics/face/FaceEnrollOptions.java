package android.hardware.biometrics.face;

import android.hardware.biometrics.common.OperationContext;
import android.hardware.common.NativeHandle;
import android.hardware.keymaster.HardwareAuthToken;
import android.os.Parcel;
import android.os.Parcelable;
import android.view.Surface;

public class FaceEnrollOptions implements Parcelable {
    public HardwareAuthToken hardwareAuthToken;
    public byte enrollmentType;
    public byte[] features;
    public NativeHandle nativeHandlePreview;
    public Surface surfacePreview;
    public OperationContext context;
    public static final Creator<FaceEnrollOptions> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
