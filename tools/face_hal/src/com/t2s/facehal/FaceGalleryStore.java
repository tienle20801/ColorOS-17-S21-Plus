package com.t2s.facehal;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * Thread-safe, backward-compatible V1/V2 face gallery persistence & anchor-guarded self-learner.
 * Keeps all core-enrollment anchors immutable while admitting/refining diverse adaptive samples
 * and slow-adapting subspace weights (Tan-Triggs intensity, Root-HOG, Root-CS-LBP).
 */
public final class FaceGalleryStore {
    public static final int MAGIC_V1 = 0x54325346; // "T2SF"
    public static final int MAGIC_V2 = 0x54325347; // "T2SG"
    public static final int MAX_TEMPLATES = 32;

    public static final int INT_DIM = 24;
    public static final int HOG_CELLS = 5;
    public static final int HOG_BINS = 8;
    public static final int LBP_CELLS = 4;
    public static final int LBP_BINS = 16;
    public static final int INT_LEN = INT_DIM * INT_DIM;               // 576
    public static final int HOG_LEN = HOG_CELLS * HOG_CELLS * HOG_BINS; // 200
    public static final int LBP_LEN = LBP_CELLS * LBP_CELLS * LBP_BINS; // 256
    public static final int VECTOR_LEN = INT_LEN + HOG_LEN + LBP_LEN;   // 1032

    public static final byte FLAG_CORE = 1;
    public static final byte FLAG_ADAPTIVE = 2;

    public static final float DEFAULT_W_INT = 0.30f;
    public static final float DEFAULT_W_HOG = 0.40f;
    public static final float DEFAULT_W_LBP = 0.30f;
    public static final float WEIGHT_MIN = 0.18f;
    public static final float WEIGHT_MAX = 0.52f;

    public static final float ADAPT_CORE_MIN = 0.66f;
    public static final float ADAPT_MIN_SHARP = 5.5f;
    public static final float ADAPT_MIN_CONF = 0.45f;
    public static final float ADAPT_LUMA_MIN = 22f;
    public static final float ADAPT_LUMA_MAX = 235f;
    public static final float ADAPT_NOVELTY_MIN = 0.045f;
    public static final float ADAPT_LUMA_NOVELTY_DIFF = 28f;
    public static final float ADAPT_LUMA_NOVELTY_MIN = 0.025f;
    public static final float ADAPT_MERGE_MIN_SCORE = 0.72f;
    public static final float ADAPT_MERGE_MAX_NOVELTY = 0.03f;
    public static final float ADAPT_EMA_ALPHA = 0.08f;

    public static final float WEIGHT_LEARN_CORE_MIN = 0.68f;
    public static final float WEIGHT_LR = 0.02f;
    public static final long PERSIST_COOLDOWN_MS = 10L * 60L * 1000L;

    public static final class Entry {
        public final float[] vec;
        public final byte flags;
        public float quality;
        public float meanLuma;
        public int hitCount;
        public long lastUsedMs;

        public Entry(float[] vec, byte flags, float quality, float meanLuma, int hitCount, long lastUsedMs) {
            this.vec = vec;
            this.flags = flags;
            this.quality = quality;
            this.meanLuma = meanLuma;
            this.hitCount = hitCount;
            this.lastUsedMs = lastUsedMs;
        }

        public Entry copy() {
            return new Entry(vec.clone(), flags, quality, meanLuma, hitCount, lastUsedMs);
        }
    }

    public static final class Profile {
        public final long generation;
        public final long authenticatorId;
        public final boolean requireAttention;
        public final int coreCount;
        public final float wInt;
        public final float wHog;
        public final float wLbp;
        public final List<Entry> entries;

        Profile(long generation, long authId, boolean reqAtt, int coreCount,
                float wInt, float wHog, float wLbp, List<Entry> entries) {
            this.generation = generation;
            this.authenticatorId = authId;
            this.requireAttention = reqAtt;
            this.coreCount = coreCount;
            this.wInt = wInt;
            this.wHog = wHog;
            this.wLbp = wLbp;
            this.entries = entries;
        }

