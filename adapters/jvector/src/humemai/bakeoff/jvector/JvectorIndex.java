package humemai.bakeoff.jvector;

import java.io.IOException;
import java.lang.management.GarbageCollectorMXBean;
import java.lang.management.ManagementFactory;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.ForkJoinPool;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicLongArray;
import java.util.concurrent.atomic.LongAdder;
import java.util.concurrent.locks.ReentrantLock;
import java.util.stream.IntStream;

import io.github.jbellis.jvector.disk.BufferedRandomAccessWriter;
import io.github.jbellis.jvector.disk.SimpleReader;
import io.github.jbellis.jvector.graph.GraphIndexBuilder;
import io.github.jbellis.jvector.graph.GraphSearcher;
import io.github.jbellis.jvector.graph.OnHeapGraphIndex;
import io.github.jbellis.jvector.graph.RandomAccessVectorValues;
import io.github.jbellis.jvector.graph.SearchResult;
import io.github.jbellis.jvector.graph.disk.OnDiskGraphIndex;
import io.github.jbellis.jvector.graph.similarity.BuildScoreProvider;
import io.github.jbellis.jvector.graph.similarity.DefaultSearchScoreProvider;
import io.github.jbellis.jvector.graph.similarity.ScoreFunction;
import io.github.jbellis.jvector.graph.similarity.SearchScoreProvider;
import io.github.jbellis.jvector.quantization.AsymmetricHashing;
import io.github.jbellis.jvector.quantization.KMeansPlusPlusClusterer;
import io.github.jbellis.jvector.quantization.MutableASHVectors;
import io.github.jbellis.jvector.quantization.MutableCompressedVectors;
import io.github.jbellis.jvector.quantization.MutablePQVectors;
import io.github.jbellis.jvector.quantization.ProductQuantization;
import io.github.jbellis.jvector.util.Bits;
import io.github.jbellis.jvector.vector.VectorSimilarityFunction;
import io.github.jbellis.jvector.vector.VectorizationProvider;
import io.github.jbellis.jvector.vector.types.VectorFloat;
import io.github.jbellis.jvector.vector.types.VectorTypeSupport;

/**
 * One JVector index behind the bk_* interface. See the README of this folder for every choice.
 *
 * Searches run beside adds, deletes and cleanup() ("search_beside_write"). The library's own test at the pinned commit does exactly that:
 * jvector-tests, TestConcurrentReadWriteDeletes, searches from several threads beside addGraphNode, markNodeDeleted and cleanup(), holding a lock only
 * between the writes; each thread has its own GraphSearcher. MutablePQVectors calls itself threadsafe, and MutableASHVectors may score a vector once
 * its addition happens-before, which the graph insert gives. Three things are the adapter's to do, and a search takes no lock for any of them:
 * a GraphSearcher and an error text per thread; the removed ordinals are kept out of every later search, because cleanup() clears a node's deleted
 * bit when it drops it (OnHeapGraphIndex.removeNode) and a search that already holds the node could then return it; and a removed vector is dropped
 * only when every search that started before that cleanup() has ended.
 */
final class JvectorIndex {
    /** An error that carries a BK_E_* code. */
    static final class Bk extends Exception {
        final int code;
        Bk(int code, String m) { super(m); this.code = code; }
    }

    /**
     * The vectors and ids by ordinal. JVector holds no copy of the vectors: the caller owns them and gives them by ordinal. Written by the write path
     * (one thread at a time) before the node is linked, read by the builder, the searcher and cleanup.
     */
    final class Store implements RandomAccessVectorValues {
        private static final int SHIFT = 14, PAGE = 1 << SHIFT;
        private volatile VectorFloat<?>[][] vecs = new VectorFloat<?>[0][];
        private volatile long[][] ids = new long[0][];
        volatile int count; // ordinals ever used
        private volatile AtomicLongArray[] gone = new AtomicLongArray[0]; // removed ordinals, never cleared
        volatile boolean anyRemoved;

        void markRemoved(int ord) {
            int p = ord >>> SHIFT;
            if (p >= gone.length) {
                AtomicLongArray[] g = Arrays.copyOf(gone, p + 1);
                for (int i = gone.length; i <= p; i++) g[i] = new AtomicLongArray(PAGE / 64);
                gone = g;
            }
            gone[p].getAndAccumulate((ord & (PAGE - 1)) >>> 6, 1L << (ord & 63), (a, b) -> a | b);
            anyRemoved = true;
        }

