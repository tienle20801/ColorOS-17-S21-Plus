package com.aiunit.aon.utils.core;

import android.os.Bundle;
import android.os.Parcel;
import android.os.Parcelable;

/**
 * Parcel-compatible FaceInfo matching OplusGestureUI / com.aiunit.aon wire layout.
 */
public class FaceInfo implements Parcelable {
    public int mWidth;
    public int mHeight;
    public float mYaw;
    public float mPitch;
    public float mRoll;
    public Bundle mExtra;

    public FaceInfo() {}

    protected FaceInfo(Parcel in) {
        mWidth = in.readInt();
        mHeight = in.readInt();
        mYaw = in.readFloat();
        mPitch = in.readFloat();
        mRoll = in.readFloat();
        mExtra = in.readBundle(getClass().getClassLoader());
    }

    public static final Creator<FaceInfo> CREATOR = new Creator<FaceInfo>() {
        @Override
        public FaceInfo createFromParcel(Parcel in) { return new FaceInfo(in); }
        @Override
        public FaceInfo[] newArray(int size) { return new FaceInfo[size]; }
    };

    @Override
    public int describeContents() { return 0; }

    @Override
    public void writeToParcel(Parcel dest, int flags) {
        dest.writeInt(mWidth);
        dest.writeInt(mHeight);
        dest.writeFloat(mYaw);
        dest.writeFloat(mPitch);
        dest.writeFloat(mRoll);
        dest.writeBundle(mExtra);
    }
}