        public boolean isEmpty() {
            return entries == null || entries.isEmpty();
        }
    }

    public static final class ScoreResult {
        public float combinedScore = -1f;
        public float coreTop1 = -1f;
        public float fullTop1 = -1f;
        public int bestIdx = -1;
        public float bestDotInt = 0f;
        public float bestDotHog = 0f;
        public float bestDotLbp = 0f;
    }

    public static final class AdaptCandidate {
        public final float[] vec;
        public final float bestScore;
        public final float coreTop1;
        public final float fullTop1;
        public final int bestIdx;
        public final float bestDotInt;
        public final float bestDotHog;
        public final float bestDotLbp;
        public final float sharpness;
        public final float meanLuma;
        public final float detConf;
        public final boolean fromHwOnly;

        public AdaptCandidate(
                float[] vec, float bestScore, float coreTop1, float fullTop1, int bestIdx,
                float bestDotInt, float bestDotHog, float bestDotLbp,
                float sharpness, float meanLuma, float detConf, boolean fromHwOnly) {
            this.vec = vec;
            this.bestScore = bestScore;
            this.coreTop1 = coreTop1;
            this.fullTop1 = fullTop1;
            this.bestIdx = bestIdx;
            this.bestDotInt = bestDotInt;
            this.bestDotHog = bestDotHog;
            this.bestDotLbp = bestDotLbp;
            this.sharpness = sharpness;
            this.meanLuma = meanLuma;
            this.detConf = detConf;
            this.fromHwOnly = fromHwOnly;
        }
    }

    private File mStoreFile;
    private long mGeneration = 0L;
    private long mLoadedMtime = -1L;
    private long mAuthenticatorId = 0L;
    private boolean mRequireAttention = true;
    private int mCoreCount = 0;
    private float mWInt = DEFAULT_W_INT;
    private float mWHog = DEFAULT_W_HOG;
    private float mWLbp = DEFAULT_W_LBP;
    private List<Entry> mEntries = null;
    private long mLastPersistMs = 0L;
    private int mPendingUpdates = 0;

    public FaceGalleryStore(File storeFile) {
        mStoreFile = storeFile;
    }

    public synchronized void setStoreFile(File storeFile) {
        boolean same = (mStoreFile != null && mStoreFile.equals(storeFile));
        mStoreFile = storeFile;
        if (!same) {
            mLoadedMtime = -1L;
            mEntries = null;
            mAuthenticatorId = 0L;
            mCoreCount = 0;
            mGeneration++;
        }
    }

