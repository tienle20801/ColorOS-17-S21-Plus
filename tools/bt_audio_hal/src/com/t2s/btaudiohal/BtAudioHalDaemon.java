package com.t2s.btaudiohal;

import android.os.HwBinder;
import android.os.HwBlob;
import android.os.HwParcel;
import android.os.IHwBinder;
import android.os.Looper;
import android.os.NativeHandle;
import android.os.Process;
import android.os.RemoteException;
import android.util.Log;

import java.util.ArrayList;
import java.util.Arrays;

/**
 * Zero-copy HIDL Bluetooth Audio HAL bridge:
 * Exposes both vendor.mediatek.hardware.bluetooth.audio@2.1 and
 * android.hardware.bluetooth.audio@2.0 IBluetoothAudioProvidersFactory/default
 * backed by Samsung's vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvidersFactory/default.
 */
public final class BtAudioHalDaemon {
    private static final String TAG = "T2sBtAudioHal";

    private static final String HIDL_BASE     = "android.hidl.base@1.0::IBase";
    private static final String SEH_FACTORY   = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvidersFactory";
    private static final String SEH_PROVIDER  = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioProvider";
    private static final String SEH_PORT      = "vendor.samsung.hardware.bluetooth.audio@2.0::ISehBluetoothAudioPort";
    private static final String SEH_PORT_2_1  = "vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioPort";

    private static final String MTK_FACTORY   = "vendor.mediatek.hardware.bluetooth.audio@2.1::IBluetoothAudioProvidersFactory";
    private static final String MTK_PROVIDER  = "vendor.mediatek.hardware.bluetooth.audio@2.1::IBluetoothAudioProvider";
    private static final String MTK_PORT      = "vendor.mediatek.hardware.bluetooth.audio@2.1::IBluetoothAudioPort";

    private static final String AOSP_FACTORY  = "android.hardware.bluetooth.audio@2.0::IBluetoothAudioProvidersFactory";
    private static final String AOSP_PROVIDER = "android.hardware.bluetooth.audio@2.0::IBluetoothAudioProvider";
    private static final String AOSP_PORT     = "android.hardware.bluetooth.audio@2.0::IBluetoothAudioPort";

