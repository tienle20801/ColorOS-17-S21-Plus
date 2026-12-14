package android.hardware.biometrics.face;

public @interface EnrollmentStage {
    byte UNKNOWN = 0;
    byte FIRST_FRAME_RECEIVED = 1;
    byte WAITING_FOR_CENTERING = 2;
    byte HOLD_STILL_IN_CENTER = 3;
    byte ENROLLING_MOVEMENT_1 = 4;
    byte ENROLLING_MOVEMENT_2 = 5;
    byte ENROLLMENT_FINISHED = 6;
}