    public synchronized boolean loadIfNeeded() {
        if (mStoreFile == null || !mStoreFile.isFile()) {
            boolean had = (mEntries != null);
            mEntries = null;
            mAuthenticatorId = 0L;
            mCoreCount = 0;
            mLoadedMtime = -1L;
            if (had) mGeneration++;
            return false;
        }
        long mtime = mStoreFile.lastModified();
        if (mEntries != null && mLoadedMtime == mtime) {
            return true;
        }
        mEntries = null;
        mAuthenticatorId = 0L;
        mCoreCount = 0;
        mLoadedMtime = -1L;

        try (DataInputStream in = new DataInputStream(new FileInputStream(mStoreFile))) {
            int magic = in.readInt();
            if (magic == MAGIC_V1) {
                long authId = in.readLong();
                boolean reqAtt = in.readBoolean();
                int count = in.readInt();
                int vecLen = in.readInt();
                if (count <= 0 || count > MAX_TEMPLATES || vecLen != VECTOR_LEN) {
                    deleteInternal();
                    return false;
                }
                long now = System.currentTimeMillis();
                List<Entry> list = new ArrayList<>(count);
                for (int i = 0; i < count; i++) {
                    float[] v = new float[vecLen];
                    for (int j = 0; j < vecLen; j++) v[j] = in.readFloat();
                    list.add(new Entry(v, FLAG_CORE, 0.70f, 128f, 1, now));
                }
                mAuthenticatorId = authId;
                mRequireAttention = reqAtt;
                mCoreCount = count;
                mWInt = DEFAULT_W_INT;
                mWHog = DEFAULT_W_HOG;
                mWLbp = DEFAULT_W_LBP;
                mEntries = list;
                mLoadedMtime = mtime;
                mGeneration++;
                return true;
            } else if (magic == MAGIC_V2) {
                long authId = in.readLong();
                boolean reqAtt = in.readBoolean();
                int coreCount = in.readInt();
                float wi = in.readFloat();
                float wh = in.readFloat();
                float wl = in.readFloat();
                int count = in.readInt();
                int vecLen = in.readInt();
                if (count <= 0 || count > MAX_TEMPLATES || coreCount < 0 || coreCount > count || vecLen != VECTOR_LEN) {
                    deleteInternal();
                    return false;
                }
                List<Entry> list = new ArrayList<>(count);
                for (int i = 0; i < count; i++) {
                    byte flags = in.readByte();
                    float qual = in.readFloat();
                    float luma = in.readFloat();
                    int hits = in.readInt();
                    long lastUsed = in.readLong();
                    float[] v = new float[vecLen];
                    for (int j = 0; j < vecLen; j++) v[j] = in.readFloat();
                    list.add(new Entry(v, flags, qual, luma, Math.max(0, hits), lastUsed));
                }
                float[] clamped = sanitizeAndNormalizeWeights(wi, wh, wl);
                mAuthenticatorId = authId;
                mRequireAttention = reqAtt;
                mCoreCount = coreCount;
                mWInt = clamped[0];
                mWHog = clamped[1];
                mWLbp = clamped[2];
                mEntries = list;
                mLoadedMtime = mtime;
                mGeneration++;
                return true;
            }
        } catch (Throwable ignored) {
            mEntries = null;
            mAuthenticatorId = 0L;
            mCoreCount = 0;
        }
        return false;
    }

    public synchronized void saveEnrollment(List<Entry> coreEntries, long authId, boolean requireAttention) {
        if (coreEntries == null || coreEntries.isEmpty()) return;
        List<Entry> list = new ArrayList<>(coreEntries.size());
        for (Entry e : coreEntries) {
            list.add(new Entry(e.vec.clone(), FLAG_CORE, e.quality, e.meanLuma, Math.max(1, e.hitCount), e.lastUsedMs));
        }
        mAuthenticatorId = authId;
        mRequireAttention = requireAttention;
        mCoreCount = list.size();
        mWInt = DEFAULT_W_INT;
        mWHog = DEFAULT_W_HOG;
        mWLbp = DEFAULT_W_LBP;
        mEntries = list;
        mPendingUpdates = 0;
        mGeneration++;
        writeV2Atomic();
    }

    public synchronized boolean setRequireAttention(boolean enabled) {
        mRequireAttention = enabled;
        if (mEntries != null && !mEntries.isEmpty()) {
            writeV2Atomic();
            return true;
        }
        return false;
    }

    public synchronized long invalidateAuthenticatorId(long newAuthId) {
        if (mEntries == null || mEntries.isEmpty()) return 0L;
        mAuthenticatorId = newAuthId;
        writeV2Atomic();
        return newAuthId;
    }

    public synchronized void delete() {
        deleteInternal();
    }

    private void deleteInternal() {
        mEntries = null;
        mAuthenticatorId = 0L;
        mCoreCount = 0;
        mLoadedMtime = -1L;
        mPendingUpdates = 0;
        mGeneration++;
        if (mStoreFile != null && mStoreFile.exists()) {
            mStoreFile.delete();
        }
    }

    public synchronized boolean hasTemplates() {
        return mEntries != null && !mEntries.isEmpty();
    }

