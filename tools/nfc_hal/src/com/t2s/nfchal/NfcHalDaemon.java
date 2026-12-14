package com.t2s.nfchal;

import android.os.HwBinder;
import android.os.HwBlob;
import android.os.HwParcel;
import android.os.Looper;
import android.os.Process;
import android.os.RemoteException;
import android.util.Log;

import java.util.ArrayList;
import java.util.Arrays;

/**
 * Minimal HIDL compat daemon for ColorOS 17 NfcNci on Samsung Galaxy S21+ (t2s / NXP SN100U):
 * - Registers vendor.oplus.hardware.nfc@1.0::IOplusNfc/default (returns chip version 2 = SN100)
 * - Registers vendor.nxp.hardware.nfc@1.1::INqNfc/default (safe no-op ioctl/property stubs)
 */
public final class NfcHalDaemon {
    private static final String TAG = "T2sNfcHal";

    private static final String HIDL_BASE       = "android.hidl.base@1.0::IBase";
    private static final String OPLUS_NFC_DESC  = "vendor.oplus.hardware.nfc@1.0::IOplusNfc";
    private static final String NQNFC_DESC_1_0  = "vendor.nxp.hardware.nfc@1.0::INqNfc";
    private static final String NQNFC_DESC_1_1  = "vendor.nxp.hardware.nfc@1.1::INqNfc";

    private static final int TX_INTERFACE_CHAIN      = 256067662;
    private static final int TX_DEBUG                = 256131655;
    private static final int TX_INTERFACE_DESCRIPTOR = 256136003;
    private static final int TX_GET_HASH_CHAIN       = 256398152;
    private static final int TX_SET_HAL_INSTR        = 256462420;
    private static final int TX_PING                 = 256921159;
    private static final int TX_GET_DEBUG_INFO       = 257049926;
    private static final int TX_NOTIFY_SYSPROPS      = 257120595;

    private static final byte[] IBASE_HASH = new byte[]{
        -20, 127, -41, -98, -48, 45, -6, -123,
        -68, 73, -108, 38, -83, -82, 62, -66,
        35, -17, 5, 36, -13, -51, 105, 87,
        19, -109, 36, -72, 59, 24, -54, 76
    };

    public static void main(String[] args) {
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
        Looper.prepareMainLooper();

        try {
            OplusNfcService oplusNfc = new OplusNfcService();
            oplusNfc.registerService("default");
            Log.i(TAG, "Registered " + OPLUS_NFC_DESC + "/default");

            NqNfcService nqNfc = new NqNfcService();
            nqNfc.registerService("default");
            Log.i(TAG, "Registered " + NQNFC_DESC_1_1 + "/default (uid="
                    + Process.myUid() + ", pid=" + Process.myPid() + ")");
        } catch (Throwable t) {
            Log.e(TAG, "Failed to register NFC HIDL compat services", t);
            System.exit(1);
            return;
        }

        AlsCoprSampler.startAsync();
        Looper.loop();
    }

    private static boolean handleBaseTransact(
            int code, HwParcel req, HwParcel reply, String descriptor, ArrayList<String> chain) {
        switch (code) {
            case TX_INTERFACE_CHAIN: {
                req.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeStringVector(chain);
                reply.send();
                return true;
            }
            case TX_DEBUG: {
                req.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.send();
                return true;
            }
            case TX_INTERFACE_DESCRIPTOR: {
                req.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeString(descriptor);
                reply.send();
                return true;
            }
            case TX_GET_HASH_CHAIN: {
                req.enforceInterface(HIDL_BASE);
                int n = chain.size();
                HwBlob outer = new HwBlob(16);
                HwBlob inner = new HwBlob(n * 32);
                for (int i = 0; i < n; i++) {
                    byte[] hash = (i == n - 1) ? IBASE_HASH : new byte[32];
                    long base = i * 32L;
                    for (int j = 0; j < 32; j++) {
                        inner.putInt8(base + j, hash[j]);
                    }
                }
                outer.putBlob(0L, inner);
                outer.putInt32(8L, n);
                outer.putInt8(12L, (byte) 0);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeBuffer(outer);
                reply.send();
                return true;
            }
            case TX_SET_HAL_INSTR:
            case TX_PING:
            case TX_NOTIFY_SYSPROPS: {
                req.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.send();
                return true;
            }
            case TX_GET_DEBUG_INFO: {
                req.enforceInterface(HIDL_BASE);
                HwBlob info = new HwBlob(24);
                info.putInt32(0L, Process.myPid());
                info.putInt64(8L, 0L);
                info.putInt32(16L, 0);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeBuffer(info);
                reply.send();
                return true;
            }
            default:
                return false;
        }
    }

    private static final class OplusNfcService extends HwBinder {
        private static final ArrayList<String> CHAIN = new ArrayList<>(
                Arrays.asList(OPLUS_NFC_DESC, HIDL_BASE));

        @Override
        public void onTransact(int code, HwParcel req, HwParcel reply, int flags) throws RemoteException {
            if (handleBaseTransact(code, req, reply, OPLUS_NFC_DESC, CHAIN)) {
                return;
            }
            switch (code) {
                case 1: { // initialize() -> int32_t
                    req.enforceInterface(OPLUS_NFC_DESC);
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeInt32(0);
                    reply.send();
                    return;
                }
                case 2: { // getChipVersion() -> int8_t (2 = NXP SN100U)
                    req.enforceInterface(OPLUS_NFC_DESC);
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeInt8((byte) 2);
                    reply.send();
                    return;
                }
                default:
                    Log.w(TAG, "Unhandled IOplusNfc code=" + code);
                    reply.writeStatus(-1);
                    reply.send();
            }
        }
    }

    private static final class NqNfcService extends HwBinder {
        private static final ArrayList<String> CHAIN = new ArrayList<>(
                Arrays.asList(NQNFC_DESC_1_1, NQNFC_DESC_1_0, HIDL_BASE));

        @Override
        public void onTransact(int code, HwParcel req, HwParcel reply, int flags) throws RemoteException {
            if (handleBaseTransact(code, req, reply, NQNFC_DESC_1_1, CHAIN)) {
                return;
            }
            switch (code) {
                case 1: { // ioctl(int64_t, vec<int8_t>) -> vec<int8_t>
                    req.enforceInterface(NQNFC_DESC_1_0);
                    req.readInt64();
                    req.readInt8Vector();
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeInt8Vector(new ArrayList<Byte>());
                    reply.send();
                    return;
                }
                case 4: { // getSystemProperty(string) -> string
                    req.enforceInterface(NQNFC_DESC_1_1);
                    req.readString();
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeString("");
                    reply.send();
                    return;
                }
                case 5: { // setSystemProperty(string, string) -> bool
                    req.enforceInterface(NQNFC_DESC_1_1);
                    req.readString();
                    req.readString();
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeBool(true);
                    reply.send();
                    return;
                }
                default:
                    Log.w(TAG, "Unhandled INqNfc code=" + code);
                    reply.writeStatus(-1);
                    reply.send();
            }
        }
    }
}
