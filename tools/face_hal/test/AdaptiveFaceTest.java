import com.t2s.facehal.FaceGalleryStore;

import java.io.DataOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;
import java.util.Random;

/**
 * Host unit tests for FaceGalleryStore V1->V2 migration, Anchor-Guarded admission,
 * adaptive EMA merge, luma-aware eviction, and subspace weight learning.
 */
public final class AdaptiveFaceTest {
    private static final int VLEN = FaceGalleryStore.VECTOR_LEN;

    private static float[] makeNormVec(Random rng) {
        float[] v = new float[VLEN];
        for (int i = 0; i < VLEN; i++) {
            v[i] = (float) rng.nextGaussian();
        }
        FaceGalleryStore.zeroMeanAndUnitNorm(v, 0, FaceGalleryStore.INT_LEN);
        FaceGalleryStore.zeroMeanAndUnitNorm(v, FaceGalleryStore.INT_LEN, FaceGalleryStore.HOG_LEN);
        FaceGalleryStore.zeroMeanAndUnitNorm(v, FaceGalleryStore.INT_LEN + FaceGalleryStore.HOG_LEN, FaceGalleryStore.LBP_LEN);
        return v;
    }

    private static float[] mixWithNoise(float[] base, float noiseWeight, Random rng) {
        float[] noise = makeNormVec(rng);
        float[] v = new float[VLEN];
        float keep = (float) Math.sqrt(Math.max(0.01f, 1.0f - noiseWeight * noiseWeight));
        for (int i = 0; i < VLEN; i++) {
            v[i] = keep * base[i] + noiseWeight * noise[i];
        }
        FaceGalleryStore.zeroMeanAndUnitNorm(v, 0, FaceGalleryStore.INT_LEN);
        FaceGalleryStore.zeroMeanAndUnitNorm(v, FaceGalleryStore.INT_LEN, FaceGalleryStore.HOG_LEN);
        FaceGalleryStore.zeroMeanAndUnitNorm(v, FaceGalleryStore.INT_LEN + FaceGalleryStore.HOG_LEN, FaceGalleryStore.LBP_LEN);
        return v;
    }

    private static void assertTrue(boolean cond, String msg) {
        if (!cond) throw new AssertionError("ASSERT FAILED: " + msg);
    }