    public synchronized int getTemplateCount() {
        return mEntries != null ? mEntries.size() : 0;
    }

    public synchronized int getCoreCount() {
        return mCoreCount;
    }

    public synchronized boolean isRequireAttention() {
        return mRequireAttention;
    }

    public synchronized long getAuthenticatorId() {
        return (mEntries != null && !mEntries.isEmpty()) ? mAuthenticatorId : 0L;
    }

    public synchronized Profile snapshot() {
        if (mEntries == null || mEntries.isEmpty()) return null;
        List<Entry> copy = new ArrayList<>(mEntries.size());
        for (Entry e : mEntries) copy.add(e.copy());
        return new Profile(mGeneration, mAuthenticatorId, mRequireAttention, mCoreCount, mWInt, mWHog, mWLbp, copy);
    }

    /**
     * Evaluate a probe vector against a snapshot profile using current subspace weights,
     * computing both overall gallery score (0.85*top1 + 0.15*top2) and strict coreTop1.
     */
    public static ScoreResult scoreProfile(float[] probe, Profile profile) {
        ScoreResult out = new ScoreResult();
        if (probe == null || probe.length != VECTOR_LEN || profile == null || profile.isEmpty()) {
            return out;
        }
        float top1 = -1f, top2 = -1f;
        for (int i = 0; i < profile.entries.size(); i++) {
            Entry e = profile.entries.get(i);
            if (e.vec.length != VECTOR_LEN) continue;
            double dotInt = 0, dotHog = 0, dotLbp = 0;
            for (int k = 0; k < INT_LEN; k++) dotInt += probe[k] * e.vec[k];
            int hogEnd = INT_LEN + HOG_LEN;
            for (int k = INT_LEN; k < hogEnd; k++) dotHog += probe[k] * e.vec[k];
            for (int k = hogEnd; k < VECTOR_LEN; k++) dotLbp += probe[k] * e.vec[k];

            float s = (float) (profile.wInt * dotInt + profile.wHog * dotHog + profile.wLbp * dotLbp);
            if ((e.flags & FLAG_CORE) != 0 && s > out.coreTop1) {
                out.coreTop1 = s;
            }
            if (s > top1) {
                top2 = top1;
                top1 = s;
                out.bestIdx = i;
                out.bestDotInt = (float) dotInt;
                out.bestDotHog = (float) dotHog;
                out.bestDotLbp = (float) dotLbp;
            } else if (s > top2) {
                top2 = s;
            }
        }
        out.fullTop1 = top1;
        out.combinedScore = (top2 < -0.5f) ? top1 : (0.85f * top1 + 0.15f * top2);
        return out;
    }