        boolean removed(int ord) {
            AtomicLongArray[] g = gone;
            int p = ord >>> SHIFT;
            return p < g.length && (g[p].get((ord & (PAGE - 1)) >>> 6) & (1L << (ord & 63))) != 0;
        }

        void put(int ord, long id, VectorFloat<?> v) {
            int p = ord >>> SHIFT;
            if (p >= vecs.length) {
                VectorFloat<?>[][] nv = Arrays.copyOf(vecs, p + 1);
                long[][] ni = Arrays.copyOf(ids, p + 1);
                for (int i = vecs.length; i <= p; i++) { nv[i] = new VectorFloat<?>[PAGE]; ni[i] = new long[PAGE]; }
                ids = ni;
                vecs = nv;
            }
            ids[p][ord & (PAGE - 1)] = id;
            vecs[p][ord & (PAGE - 1)] = v;
            if (ord >= count) count = ord + 1;
        }

        void free(int ord) { vecs[ord >>> SHIFT][ord & (PAGE - 1)] = null; }
        long id(int ord) { return ids[ord >>> SHIFT][ord & (PAGE - 1)]; }

        @Override public VectorFloat<?> getVector(int ord) { return vecs[ord >>> SHIFT][ord & (PAGE - 1)]; }
        @Override public int size() { return count; }
        @Override public int dimension() { return dim; }
        @Override public boolean isValueShared() { return false; }
        @Override public RandomAccessVectorValues copy() { return this; }
    }

    private static final VectorTypeSupport VTS = VectorizationProvider.getInstance().getVectorTypeSupport();
    private static final int MAGIC = 0x424b4a56; // "BKJV"

    final int dim, metric, threads;
    final VectorSimilarityFunction sim;
    final String repr;
    final int m, beam, pqM, pqClusters, ashDims, ashBits;
    final float overflow, alpha;
    final double cleanupPct;
    final ForkJoinPool pool;
    final Store store = new Store();
    final HashMap<Long, Integer> live = new HashMap<>(); // id -> ordinal, for the error codes and the delete; never used to filter a result

    private GraphIndexBuilder builder;           // walks the float32 vectors until the codes are trained (pq, ash)
    private MutableCompressedVectors<VectorFloat<?>> codes;
    private ProductQuantization pq;
    private AsymmetricHashing ash;

    /** Held by every write and by cleanup: JVector's cleanup must not overlap changes to the graph. Searches do not take it. */
    private final ReentrantLock writeLock = new ReentrantLock(true);
    private int[] dead = new int[1024]; // ordinals marked deleted since the last cleanup
    private volatile int deadCount;

    /** The ordinals one cleanup() removed, whose vectors are dropped once no search that started before it still runs. */
    private record Removed(long epoch, int[] ords) { }
    private final ArrayDeque<Removed> toFree = new ArrayDeque<>(); // under writeLock
    private final AtomicLong epoch = new AtomicLong(1);           // moves at the end of each cleanup()
    /**
     * What one running search has to itself: a GraphSearcher serves one thread at a time, and {@code since} is the epoch the search started in,
     * Long.MAX_VALUE while it is idle. There are as many as searches have run at once. Kept here and not in a ThreadLocal: a searcher holds on
     * to its filter, and so to this whole index.
     */
    private static final class Reader {
        final AtomicLong since = new AtomicLong(Long.MAX_VALUE);
        final GraphSearcher searcher;
        Reader(GraphSearcher searcher) { this.searcher = searcher; }
    }

    private final ConcurrentLinkedQueue<Reader> readers = new ConcurrentLinkedQueue<>(); // all of them
    private final ConcurrentLinkedQueue<Reader> idle = new ConcurrentLinkedQueue<>();
    private boolean changed; // writes since the last cleanup() (or a loaded graph): JVector wants a cleanup() before a save

    private boolean built;
    private int pendingRows;
    private long adds, removes, cleanups, cleanupNs, maxCleanupNs, cleanedNodes, buildNs;
    private final LongAdder searches = new LongAdder();