    public static void main(String[] args) throws Exception {
        File tmpDir = Files.createTempDirectory("t2s_face_test").toFile();
        Random rng = new Random(42L);

        // 1. V1 store migration compatibility (15 core templates)
        File v1File = new File(tmpDir, "user_0.dat");
        float[] anchorBase = makeNormVec(rng);
        List<float[]> v1Templates = new ArrayList<>();
        try (DataOutputStream out = new DataOutputStream(new FileOutputStream(v1File))) {
            out.writeInt(FaceGalleryStore.MAGIC_V1);
            out.writeLong(123456789L);
            out.writeBoolean(true);
            out.writeInt(15);
            out.writeInt(VLEN);
            for (int i = 0; i < 15; i++) {
                float[] v = mixWithNoise(anchorBase, 0.30f, rng);
                v1Templates.add(v);
                for (float f : v) out.writeFloat(f);
            }
        }

        FaceGalleryStore store = new FaceGalleryStore(v1File);
        assertTrue(store.loadIfNeeded(), "V1 loadIfNeeded should return true");
        assertTrue(store.getTemplateCount() == 15, "V1 template count == 15");
        assertTrue(store.getCoreCount() == 15, "V1 core count == 15");
        assertTrue(store.getAuthenticatorId() == 123456789L, "V1 authId preserved");

        // 2. Anchor Guard blocks low-core / impostor vector even if adaptive similarity were high
        FaceGalleryStore.Profile p0 = store.snapshot();
        float[] impostor = makeNormVec(rng);
        FaceGalleryStore.ScoreResult srImp = FaceGalleryStore.scoreProfile(impostor, p0);
        FaceGalleryStore.AdaptCandidate impCand = new FaceGalleryStore.AdaptCandidate(
                impostor, 0.72f, srImp.coreTop1, 0.72f, 0,
                0.2f, 0.2f, 0.2f, 9.0f, 120f, 0.65f, false);
        String impRes = store.recordSuccessAndAdapt(p0.generation, impCand, 1_000_000L);
        assertTrue(impRes.contains("anchor_guard"), "Impostor blocked by anchor_guard: " + impRes);
        assertTrue(store.getTemplateCount() == 15, "Template count stayed 15 after impostor block");

        // 3. Dual-Gate admits novel lighting vector matching anchor >= 0.66 and persists V2
        float[] novelDark = mixWithNoise(v1Templates.get(0), 0.58f, rng);
        FaceGalleryStore.ScoreResult srNov = FaceGalleryStore.scoreProfile(novelDark, p0);
        assertTrue(srNov.coreTop1 >= 0.66f && (1f - srNov.fullTop1) >= 0.045f,
                "Test fixture novelDark expected coreTop1>=0.66 & novelty>=0.045, got core="
                        + srNov.coreTop1 + " nov=" + (1f - srNov.fullTop1));
        FaceGalleryStore.AdaptCandidate darkCand = new FaceGalleryStore.AdaptCandidate(
                novelDark, srNov.combinedScore, srNov.coreTop1, srNov.fullTop1, srNov.bestIdx,
                srNov.bestDotInt, srNov.bestDotHog, srNov.bestDotLbp, 8.5f, 45f, 0.62f, false);
        String addRes = store.recordSuccessAndAdapt(p0.generation, darkCand, 1_100_000L);
        assertTrue(addRes.startsWith("Adapt ADD"), "Expected ADD, got: " + addRes);
        assertTrue(store.getTemplateCount() == 16 && store.getCoreCount() == 15, "Count=16, Core=15");

        // Reload V2 from disk and verify adaptive template improved dark match score
        FaceGalleryStore reloaded = new FaceGalleryStore(v1File);
        assertTrue(reloaded.loadIfNeeded(), "V2 loadIfNeeded should return true");
        FaceGalleryStore.Profile p1 = reloaded.snapshot();
        assertTrue(p1.coreCount == 15 && p1.entries.size() == 16, "Reloaded V2 counts mismatch");
        FaceGalleryStore.ScoreResult srReload = FaceGalleryStore.scoreProfile(novelDark, p1);
        assertTrue(srReload.fullTop1 > 0.99f && srReload.combinedScore > srNov.combinedScore,
                "Adaptive gallery should improve match on new dark condition");

        // 4. Prototype EMA MERGE on close re-match to adaptive slot
        float[] nearDark = mixWithNoise(novelDark, 0.16f, rng);
        FaceGalleryStore.ScoreResult srNear = FaceGalleryStore.scoreProfile(nearDark, p1);
        FaceGalleryStore.AdaptCandidate mergeCand = new FaceGalleryStore.AdaptCandidate(
                nearDark, srNear.combinedScore, srNear.coreTop1, srNear.fullTop1, srNear.bestIdx,
                srNear.bestDotInt, srNear.bestDotHog, srNear.bestDotLbp, 8.0f, 48f, 0.60f, false);
        String mergeRes = reloaded.recordSuccessAndAdapt(p1.generation, mergeCand, 1_200_000L);
        assertTrue(mergeRes.startsWith("Adapt MERGE"), "Expected MERGE, got: " + mergeRes);
        assertTrue(reloaded.getTemplateCount() == 16, "Merge should not increase count");

        // 5. Eviction test: fill up to 35 unique adaptive poses -> cap at 32 and never drop 15 CORE
        long now = 2_000_000L;
        for (int i = 0; i < 20; i++) {
            FaceGalleryStore.Profile curP = reloaded.snapshot();
            float[] pose = mixWithNoise(v1Templates.get(i % 15), 0.56f, rng);
            FaceGalleryStore.ScoreResult sr = FaceGalleryStore.scoreProfile(pose, curP);
            if (sr.coreTop1 >= 0.66f && (1f - sr.fullTop1) >= 0.045f) {
                FaceGalleryStore.AdaptCandidate c = new FaceGalleryStore.AdaptCandidate(
                        pose, sr.combinedScore, sr.coreTop1, sr.fullTop1, sr.bestIdx,
                        sr.bestDotInt, sr.bestDotHog, sr.bestDotLbp, 7.8f, 110f + (i % 3) * 30f, 0.58f, false);
                reloaded.recordSuccessAndAdapt(curP.generation, c, now + i * 1000L);
            }
        }
        FaceGalleryStore.Profile pFull = reloaded.snapshot();
        assertTrue(pFull.entries.size() <= FaceGalleryStore.MAX_TEMPLATES, "Gallery exceeded MAX_TEMPLATES=32");
        int coreAlive = 0;
        for (int i = 0; i < 15; i++) {
            if ((pFull.entries.get(i).flags & FaceGalleryStore.FLAG_CORE) != 0) coreAlive++;
        }
        assertTrue(coreAlive == 15, "All 15 CORE anchors must remain immutable at slots 0..14");

        // 6. Weight learning bounds check
        float sumW = pFull.wInt + pFull.wHog + pFull.wLbp;
        assertTrue(Math.abs(sumW - 1.0f) < 1e-4f, "Weights must sum to 1.0, got " + sumW);
        assertTrue(pFull.wInt >= FaceGalleryStore.WEIGHT_MIN - 1e-4f && pFull.wInt <= FaceGalleryStore.WEIGHT_MAX + 1e-4f,
                "wInt within bounds");
        assertTrue(pFull.wHog >= FaceGalleryStore.WEIGHT_MIN - 1e-4f && pFull.wHog <= FaceGalleryStore.WEIGHT_MAX + 1e-4f,
                "wHog within bounds");
        assertTrue(pFull.wLbp >= FaceGalleryStore.WEIGHT_MIN - 1e-4f && pFull.wLbp <= FaceGalleryStore.WEIGHT_MAX + 1e-4f,
                "wLbp within bounds");

        // 7. Delete wipes file & invalidates stale profile generation
        reloaded.delete();
        assertTrue(!v1File.exists() && !reloaded.hasTemplates(), "Delete removes file and templates");
        String staleRes = reloaded.recordSuccessAndAdapt(pFull.generation, darkCand, now + 99999L);
        assertTrue(staleRes.contains("stale_profile"), "Deleted generation must reject late adapt: " + staleRes);

        System.out.println("ALL_ADAPTIVE_FACE_TESTS_PASSED (templates_before_delete=" + pFull.entries.size()
                + " w=[" + String.format("%.3f,%.3f,%.3f", pFull.wInt, pFull.wHog, pFull.wLbp) + "])");
    }
}