    /**
     * Apply Anchor-Guarded Adaptive Gallery update (Phase 1) + Subspace Weight Learner (Phase 2).
     * Returns a concise log string describing the decision (ADD / MERGE / EVICT+ADD / SKIP).
     */
    public synchronized String recordSuccessAndAdapt(long expectedGeneration, AdaptCandidate cand, long nowMs) {
        if (mEntries == null || mEntries.isEmpty() || mGeneration != expectedGeneration || cand == null) {
            return "Adapt SKIP reason=stale_profile";
        }
        if (cand.vec == null || cand.vec.length != VECTOR_LEN) {
            return "Adapt SKIP reason=bad_vec";
        }
        if (cand.fromHwOnly || cand.detConf < ADAPT_MIN_CONF) {
            return String.format("Adapt SKIP reason=weak_det hw=%b conf=%.2f", cand.fromHwOnly, cand.detConf);
        }
        if (cand.sharpness < ADAPT_MIN_SHARP) {
            return String.format("Adapt SKIP reason=blur sharp=%.2f", cand.sharpness);
        }
        if (cand.meanLuma < ADAPT_LUMA_MIN || cand.meanLuma > ADAPT_LUMA_MAX) {
            return String.format("Adapt SKIP reason=luma luma=%.1f", cand.meanLuma);
        }
        if (cand.coreTop1 < ADAPT_CORE_MIN) {
            return String.format("Adapt SKIP reason=anchor_guard coreTop1=%.3f best=%.3f", cand.coreTop1, cand.bestScore);
        }

        // Recompute nearest gallery similarity & luma against live mEntries to avoid stale snapshot drift
        float liveTop1 = -1f;
        int liveBestIdx = -1;
        float liveBestInt = 0f, liveBestHog = 0f, liveBestLbp = 0f;
        for (int i = 0; i < mEntries.size(); i++) {
            Entry e = mEntries.get(i);
            double dotInt = 0, dotHog = 0, dotLbp = 0;
            for (int k = 0; k < INT_LEN; k++) dotInt += cand.vec[k] * e.vec[k];
            int hogEnd = INT_LEN + HOG_LEN;
            for (int k = INT_LEN; k < hogEnd; k++) dotHog += cand.vec[k] * e.vec[k];
            for (int k = hogEnd; k < VECTOR_LEN; k++) dotLbp += cand.vec[k] * e.vec[k];
            float s = (float) (mWInt * dotInt + mWHog * dotHog + mWLbp * dotLbp);
            if (s > liveTop1) {
                liveTop1 = s;
                liveBestIdx = i;
                liveBestInt = (float) dotInt;
                liveBestHog = (float) dotHog;
                liveBestLbp = (float) dotLbp;
            }
        }

        // Phase 2: Slow bounded weight adaptation on high-confidence anchor-verified matches
        boolean weightsUpdated = false;
        if (cand.coreTop1 >= WEIGHT_LEARN_CORE_MIN && liveBestIdx >= 0) {
            float dInt = Math.max(0.05f, liveBestInt);
            float dHog = Math.max(0.05f, liveBestHog);
            float dLbp = Math.max(0.05f, liveBestLbp);
            float dSum = dInt + dHog + dLbp;
            float tInt = dInt / dSum;
            float tHog = dHog / dSum;
            float tLbp = dLbp / dSum;
            float[] nw = sanitizeAndNormalizeWeights(
                    mWInt + WEIGHT_LR * (tInt - mWInt),
                    mWHog + WEIGHT_LR * (tHog - mWHog),
                    mWLbp + WEIGHT_LR * (tLbp - mWLbp));
            mWInt = nw[0];
            mWHog = nw[1];
            mWLbp = nw[2];
            weightsUpdated = true;
        }

        float novelty = 1.0f - liveTop1;
        float nearestLuma = (liveBestIdx >= 0) ? mEntries.get(liveBestIdx).meanLuma : 128f;
        float lumaDiff = Math.abs(cand.meanLuma - nearestLuma);
        boolean isNovel = (novelty >= ADAPT_NOVELTY_MIN)
                || (lumaDiff >= ADAPT_LUMA_NOVELTY_DIFF && novelty >= ADAPT_LUMA_NOVELTY_MIN);

        float quality = computeEntryQuality(cand.sharpness, cand.detConf, cand.coreTop1);
        String action;
        boolean structuralChange = false;

        if (isNovel) {
            int evictedIdx = -1;
            if (mEntries.size() >= MAX_TEMPLATES) {
                evictedIdx = pickEvictionSlot(nowMs);
                if (evictedIdx >= 0) {
                    mEntries.remove(evictedIdx);
                }
            }
            if (mEntries.size() < MAX_TEMPLATES) {
                mEntries.add(new Entry(cand.vec.clone(), FLAG_ADAPTIVE, quality, cand.meanLuma, 1, nowMs));
                structuralChange = true;
                action = (evictedIdx >= 0) ? ("EVICT(" + evictedIdx + ")+ADD") : "ADD";
            } else {
                action = "FULL_NO_EVICT";
            }
        } else if (liveBestIdx >= 0) {
            Entry target = mEntries.get(liveBestIdx);
            target.hitCount++;
            target.lastUsedMs = nowMs;
            if ((target.flags & FLAG_ADAPTIVE) != 0
                    && liveTop1 >= ADAPT_MERGE_MIN_SCORE
                    && novelty <= ADAPT_MERGE_MAX_NOVELTY) {
                float a = ADAPT_EMA_ALPHA;
                float keep = 1.0f - a;
                for (int k = 0; k < VECTOR_LEN; k++) {
                    target.vec[k] = keep * target.vec[k] + a * cand.vec[k];
                }
                zeroMeanAndUnitNorm(target.vec, 0, INT_LEN);
                zeroMeanAndUnitNorm(target.vec, INT_LEN, HOG_LEN);
                zeroMeanAndUnitNorm(target.vec, INT_LEN + HOG_LEN, LBP_LEN);
                target.meanLuma = keep * target.meanLuma + a * cand.meanLuma;
                target.quality = Math.max(target.quality, quality);
                action = "MERGE(" + liveBestIdx + ")";
            } else {
                action = "HIT(" + liveBestIdx + ")";
            }
        } else {
            action = "NOOP";
        }

        if (structuralChange || weightsUpdated || !"NOOP".equals(action)) {
            mPendingUpdates++;
            boolean cooldownElapsed = (nowMs - mLastPersistMs) >= PERSIST_COOLDOWN_MS;
            if (structuralChange || (mPendingUpdates >= 3 && cooldownElapsed)) {
                writeV2Atomic();
                mLastPersistMs = nowMs;
                mPendingUpdates = 0;
            }
        }

        return String.format(
                "Adapt %s coreTop1=%.3f nov=%.3f luma=%.0f(d%.0f) sharp=%.1f total=%d/%d w=[%.2f,%.2f,%.2f]",
                action, cand.coreTop1, novelty, cand.meanLuma, lumaDiff, cand.sharpness,
                mEntries.size(), MAX_TEMPLATES, mWInt, mWHog, mWLbp);
    }

