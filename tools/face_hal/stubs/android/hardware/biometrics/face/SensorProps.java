package android.hardware.biometrics.face;

import android.hardware.biometrics.common.CommonProps;
import android.os.Parcel;
import android.os.Parcelable;

public class SensorProps implements Parcelable {
    public CommonProps commonProps;
    public byte sensorType;
    public boolean halControlsPreview;
    public int previewDisplayId;
    public int enrollPreviewWidth;
    public int enrollPreviewHeight;
    public float enrollTranslationX;
    public float enrollTranslationY;
    public float enrollPreviewScale;
    public boolean supportsDetectInteraction;
    public static final Creator<SensorProps> CREATOR = null;
    public int describeContents() { return 0; }
    public void writeToParcel(Parcel out, int flags) {}
}