    static String str(Map<String, Object> p, String k, String dflt) { Object v = p.get(k); return v == null ? dflt : v.toString(); }
    static double num(Map<String, Object> p, String k, double dflt) {
        Object v = p.get(k);
        if (v == null) return dflt;
        if (!(v instanceof Number)) throw new IllegalArgumentException("params." + k + " is not a number");
        return ((Number) v).doubleValue();
    }
    static boolean bool(Map<String, Object> p, String k, boolean dflt) {
        Object v = p.get(k);
        if (v == null) return dflt;
        if (!(v instanceof Boolean)) throw new IllegalArgumentException("params." + k + " is not a boolean");
        return (Boolean) v;
    }

    JvectorIndex(int dim, int metric, String paramsJson, int threads) {
        this.dim = dim; this.metric = metric; this.threads = threads;
        Map<String, Object> p = Json.parseObject(paramsJson);
        sim = metric == 0 ? VectorSimilarityFunction.EUCLIDEAN : VectorSimilarityFunction.COSINE;
        repr = str(p, "repr", "full");
        if (!repr.equals("full") && !repr.equals("pq") && !repr.equals("ash")) throw new IllegalArgumentException("params.repr is full, pq or ash");
        // graph settings: the "typical start" of JVector's docs/tuning.md
        m = (int) num(p, "M", 32);
        beam = (int) num(p, "ef_construction", 100);
        overflow = (float) num(p, "overflow", 1.2);
        alpha = (float) num(p, "alpha", 1.2);
        pqM = (int) num(p, "pq_m", Math.max(1, dim / 8));
        pqClusters = (int) num(p, "pq_clusters", 256);
        ashBits = (int) num(p, "ash_bits", 2);
        ashDims = (int) num(p, "ash_dims", dim >= 128 ? dim / 2 / 64 * 64 : dim);
        cleanupPct = num(p, "cleanup_deleted_pct", 20);
        if (m < 2 || beam < 1 || pqM < 1 || pqM > dim || pqClusters < 2 || pqClusters > 256 || ashDims < 1 || ashDims > dim || ashBits < 1 || ashBits > 9)
            throw new IllegalArgumentException("a params value is out of range");
        pool = new ForkJoinPool(threads);
        // pq and ash train in bk_build. Rows added without one go into a float32 graph, as in JVector's streaming indexes before their training count.
        open(BuildScoreProvider.randomAccessScoreProvider(store, sim));
    }

    private void open(BuildScoreProvider bsp) {
        builder = GraphIndexBuilder.builder(bsp, dim, m).withBeamWidth(beam).withNeighborOverflow(overflow).withAlpha(alpha)
                .withSimdExecutor(pool).withParallelExecutor(pool).build();
        readers.clear(); // their searchers belong to the graph before
        idle.clear();
    }

    /** The code store and the builder over it, once the quantizer exists. */
    private void openCodes() throws IOException {
        builder.close(); // empty: nothing was added to the float32 builder
        if (repr.equals("pq")) {
            MutablePQVectors c = new MutablePQVectors(pq);
            codes = c;
            open(BuildScoreProvider.pqBuildScoreProvider(sim, c));
        } else {
            MutableASHVectors c = new MutableASHVectors(ash);
            codes = c;
            open(c.buildScoreProvider());
        }
    }

    private void train() throws IOException {
        if (repr.equals("pq")) {
            pq = ProductQuantization.compute(store, pqM, Math.min(pqClusters, store.size()), metric == 0, KMeansPlusPlusClusterer.UNWEIGHTED, pool, pool);
        } else {
            int encodedBits = AsymmetricHashing.HEADER_BITS + ashDims * ashBits;
            int optimizer = store.size() <= ashDims ? AsymmetricHashing.RANDOM : AsymmetricHashing.ITQ;
            ash = AsymmetricHashing.initialize(store, sim, optimizer, encodedBits, 1, ashBits, pool);
        }
        openCodes();
    }

    private void encode(int n) {
        if (codes == null) return;
        pool.submit(() -> IntStream.range(0, n).parallel().forEach(i -> { if (store.getVector(i) != null) codes.encodeAndSet(i, store.getVector(i)); })).join();
    }

    // ---- writes ----

