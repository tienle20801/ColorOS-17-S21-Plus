package com.t2s.facehal;

import android.content.Context;
import android.hardware.biometrics.common.CommonProps;
import android.hardware.biometrics.common.ComponentInfo;
import android.hardware.biometrics.common.SensorStrength;
import android.hardware.biometrics.face.FaceSensorType;
import android.hardware.biometrics.face.IFace;
import android.hardware.biometrics.face.ISession;
import android.hardware.biometrics.face.ISessionCallback;
import android.hardware.biometrics.face.SensorProps;
import android.os.RemoteException;
import android.util.Log;

/**
 * Implements android.hardware.biometrics.face.IFace (AIDL v4) for Galaxy S21+ Front Camera.
 */
public final class FaceServiceImpl extends IFace.Stub {
    private static final String TAG = "T2sFaceHal";
    private static final int SENSOR_ID = 1;

    private final Context mContext;
    private final CameraFaceEngine mEngine;

    public FaceServiceImpl(Context context) {
        mContext = context;
        mEngine = new CameraFaceEngine(context);
    }

    @Override
    public SensorProps[] getSensorProps() throws RemoteException {
        CommonProps common = new CommonProps();
        common.sensorId = SENSOR_ID;
        common.sensorStrength = SensorStrength.CONVENIENCE;
        common.maxEnrollmentsPerUser = 1;

        ComponentInfo camInfo = new ComponentInfo();
        camInfo.componentId = "t2s_front_rgb_camera";
        camInfo.hardwareVersion = "S5K3J1";
        camInfo.firmwareVersion = "1.0";
        camInfo.serialNumber = "t2s-face-01";
        camInfo.softwareVersion = "1.2.4";
        common.componentInfo = new ComponentInfo[]{ camInfo };

        SensorProps props = new SensorProps();
        props.commonProps = common;
        props.sensorType = FaceSensorType.RGB;
        props.halControlsPreview = true;
        props.previewDisplayId = 0;
        props.enrollPreviewWidth = 640;
        props.enrollPreviewHeight = 480;
        props.enrollTranslationX = 0.0f;
        props.enrollTranslationY = 0.0f;
        props.enrollPreviewScale = 1.0f;
        props.supportsDetectInteraction = false;

        Log.i(TAG, "getSensorProps -> sensorId=" + SENSOR_ID + " strength=CONVENIENCE halControlsPreview=true");
        return new SensorProps[]{ props };
    }

    @Override
    public ISession createSession(int sensorId, int userId, ISessionCallback cb) throws RemoteException {
        Log.i(TAG, "createSession sensorId=" + sensorId + " userId=" + userId);
        return new SessionImpl(sensorId, userId, cb, mEngine);
    }

    @Override
    public int getInterfaceVersion() {
        return IFace.VERSION;
    }

    @Override
    public String getInterfaceHash() {
        return IFace.HASH;
    }
}
