package android.hardware.biometrics.face;

public @interface AcquiredInfo {
    byte UNKNOWN = 0;
    byte GOOD = 1;
    byte INSUFFICIENT = 2;
    byte TOO_BRIGHT = 3;
    byte TOO_DARK = 4;
    byte TOO_CLOSE = 5;
    byte TOO_FAR = 6;
    byte FACE_TOO_HIGH = 7;
    byte FACE_TOO_LOW = 8;
    byte FACE_TOO_RIGHT = 9;
    byte FACE_TOO_LEFT = 10;
    byte POOR_GAZE = 11;
    byte NOT_DETECTED = 12;
    byte TOO_MUCH_MOTION = 13;
    byte RECALIBRATE = 14;
    byte TOO_DIFFERENT = 15;
    byte TOO_SIMILAR = 16;
    byte PAN_TOO_EXTREME = 17;
    byte TILT_TOO_EXTREME = 18;
    byte ROLL_TOO_EXTREME = 19;
    byte FACE_OBSCURED = 20;
    byte START = 21;
    byte SENSOR_DIRTY = 22;
    byte VENDOR = 23;
    byte FIRST_FRAME_RECEIVED = 24;
    byte DARK_GLASSES_DETECTED = 25;
    byte MOUTH_COVERING_DETECTED = 26;
}