    private VectorFloat<?> vec(FloatBuffer fb) throws Bk {
        float[] v = new float[dim];
        fb.get(v);
        double n2 = 0;
        for (float x : v) {
            if (!Float.isFinite(x)) throw new Bk(-1, "vector has a non-finite component");
            n2 += (double) x * x;
        }
        if (metric == 1 && n2 == 0) throw new Bk(-1, "zero vector under cosine");
        return VTS.createFloatVector(v);
    }

    private VectorFloat<?> vec(ByteBuffer b) throws Bk { return vec(b.order(ByteOrder.nativeOrder()).asFloatBuffer()); }

    void beginBuild(long n) throws Bk {
        if (built || store.size() > 0) throw new Bk(-5, "bk_build on a non-empty index");
        if (n > Integer.MAX_VALUE / 2) throw new Bk(-7, "too many rows");
        built = true;
        pendingRows = 0;
        buildNs = System.nanoTime();
    }

    /** A refused row leaves the handle empty, as it was: nothing is linked into the graph before endBuild. */
    void buildChunk(int count, ByteBuffer ids, ByteBuffer vecs) throws Bk {
        try {
            storeChunk(count, ids, vecs);
        } catch (Bk e) {
            live.clear();
            store.count = 0;
            pendingRows = 0;
            built = false;
            throw e;
        }
    }

    private void storeChunk(int count, ByteBuffer ids, ByteBuffer vecs) throws Bk {
        ids.order(ByteOrder.nativeOrder());
        FloatBuffer fb = vecs.order(ByteOrder.nativeOrder()).asFloatBuffer();
        for (int i = 0; i < count; i++) {
            long id = ids.getLong(i * 8);
            VectorFloat<?> v = vec(fb);
            if (id < 0 || live.putIfAbsent(id, pendingRows) != null) throw new Bk(id < 0 ? -1 : -3, "bad or duplicate id " + id);
            store.put(pendingRows++, id, v);
        }
    }

    /** Train (pq, ash), encode, then GraphIndexBuilder.build: every row added in parallel, then cleanup(). */
    void endBuild() throws Exception {
        if (pendingRows > 0) {
            if (!repr.equals("full")) { train(); encode(store.size()); }
            builder.build(store);
        }
        buildNs = System.nanoTime() - buildNs;
    }

    /** Drops the vectors of removed nodes that no running search can still reach. Under writeLock. */
    private void freeRemoved() {
        if (toFree.isEmpty()) return;
        long oldest = Long.MAX_VALUE;
        for (Reader r : readers) oldest = Math.min(oldest, r.since.get());
        while (!toFree.isEmpty() && toFree.peekFirst().epoch() <= oldest) for (int o : toFree.pollFirst().ords()) store.free(o);
    }

    void add(long id, ByteBuffer b) throws Exception {
        VectorFloat<?> v = vec(b);
        writeLock.lock();
        try {
            freeRemoved();
            if (live.containsKey(id)) throw new Bk(-3, "id " + id + " is live");
            int ord = store.size();
            if (ord >= Integer.MAX_VALUE / 2) throw new Bk(-7, "out of ordinals");
            store.put(ord, id, v);
            if (codes != null) codes.encodeAndSet(ord, v);
            builder.addGraphNode(ord, v);
            changed = true;
            live.put(id, ord);
            adds++;
        } finally { writeLock.unlock(); }
    }

    void remove(long id) throws Exception {
        writeLock.lock();
        try {
            freeRemoved();
            Integer ord = live.remove(id);
            if (ord == null) throw new Bk(-2, "id " + id + " is not live");
            store.markRemoved(ord);
            builder.markNodeDeleted(ord);
            changed = true;
            if (deadCount == dead.length) dead = Arrays.copyOf(dead, dead.length * 2);
            dead[deadCount] = ord;
            deadCount = deadCount + 1;
            removes++;
        } finally { writeLock.unlock(); }
    }

    // ---- search ----