    private static final String QTI_FACTORY   = "vendor.qti.hardware.bluetooth_audio@2.0::IBluetoothAudioProvidersFactory";
    private static final String QTI_PROVIDER  = "vendor.qti.hardware.bluetooth_audio@2.0::IBluetoothAudioProvider";
    private static final String QTI_PORT      = "vendor.qti.hardware.bluetooth_audio@2.0::IBluetoothAudioPort";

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
        Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO);
        Looper.prepareMainLooper();

        IHwBinder sehFactory = null;
        for (int attempt = 1; attempt <= 60; attempt++) {
            try {
                sehFactory = HwBinder.getService(SEH_FACTORY, "default", false);
                if (sehFactory != null) {
                    break;
                }
            } catch (Throwable t) {
                if (attempt == 1 || attempt % 10 == 0) {
                    Log.w(TAG, "Waiting for " + SEH_FACTORY + " (attempt " + attempt + "): " + t.getMessage());
                }
            }
            try {
                Thread.sleep(500);
            } catch (InterruptedException ignored) {}
        }

        if (sehFactory == null) {
            Log.e(TAG, "Failed to find " + SEH_FACTORY + " after 30s, exiting");
            System.exit(1);
            return;
        }

        try {
            FactoryBridge mtkBridge = new FactoryBridge(sehFactory, MTK_FACTORY, MTK_PROVIDER, MTK_PORT);
            mtkBridge.registerService("default");
            Log.i(TAG, "Registered " + MTK_FACTORY + "/default -> " + SEH_FACTORY);

            FactoryBridge aospBridge = new FactoryBridge(sehFactory, AOSP_FACTORY, AOSP_PROVIDER, AOSP_PORT);
            aospBridge.registerService("default");
            Log.i(TAG, "Registered " + AOSP_FACTORY + "/default -> " + SEH_FACTORY
                    + " (uid=" + Process.myUid() + ", pid=" + Process.myPid() + ")");

            try {
                FactoryBridge qtiBridge = new FactoryBridge(sehFactory, QTI_FACTORY, QTI_PROVIDER, QTI_PORT);
                qtiBridge.registerService("default");
                Log.i(TAG, "Registered " + QTI_FACTORY + "/default -> " + SEH_FACTORY);
            } catch (Throwable qt) {
                Log.w(TAG, "Optional QTI registration skipped: " + qt.getMessage());
            }
        } catch (Throwable t) {
            Log.e(TAG, "Failed to register Bluetooth Audio HAL bridge", t);
            System.exit(2);
            return;
        }

        Looper.loop();
    }

    private static IHwBinder getFreshSehFactory() {
        for (int i = 0; i < 20; i++) {
            try {
                IHwBinder b = HwBinder.getService(SEH_FACTORY, "default", false);
                if (b != null) return b;
            } catch (Throwable ignored) {}
            try { Thread.sleep(250); } catch (InterruptedException ignored) {}
        }
        return null;
    }

    private static HwBlob copyBlob(HwBlob src, int size) {
        byte[] buf = new byte[size];
        src.copyToInt8Array(0L, buf, size);
        HwBlob dst = new HwBlob(size);
        dst.putInt8Array(0L, buf);
        return dst;
    }

    private static HwBlob copyPrefixBlob(HwBlob src, int dstSize) {
        byte[] buf = new byte[dstSize];
        src.copyToInt8Array(0L, buf, dstSize);
        HwBlob dst = new HwBlob(dstSize);
        dst.putInt8Array(0L, buf);
        return dst;
    }

    private static boolean handleIBase(int code, String ifaceName, HwParcel request, HwParcel reply) {
        switch (code) {
            case TX_INTERFACE_CHAIN: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeStringVector(new ArrayList<>(Arrays.asList(ifaceName, HIDL_BASE)));
                reply.send();
                return true;
            }
            case TX_DEBUG: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.send();
                return true;
            }
            case TX_INTERFACE_DESCRIPTOR: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeString(ifaceName);
                reply.send();
                return true;
            }
            case TX_GET_HASH_CHAIN: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                HwBlob vec = new HwBlob(16);
                vec.putInt32(8L, 2);
                vec.putInt8(12L, (byte) 0);
                HwBlob child = new HwBlob(64);
                child.putInt8Array(0L, new byte[32]);
                child.putInt8Array(32L, IBASE_HASH);
                vec.putBlob(0L, child);
                reply.writeBuffer(vec);
                reply.send();
                return true;
            }
            case TX_SET_HAL_INSTR:
            case TX_NOTIFY_SYSPROPS: {
                return true;
            }
            case TX_PING: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.send();
                return true;
            }
            case TX_GET_DEBUG_INFO: {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                HwBlob info = new HwBlob(24);
                info.putInt32(0L, Process.myPid());
                info.putInt64(8L, 0L);
                info.putInt64(16L, 0L);
                reply.writeBuffer(info);
                reply.send();
                return true;
            }
            default:
                return false;
        }
    }

    private static final class FactoryBridge extends HwBinder {
        private volatile IHwBinder mSehFactory;
        private final String mFactoryIface;
        private final String mProviderIface;
        private final String mPortIface;

        FactoryBridge(IHwBinder sehFactory, String factoryIface, String providerIface, String portIface) {
            mSehFactory = sehFactory;
            mFactoryIface = factoryIface;
            mProviderIface = providerIface;
            mPortIface = portIface;
        }

        private HwParcel transactFactoryWithRetry(int code, byte sessionType) throws RemoteException {
            for (int attempt = 0; attempt < 2; attempt++) {
                HwParcel req = new HwParcel();
                HwParcel rep = new HwParcel();
                try {
                    req.writeInterfaceToken(SEH_FACTORY);
                    req.writeInt8(sessionType);
                    mSehFactory.transact(code, req, rep, 0);
                    return rep;
                } catch (android.os.DeadObjectException dead) {
                    rep.release();
                    Log.w(TAG, "[" + mFactoryIface + "] SEH_FACTORY died, refreshing binder...");
                    IHwBinder fresh = getFreshSehFactory();
                    if (fresh != null && attempt == 0) {
                        mSehFactory = fresh;
                        continue;
                    }
                    throw dead;
                } catch (RemoteException | RuntimeException e) {
                    rep.release();
                    throw e;
                } finally {
                    req.release();
                }
            }
            throw new RemoteException("SEH_FACTORY retry exhausted");
        }

        @Override
        public void onTransact(int code, HwParcel request, HwParcel reply, int flags) throws RemoteException {
            if (handleIBase(code, mFactoryIface, request, reply)) {
                return;
            }
            switch (code) {
                case 1: { // openProvider -> sehOpenProvider
                    request.enforceInterface(mFactoryIface);
                    byte sessionType = request.readInt8();
                    HwParcel rep = null;
                    try {
                        rep = transactFactoryWithRetry(1, sessionType);
                        rep.verifySuccess();
                        byte status = rep.readInt8();
                        IHwBinder sehProv = rep.readStrongBinder();
                        Log.i(TAG, "[" + mFactoryIface + "] openProvider(sessionType=" + sessionType
                                + ") -> status=" + status + ", provider=" + (sehProv != null));
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.writeInt8(status);
                        reply.writeStrongBinder(sehProv != null
                                ? new ProviderBridge(sehProv, mProviderIface, mPortIface) : null);
                        reply.send();
                    } catch (Throwable t) {
                        Log.e(TAG, "[" + mFactoryIface + "] openProvider failed", t);
                        throw t;
                    } finally {
                        if (rep != null) {
                            rep.release();
                        }
                    }
                    break;
                }
                case 2: { // getProviderCapabilities -> sehGetProviderCapabilities
                    request.enforceInterface(mFactoryIface);
                    byte sessionType = request.readInt8();
                    HwParcel rep = null;
                    try {
                        rep = transactFactoryWithRetry(2, sessionType);
                        rep.verifySuccess();
                        HwBlob vecIn = rep.readBuffer(16L);
                        int count = vecIn.getInt32(8L);
                        Log.i(TAG, "[" + mFactoryIface + "] getProviderCapabilities(sessionType="
                                + sessionType + ") -> count=" + count);
                        HwBlob vecOut = new HwBlob(16);
                        vecOut.putInt32(8L, count);
                        vecOut.putInt8(12L, (byte) 1);
                        if (count > 0) {
                            int sehElemSize = 28;
                            int outElemSize = 24;
                            HwBlob childIn = rep.readEmbeddedBuffer(count * sehElemSize, vecIn.handle(), 0L, true);
                            byte[] rawIn = new byte[count * sehElemSize];
                            childIn.copyToInt8Array(0L, rawIn, rawIn.length);
                            StringBuilder sb = new StringBuilder();
                            for (int b = 0; b < Math.min(16, rawIn.length); b++) {
                                sb.append(String.format("%02x ", rawIn[b] & 0xFF));
                            }
                            Log.i(TAG, "[" + mFactoryIface + "] cap[0] hex: " + sb.toString().trim());
                            byte[] rawOut = new byte[count * outElemSize];
                            int copyLen = Math.min(sehElemSize, outElemSize);
                            for (int i = 0; i < count; i++) {
                                System.arraycopy(rawIn, i * sehElemSize, rawOut, i * outElemSize, copyLen);
                            }
                            HwBlob childOut = new HwBlob(rawOut.length);
                            childOut.putInt8Array(0L, rawOut);
                            vecOut.putBlob(0L, childOut);
                        } else {
                            vecOut.putBlob(0L, new HwBlob(0));
                        }
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.writeBuffer(vecOut);
                        reply.send();
                    } catch (Throwable t) {
                        Log.e(TAG, "[" + mFactoryIface + "] getProviderCapabilities failed", t);
                        throw t;
                    } finally {
                        if (rep != null) {
                            rep.release();
                        }
                    }
                    break;
                }
                default:
                    Log.w(TAG, "[" + mFactoryIface + "] Unknown FactoryBridge transaction: " + code);
                    break;
            }
        }
    }

    private static final class ProviderBridge extends HwBinder {
        private final IHwBinder mSehProvider;
        private final String mProviderIface;
        private final String mPortIface;

        ProviderBridge(IHwBinder sehProvider, String providerIface, String portIface) {
            mSehProvider = sehProvider;
            mProviderIface = providerIface;
            mPortIface = portIface;
        }

        @Override
        public void onTransact(int code, HwParcel request, HwParcel reply, int flags) throws RemoteException {
            if (handleIBase(code, mProviderIface, request, reply)) {
                return;
            }
            switch (code) {
                case 1: { // startSession -> sehStartSession
                    request.enforceInterface(mProviderIface);
                    IHwBinder clientPort = request.readStrongBinder();
                    HwBlob cfgIn = null;
                    try {
                        cfgIn = request.readBuffer(32L);
                    } catch (Throwable t) {
                        Log.e(TAG, "[" + mProviderIface + "] readBuffer(32) failed in startSession", t);
                        throw t;
                    }
                    HwBlob cfgOut = copyPrefixBlob(cfgIn, 32);

                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(SEH_PROVIDER);
                        req.writeStrongBinder(clientPort != null ? new PortBridge(clientPort, mPortIface, cfgOut) : null);
                        req.writeBuffer(cfgOut);
                        mSehProvider.transact(1, req, rep, 0);
                        rep.verifySuccess();

                        byte status = rep.readInt8();
                        HwBlob mqIn = rep.readBuffer(32L);
                        int grantCount = mqIn.getInt32(8L);
                        int quantum = mqIn.getInt32(24L);
                        int mqFlags = mqIn.getInt32(28L);
                        HwBlob mqOut = copyBlob(mqIn, 32);
                        mqOut.putInt8(12L, (byte) 1);
                        if (grantCount > 0) {
                            int grantBytes = grantCount * 24;
                            HwBlob gIn = rep.readEmbeddedBuffer(grantBytes, mqIn.handle(), 0L, true);
                            mqOut.putBlob(0L, copyBlob(gIn, grantBytes));
                        } else {
                            mqOut.putBlob(0L, new HwBlob(0));
                        }
                        NativeHandle nh = rep.readEmbeddedNativeHandle(mqIn.handle(), 16L);
                        mqOut.putNativeHandle(16L, nh);
                        mqOut.putInt32(24L, quantum);
                        mqOut.putInt32(28L, mqFlags);

                        Log.i(TAG, "[" + mProviderIface + "] startSession -> status=" + status
                                + ", grantors=" + grantCount + ", quantum=" + quantum
                                + ", flags=" + mqFlags + ", nh=" + (nh != null));
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.writeInt8(status);
                        reply.writeBuffer(mqOut);
                        reply.send();
                    } catch (Throwable t) {
                        Log.e(TAG, "[" + mProviderIface + "] startSession failed", t);
                        throw t;
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 2: // streamStarted -> sehStreamStarted
                case 3: { // streamSuspended -> sehStreamSuspended
                    request.enforceInterface(mProviderIface);
                    byte status = request.readInt8();
                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(SEH_PROVIDER);
                        req.writeInt8(status);
                        mSehProvider.transact(code, req, rep, 0);
                        rep.verifySuccess();
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.send();
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 4: { // endSession -> sehEndSession
                    request.enforceInterface(mProviderIface);
                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(SEH_PROVIDER);
                        mSehProvider.transact(4, req, rep, 0);
                        rep.verifySuccess();
                        Log.i(TAG, "[" + mProviderIface + "] endSession -> ok");
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.send();
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 5:
                case 6: { // MTK extra methods (enterGameMode / updataConnParam)
                    request.enforceInterface(mProviderIface);
                    Log.i(TAG, "[" + mProviderIface + "] Ignored MTK extension tx=" + code);
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.send();
                    break;
                }
                default:
                    Log.w(TAG, "[" + mProviderIface + "] Unknown ProviderBridge transaction: " + code);
                    break;
            }
        }
    }

    private static final class PortBridge extends HwBinder {
        private final IHwBinder mClientPort;
        private final String mPortIface;
        private final HwBlob mSavedAudioConfig;

        PortBridge(IHwBinder clientPort, String portIface, HwBlob savedAudioConfig) {
            mClientPort = clientPort;
            mPortIface = portIface;
            mSavedAudioConfig = savedAudioConfig;
        }

        @Override
        public void onTransact(int code, HwParcel request, HwParcel reply, int flags) throws RemoteException {
            if (code == TX_INTERFACE_CHAIN) {
                request.enforceInterface(HIDL_BASE);
                reply.writeStatus(HwParcel.STATUS_SUCCESS);
                reply.writeStringVector(new ArrayList<>(Arrays.asList(SEH_PORT_2_1, SEH_PORT, HIDL_BASE)));
                reply.send();
                return;
            }
            if (handleIBase(code, SEH_PORT_2_1, request, reply)) {
                return;
            }
            switch (code) {
                case 1: // sehStartStream -> startStream
                case 2: // sehSuspendStream -> suspendStream
                case 3: { // sehStopStream -> stopStream
                    request.enforceInterface(SEH_PORT);
                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(mPortIface);
                        mClientPort.transact(code, req, rep, 0);
                        rep.verifySuccess();
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.send();
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 4: { // sehGetPresentationPosition -> getPresentationPosition
                    request.enforceInterface(SEH_PORT);
                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(mPortIface);
                        mClientPort.transact(4, req, rep, 0);
                        rep.verifySuccess();
                        byte status = rep.readInt8();
                        long delayNs = rep.readInt64();
                        long octets = rep.readInt64();
                        HwBlob tsIn = rep.readBuffer(16L);
                        HwBlob tsOut = copyBlob(tsIn, 16);
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.writeInt8(status);
                        reply.writeInt64(delayNs);
                        reply.writeInt64(octets);
                        reply.writeBuffer(tsOut);
                        reply.send();
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 5: { // sehUpdateMetadata -> updateMetadata
                    request.enforceInterface(SEH_PORT);
                    HwBlob smIn = request.readBuffer(16L);
                    int trackCount = smIn.getInt32(8L);
                    HwBlob smOut = copyBlob(smIn, 16);
                    smOut.putInt8(12L, (byte) 1);
                    if (trackCount > 0) {
                        int trackBytes = trackCount * 12;
                        HwBlob trIn = request.readEmbeddedBuffer(trackBytes, smIn.handle(), 0L, true);
                        smOut.putBlob(0L, copyBlob(trIn, trackBytes));
                    } else {
                        smOut.putBlob(0L, new HwBlob(0));
                    }
                    HwParcel req = new HwParcel();
                    HwParcel rep = new HwParcel();
                    try {
                        req.writeInterfaceToken(mPortIface);
                        req.writeBuffer(smOut);
                        mClientPort.transact(5, req, rep, 0);
                        rep.verifySuccess();
                        reply.writeStatus(HwParcel.STATUS_SUCCESS);
                        reply.send();
                    } finally {
                        req.release();
                        rep.release();
                    }
                    break;
                }
                case 6: { // sehUpdateSinkMetadata (@2.1)
                    request.enforceInterface(SEH_PORT_2_1);
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.send();
                    break;
                }
                case 7: { // sehGetAudioConfiguration (@2.1)
                    request.enforceInterface(SEH_PORT_2_1);
                    byte[] cfgBytes = new byte[32];
                    mSavedAudioConfig.copyToInt8Array(0L, cfgBytes, 32);
                    HwBlob cfg21 = new HwBlob(64);
                    cfg21.putInt8Array(0L, cfgBytes);
                    reply.writeStatus(HwParcel.STATUS_SUCCESS);
                    reply.writeInt8((byte) 0);
                    reply.writeBuffer(cfg21);
                    reply.send();
                    break;
                }
                default:
                    Log.w(TAG, "[" + mPortIface + "] Unknown PortBridge transaction: " + code);
                    break;
            }
        }
    }
}
