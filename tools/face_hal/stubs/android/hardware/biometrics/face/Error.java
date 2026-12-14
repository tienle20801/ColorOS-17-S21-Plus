package android.hardware.biometrics.face;

public @interface Error {
    byte UNKNOWN = 0;
    byte HW_UNAVAILABLE = 1;
    byte UNABLE_TO_PROCESS = 2;
    byte TIMEOUT = 3;
    byte NO_SPACE = 4;
    byte CANCELED = 5;
    byte UNABLE_TO_REMOVE = 6;
    byte VENDOR = 7;
    byte REENROLL_REQUIRED = 8;
}