    int search(ByteBuffer q, int k, double effort, ByteBuffer outIds, ByteBuffer outDist) throws Exception {
        VectorFloat<?> qv = vec(q);
        if (effort <= 0) throw new Bk(-1, "effort <= 0: this adapter has no default effort");
        int rerankK = (int) Math.min(Math.max(Math.ceil(effort), k), 1 << 20);
        OnHeapGraphIndex g = (OnHeapGraphIndex) builder.getGraph();
        if (g.size(0) == 0) return 0;
        Reader mine = idle.poll();
        if (mine == null) {
            mine = new Reader(new GraphSearcher(g));
            readers.add(mine);
        }
        GraphSearcher searcher = mine.searcher;
        mine.since.set(epoch.get()); // before the first read of the graph
        try {
            searcher.setView(g.getView());
            SearchResult r;
            try {
                SearchScoreProvider ssp;
                if (codes == null) ssp = DefaultSearchScoreProvider.exact(qv, sim, store);
                else {
                    ScoreFunction.ExactScoreFunction rerank = node -> sim.compare(qv, store.getVector(node));
                    ssp = new DefaultSearchScoreProvider(codes.precomputedScoreFunctionFor(qv, sim), rerank);
                }
                Bits accept = store.anyRemoved ? ord -> !store.removed(ord) : Bits.ALL;
                r = searcher.search(ssp, k, rerankK, Float.NEGATIVE_INFINITY, Float.NEGATIVE_INFINITY, accept);
            } finally { searcher.endSearch(); }
            outIds.order(ByteOrder.nativeOrder());
            outDist.order(ByteOrder.nativeOrder());
            int n = 0;
            for (SearchResult.NodeScore ns : r.getNodes()) {
                // removed while this search ran. An update is a removal and then a new ordinal, so this also keeps its id from being reported twice
                if (store.anyRemoved && store.removed(ns.node)) continue;
                long id = store.id(ns.node);
                // JVector's scores: 1 / (1 + d^2) for EUCLIDEAN, (1 + cos) / 2 for COSINE
                float dist = metric == 0 ? (float) Math.max(0.0, 1.0 / ns.score - 1.0) : (float) Math.max(0.0, 2.0 - 2.0 * ns.score);
                outIds.putLong(n * 8, id);
                outDist.putFloat(n * 4, dist);
                n++;
            }
            searches.increment();
            return n;
        } finally {
            mine.since.set(Long.MAX_VALUE);
            idle.add(mine);
        }
    }

    // ---- maintenance, stats, save, load, close ----

    /** GraphIndexBuilder.cleanup(): removes the marked nodes, repairs their neighbors, trims degrees, reconnects unreachable nodes. */
    void cleanup() {
        writeLock.lock();
        try {
            int n = deadCount;
            long t0 = System.nanoTime();
            builder.cleanup();
            long dt = System.nanoTime() - t0;
            cleanups++; cleanupNs += dt; maxCleanupNs = Math.max(maxCleanupNs, dt); cleanedNodes += n;
            // the epoch moves after the nodes are out of the graph: a search that starts from here on cannot reach them
            if (n > 0) toFree.add(new Removed(epoch.incrementAndGet(), Arrays.copyOf(dead, n)));
            deadCount = 0;
            changed = false;
        } finally { writeLock.unlock(); }
    }

    /**
     * On the second thread. cleanup() cannot be cut into slices of budget_us, so the call runs it whole, once the marked share reaches
     * params.cleanup_deleted_pct (0: never). Writes wait for it; searches run beside it, as JVector's TestConcurrentReadWriteDeletes does.
     */
    int maintain() {
        // a search that outlasted the last write left its vectors retired: drop them here too, or read-only traffic would keep them
        if (writeLock.tryLock()) {
            try { freeRemoved(); } finally { writeLock.unlock(); }
        }
        int d = deadCount;
        if (cleanupPct <= 0 || d == 0 || d * 100.0 < cleanupPct * builder.getGraph().size(0)) return 0;
        cleanup();
        return 1;
    }