    private int pickEvictionSlot(long nowMs) {
        int darkAdaptCount = 0;
        int brightAdaptCount = 0;
        for (Entry e : mEntries) {
            if ((e.flags & FLAG_ADAPTIVE) == 0) continue;
            if (e.meanLuma < 70f && e.hitCount > 0) darkAdaptCount++;
            if (e.meanLuma > 175f && e.hitCount > 0) brightAdaptCount++;
        }

        int worstIdx = -1;
        float worstUtility = Float.MAX_VALUE;
        for (int i = 0; i < mEntries.size(); i++) {
            Entry e = mEntries.get(i);
            if ((e.flags & FLAG_CORE) != 0) continue; // Core anchors are immutable
            if (e.meanLuma < 70f && e.hitCount > 0 && darkAdaptCount <= 1) continue;
            if (e.meanLuma > 175f && e.hitCount > 0 && brightAdaptCount <= 1) continue;
            float u = computeUtility(e, nowMs);
            if (u < worstUtility) {
                worstUtility = u;
                worstIdx = i;
            }
        }
        if (worstIdx >= 0) return worstIdx;

        // Fallback if every adaptive slot was protected by luma diversity: still never evict CORE
        for (int i = 0; i < mEntries.size(); i++) {
            Entry e = mEntries.get(i);
            if ((e.flags & FLAG_CORE) != 0) continue;
            float u = computeUtility(e, nowMs);
            if (u < worstUtility) {
                worstUtility = u;
                worstIdx = i;
            }
        }
        return worstIdx;
    }

    private static float computeUtility(Entry e, long nowMs) {
        float hitTerm = (float) Math.min(1.0, Math.log1p(Math.max(0, e.hitCount)) / 3.0);
        long ageDays = Math.max(0L, (nowMs - e.lastUsedMs) / (24L * 3600L * 1000L));
        float recencyTerm = 1.0f / (1.0f + ageDays * 0.25f);
        return 0.40f * hitTerm + 0.35f * e.quality + 0.25f * recencyTerm;
    }