    String stats() {
        Runtime rt = Runtime.getRuntime();
        long gcMs = 0, gcN = 0;
        for (GarbageCollectorMXBean g : ManagementFactory.getGarbageCollectorMXBeans()) { gcMs += Math.max(0, g.getCollectionTime()); gcN += Math.max(0, g.getCollectionCount()); }
        OnHeapGraphIndex g = (OnHeapGraphIndex) builder.getGraph();
        int nodes = g.size(0);
        long graphBytes = g.ramBytesUsed();
        long codeBytes = codes == null ? 0 : codes.ramBytesUsed();
        long vectorBytes = (long) nodes * dim * 4;
        int codeBits = codes == null ? 32 : repr.equals("pq") ? 8 : ashBits;
        StringBuilder b = new StringBuilder("{");
        b.append("\"library\":\"jvector 4.1.0-rc.2\",\"repr\":\"").append(repr).append("\",\"code_bits\":").append(codeBits)
         .append(",\"code_bytes_per_vector\":").append(codes == null ? dim * 4 : repr.equals("pq") ? pqM : (AsymmetricHashing.HEADER_BITS + ashDims * ashBits + 7) / 8)
         .append(",\"M\":").append(m).append(",\"ef_construction\":").append(beam).append(",\"overflow\":").append(overflow).append(",\"alpha\":").append(alpha);
        b.append(",\"heap_used_mb\":").append((rt.totalMemory() - rt.freeMemory()) >> 20).append(",\"heap_max_mb\":").append(rt.maxMemory() >> 20)
         .append(",\"heap_committed_mb\":").append(rt.totalMemory() >> 20).append(",\"gc_time_ms\":").append(gcMs).append(",\"gc_count\":").append(gcN);
        b.append(",\"jvm\":\"").append(System.getProperty("java.vendor.version", System.getProperty("java.version"))).append("\",\"jvm_args\":\"")
         .append(String.join(" ", ManagementFactory.getRuntimeMXBean().getInputArguments()).replace("\\", "/").replace("\"", "'"))
         .append("\",\"vector_provider\":\"").append(VectorizationProvider.getInstance().getClass().getSimpleName())
         .append("\",\"native_isa\":\"").append(isa()).append('"');
        b.append(",\"graph_nodes\":").append(nodes).append(",\"live_ids\":").append(live.size()).append(",\"marked_deleted\":").append(deadCount)
         .append(",\"ordinals\":").append(store.size()).append(",\"average_degree\":").append(nodes == 0 ? 0 : Math.round(g.getAverageDegree(0) * 10) / 10.0)
         .append(",\"max_level\":").append(g.getMaxLevel());
        b.append(",\"graph_bytes\":").append(graphBytes).append(",\"code_bytes\":").append(codeBytes).append(",\"vector_bytes\":").append(vectorBytes)
         .append(",\"bytes_held\":").append(graphBytes + codeBytes + vectorBytes);
        b.append(",\"cleanup_deleted_pct\":").append(cleanupPct).append(",\"cleanups\":").append(cleanups).append(",\"cleanup_ms\":").append(cleanupNs / 1_000_000)
         .append(",\"cleanup_max_ms\":").append(maxCleanupNs / 1_000_000).append(",\"cleaned_nodes\":").append(cleanedNodes);
        b.append(",\"warmup_ms\":").append(BkJvector.warmupMs).append(",\"warmup_error\":\"").append(BkJvector.warmupError).append('"')
         .append(",\"build_s\":").append(buildNs / 1e9).append(",\"adds\":").append(adds).append(",\"removes\":").append(removes)
         .append(",\"searches\":").append(searches.sum()).append(",\"build_threads\":").append(threads).append(",\"search_threads\":1}");
        return b.toString();
    }

    /** The instruction set tier the native kernels picked, or empty when the provider is not the native one. */
    private static String isa() {
        try {
            Object u = VectorizationProvider.getInstance().getVectorUtilSupport();
            java.lang.reflect.Method mm = u.getClass().getMethod("getActiveIsa");
            mm.setAccessible(true);
            return String.valueOf(mm.invoke(u));
        } catch (Throwable t) { return ""; }
    }

    /**
     * cleanup() when something changed since the last one, then a directory with the graph in JVector's in-memory save format (OnHeapGraphIndex.save, which GraphIndexBuilder.load reads back into a
     * graph that takes writes; the on-disk index format of JVector cannot be changed after it is written), the vectors and ids by ordinal, and the
     * quantizer. The codes are encoded again at load.
     */
    void save(String path) throws Exception {
        Path dst = Path.of(path);
        if (Files.exists(dst)) throw new Bk(-6, "path exists: " + path);
        if (changed) cleanup();
        freeRemoved();
        Files.createDirectories(dst);
        int nodes = builder.getGraph().size(0);
        try (FileChannel ch = FileChannel.open(dst.resolve("rows.bin"), StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
            ByteBuffer b = ByteBuffer.allocate(Math.max(1 << 20, 12 + dim * 4)).order(ByteOrder.LITTLE_ENDIAN);
            b.putInt(MAGIC).putInt(dim).putInt(metric).putInt(repr.equals("full") ? 0 : repr.equals("pq") ? 1 : 2).putInt(store.size()).putInt(live.size());
            for (Map.Entry<Long, Integer> e : live.entrySet()) {
                if (b.remaining() < 12 + dim * 4) { b.flip(); while (b.hasRemaining()) ch.write(b); b.clear(); }
                int ord = e.getValue();
                b.putInt(ord).putLong(e.getKey());
                VectorFloat<?> v = store.getVector(ord);
                for (int i = 0; i < dim; i++) b.putFloat(v.get(i));
            }
            b.flip();
            while (b.hasRemaining()) ch.write(b);
        }
        if (codes != null) {
            try (BufferedRandomAccessWriter w = new BufferedRandomAccessWriter(dst.resolve("quantizer.bin"))) {
                if (pq != null) pq.write(w, OnDiskGraphIndex.CURRENT_VERSION);
                else ash.write(w, OnDiskGraphIndex.CURRENT_VERSION);
            }
        }
        if (nodes > 0) {
            try (BufferedRandomAccessWriter w = new BufferedRandomAccessWriter(dst.resolve("graph.bin"))) {
                ((OnHeapGraphIndex) builder.getGraph()).save(w);
            }
        }
    }

    void load(String path) throws Exception {
        Path src = Path.of(path);
        int ordinals;
        try (FileChannel ch = FileChannel.open(src.resolve("rows.bin"), StandardOpenOption.READ)) {
            ByteBuffer b = ByteBuffer.allocate(Math.max(1 << 20, 12 + dim * 4)).order(ByteOrder.LITTLE_ENDIAN);
            b.limit(0); // nothing read yet
            fill(ch, b, 24);
            if (b.getInt() != MAGIC) throw new Bk(-6, "not a saved index: " + path);
            int d = b.getInt(), me = b.getInt(), rp = b.getInt();
            if (d != dim || me != metric || rp != (repr.equals("full") ? 0 : repr.equals("pq") ? 1 : 2))
                throw new Bk(-1, "the saved index has dimension " + d + ", metric " + me + ", repr " + rp);
            ordinals = b.getInt();
            int rows = b.getInt();
            float[] v = new float[dim];
            for (int r = 0; r < rows; r++) {
                fill(ch, b, 12 + dim * 4);
                int ord = b.getInt();
                long id = b.getLong();
                for (int i = 0; i < dim; i++) v[i] = b.getFloat();
                store.put(ord, id, VTS.createFloatVector(v.clone()));
                live.put(id, ord);
            }
        }
        if (ordinals > store.size()) store.count = ordinals;
        built = true;
        if (Files.exists(src.resolve("quantizer.bin"))) {
            try (SimpleReader in = new SimpleReader(src.resolve("quantizer.bin"))) {
                if (repr.equals("pq")) pq = ProductQuantization.load(in);
                else ash = AsymmetricHashing.load(in);
            }
            openCodes();
            encodeLive();
        }
        if (Files.exists(src.resolve("graph.bin"))) {
            try (SimpleReader in = new SimpleReader(src.resolve("graph.bin"))) { builder.load(in); }
            changed = true;
        }
    }

    private void encodeLive() {
        pool.submit(() -> live.values().parallelStream().forEach(o -> codes.encodeAndSet(o, store.getVector(o)))).join();
    }

    /** Refills the buffer until it holds at least `need` bytes to read. */
    private static void fill(FileChannel ch, ByteBuffer b, int need) throws IOException {
        if (b.remaining() >= need) return;
        b.compact();
        while (b.position() < need) if (ch.read(b) < 0) throw new IOException("the saved index is cut short");
        b.flip();
    }

    void close() {
        try { if (builder != null) builder.close(); } catch (Throwable ignored) { }
        readers.clear();
        idle.clear();
        pool.shutdown();
    }
}