    private static float computeEntryQuality(float sharpness, float conf, float coreTop1) {
        float sNorm = Math.min(1.0f, Math.max(0.0f, (sharpness - 4.0f) / 14.0f));
        float cNorm = Math.min(1.0f, Math.max(0.0f, conf));
        float mNorm = Math.min(1.0f, Math.max(0.0f, (coreTop1 - 0.55f) / 0.35f));
        return 0.40f * mNorm + 0.35f * sNorm + 0.25f * cNorm;
    }

    public static float[] sanitizeAndNormalizeWeights(float wi, float wh, float wl) {
        if (!Float.isFinite(wi) || !Float.isFinite(wh) || !Float.isFinite(wl)) {
            return new float[]{ DEFAULT_W_INT, DEFAULT_W_HOG, DEFAULT_W_LBP };
        }
        float[] w = new float[]{
                clamp(wi, WEIGHT_MIN, WEIGHT_MAX),
                clamp(wh, WEIGHT_MIN, WEIGHT_MAX),
                clamp(wl, WEIGHT_MIN, WEIGHT_MAX)
        };
        for (int iter = 0; iter < 3; iter++) {
            float sum = w[0] + w[1] + w[2];
            if (sum <= 1e-5f) {
                return new float[]{ DEFAULT_W_INT, DEFAULT_W_HOG, DEFAULT_W_LBP };
            }
            for (int i = 0; i < 3; i++) {
                w[i] = clamp(w[i] / sum, WEIGHT_MIN, WEIGHT_MAX);
            }
        }
        float finalSum = w[0] + w[1] + w[2];
        w[0] /= finalSum;
        w[1] /= finalSum;
        w[2] /= finalSum;
        return w;
    }

    private static float clamp(float v, float lo, float hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    public static void zeroMeanAndUnitNorm(float[] v, int off, int len) {
        double mean = 0;
        for (int i = 0; i < len; i++) mean += v[off + i];
        mean /= len;
        double norm2 = 1e-6;
        for (int i = 0; i < len; i++) {
            float val = v[off + i] - (float) mean;
            v[off + i] = val;
            norm2 += val * val;
        }
        float inv = (float) (1.0 / Math.sqrt(norm2));
        for (int i = 0; i < len; i++) v[off + i] *= inv;
    }

    private void writeV2Atomic() {
        if (mStoreFile == null || mEntries == null || mEntries.isEmpty()) return;
        File dir = mStoreFile.getParentFile();
        if (dir != null && !dir.exists()) dir.mkdirs();
        File tmp = new File(mStoreFile.getParentFile(), mStoreFile.getName() + ".tmp");
        try {
            try (DataOutputStream out = new DataOutputStream(new FileOutputStream(tmp))) {
                out.writeInt(MAGIC_V2);
                out.writeLong(mAuthenticatorId);
                out.writeBoolean(mRequireAttention);
                out.writeInt(mCoreCount);
                out.writeFloat(mWInt);
                out.writeFloat(mWHog);
                out.writeFloat(mWLbp);
                out.writeInt(mEntries.size());
                out.writeInt(VECTOR_LEN);
                for (Entry e : mEntries) {
                    out.writeByte(e.flags);
                    out.writeFloat(e.quality);
                    out.writeFloat(e.meanLuma);
                    out.writeInt(e.hitCount);
                    out.writeLong(e.lastUsedMs);
                    for (float f : e.vec) out.writeFloat(f);
                }
                out.flush();
            }
            if (!tmp.renameTo(mStoreFile)) {
                if (mStoreFile.exists()) mStoreFile.delete();
                tmp.renameTo(mStoreFile);
            }
            mLoadedMtime = mStoreFile.lastModified();
        } catch (Throwable ignored) {
            if (tmp.exists()) tmp.delete();
        }
    }
}
