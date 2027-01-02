# Cohere and SIFT under the same load

[Results](https://github.com/humemai/streaming-vector-bench/blob/main/results/paired/README.md)

This page and `kit/` describe the series with [equal settings for every library](https://github.com/humemai/streaming-vector-bench/issues/930). The results linked above used other settings. [The 27.1.0 copy of this page](https://github.com/humemai/streaming-vector-bench/blob/27.1.0/docs/paired.md) has their method and reproduces them.

[Study #900](https://github.com/humemai/streaming-vector-bench/issues/900) compares libraries at 100K and 1M live rows. Cohere uses 768-dimensional text embeddings and cosine distance. BIGANN SIFT uses 128-dimensional image descriptors and squared L2. Compare libraries within each dataset, size, and workload. Both the data and the distance function change between datasets.

The [26.12.0 measurements](method.md) belong to a separate Cohere study. Exclude release runs and pilots from this comparison.

## What counts

- For each library, dataset, and size, require **three valid runs of each workload**. All six must finish with **scheduled search p99 at most 100 ms** in every run. Report each workload's median and range. Repeats 1, 2, and 3 use [seeds](#workload-length) 3, 4, and 5, the same for every library, so each repeat has its own operation sequence and exact answers. Variation alone never triggers more runs.
- Stop that combination at its first counted failure. Record the reason and mark remaining attempts skipped. The [static test](#read-the-report) still gets three readings for each workload, from static-only runs that stop before the stream. Failures include exceeding the latency limit, crashing, exhausting the memory budget, or returning a repeated, invalid, or deleted ID during a stream search. Apply the same rules to the separate FAISS scan reference.
- Check [machine interference](#validate-parallel-runs) before counting an early stop. Save the evidence and replace only invalid attempts. Investigate an interruption without a result before classifying it.
- [Recall@10 of 0.955](#settings-and-search-effort) guides tuning, a margin of 0.005 over the 0.95 target. Report later recall drops. Score against exact neighbors of the current live rows on 1,000 separate queries.

## Operation mix

The driver schedules one ordered stream. Target shares include the delete burst. Seeded draws give small variations around them.

| Test | Search | Add | Update | Delete | How rows change |
| --- | ---: | ---: | ---: | ---: | --- |
| Growth (`write` labels) | 20% | 40% | 20% | 20% | Replace a random row's vector with a fresh one. Delete a random live row. |
| Sliding window (`aging` labels) | 20% | 30% | 20% | 30% | Pick a random live ID and move its vector 10% to 30% toward a fresh one. Keep its original place in the queue. Delete the oldest ID first. |

[VStream, section 6.1.4](https://www.vldb.org/pvldb/vol18/p1593-gao.pdf#page=8) simulates one query, three inserts, and one delete. Growth replaces one insert with a same-ID update. The window keeps the same search and update shares and splits the rest equally between adds and deletes. When full, each add triggers a delete. Halfway through, the driver deletes the oldest tenth in a burst, then refills the window.

The [workloads](https://github.com/humemai/streaming-vector-bench/issues/919) also differ in arrival order, edit size, and duration. A ranking change cannot isolate deletion order.

## Workload length

**Growth** stops at the first multiple of ten operations where obsolete versions would reach 25% without cleanup. Divide updates plus deletes by initial rows plus adds plus updates. This sets a common duration regardless of how each index reclaims space. [Qdrant Edge](https://github.com/qdrant/qdrant/blob/59dc45d1027ff33546093a6448b28a53d719544b/lib/edge/src/edge_shard/optimize.rs#L310-L339) tests 250 deletions in 1,000 points to cross a 20% threshold. Our [shorter trace](https://github.com/humemai/streaming-vector-bench/commit/d676a0c057c81c4d1ffa4ee214a9f38ea9e8a969) ended at 18.7% and missed a rebuild. The model describes the whole collection, while [Qdrant's optimizer](https://qdrant.tech/documentation/ops-optimization/optimizer/) considers individual segments.

**Sliding window** runs through one full replacement, as in [IP-DiskANN](https://arxiv.org/abs/2502.13826). Stop at the first multiple of ten with every original ID expired and the initial live count restored. This replaces five extra rows at 100K and one extra row at 1M. Check recall when the window first refills after the burst. `settle_ops` counts operations from the end of the burst to that checkpoint.

Both lengths follow from the operation sequence, so each seed has its own. The refill column counts operations after the burst.

| Size | Workload | Seed | Operations | Searches | First disqualifying slow search | Refill after burst (ops) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 100K | Growth | 3 | 100,110 | 19,987 | 201 | N/A |
| 100K | Growth | 4 | 99,770 | 19,780 | 199 | N/A |
| 100K | Growth | 5 | 100,450 | 20,177 | 203 | N/A |
| 100K | Sliding window | 3 | 332,910 | 66,339 | 664 | 23,078 |
| 100K | Sliding window | 4 | 333,590 | 66,356 | 665 | 23,302 |
| 100K | Sliding window | 5 | 333,180 | 66,734 | 668 | 23,440 |
| 1M | Growth | 3 | 999,380 | 198,973 | 1,991 | N/A |
| 1M | Growth | 4 | 1,002,200 | 200,434 | 2,005 | N/A |
| 1M | Growth | 5 | 1,002,090 | 199,990 | 2,001 | N/A |
| 1M | Sliding window | 3 | 3,333,280 | 666,343 | 6,664 | 233,934 |
| 1M | Sliding window | 4 | 3,332,600 | 666,428 | 6,665 | 232,198 |
| 1M | Sliding window | 5 | 3,333,060 | 667,062 | 6,672 | 233,661 |

## Rate and search latency

Schedule **500 mixed operations per second**, one every 2 ms. The [VectorDBBench leaderboard](https://zilliz.com/vdbbench-leaderboard) inspired the rate. Its Cohere test inserts 500 rows per second with separate searches. Here the rate covers all four operations. Each call waits for the previous one to return. Recall checks pause the schedule. The delete burst runs back to back and is measured separately.

[AIMultiple](https://aimultiple.com/open-source-vector-databases) uses a 100 ms p99 budget. Here it applies only to stream searches, from scheduled arrival to completion. A slow write can delay later searches. There is no separate lag cutoff.

For N planned searches, subtract the zero-based rank `round(0.99 × (N − 1))` (ties up) from N. This is the first disqualifying count of searches **over** 100 ms. Stop as soon as the count is reached, when even perfect remaining searches cannot rescue the run. A prefix p99 alone could reject a run that would recover. The driver option `--search-p99-limit-us 100000` applies this rule and replaces `--max-lag-s`. Giving both is an error. The kit passes it when `SEARCH_P99_LIMIT_US` is set.

## Settings and search effort

[`kit/settings.tsv`](https://github.com/humemai/streaming-vector-bench/blob/main/kit/settings.tsv) holds one line per library, with the source of its link count above it. All of them follow the same rules.

- 32-bit float vectors and index. No compressed codes and no rescoring.
- At most 32 links per vector on the bottom layer of a graph. Libraries that double M there get M 16.
- Build effort 100 (`ef_construction` or the library's name for it).
- ScaNN has no graph. It gets a fixed tree of about the square root of the initial rows (316 at 100K, 1,000 at 1M) with float32 leaves.
- The reference is an exhaustive scan of float32 vectors.
- Delete and cleanup behaviour is each library's own setting.

Qdrant Edge is told to build with HNSW, because its default builds large segments with PiPNN, which does not use `ef_construct`.

Not every library can follow these exactly. NGT's graph has no maximum degree and no build beam: `edges` 16 gives a mean degree of about 32, and `epsilon_build` stays at 0.1. Lance may add one link beyond 32 to reach an otherwise unreachable row. DiskANN3 and SVS prune a full row of 32 links down to 28. RaBitQ-Library stores only compressed codes and is left out.

1. After each build on the initial rows, the driver tries the effort grid on 1,000 tuning queries and bisects to the lowest effort that reaches recall@10 of 0.955. The effort then stays fixed for the stream. Neither latency nor held-out recall selects it.
2. If no effort reaches 0.955, the driver takes the lowest effort within 0.002 of the best recall, and at least 0.95 when the best is. The report keeps such a case and shows its tuning recall.
3. Save input fingerprints, settings, hashes of the driver and adapter, and each tuning sweep. `kit/paired.py` refuses a counted run whose stored form or reported build values differ from its settings, or whose sweep does not replay.

## Process limits

The driver, library, and background work share one memory ceiling. For Lucene and JVector, leave `-Xms` unset and use the larger [previous heap ceiling](fairness.md#what-is-not-equal) at each size. JVector previously exhausted 8 GiB at 1M.

| Size | JVM options for both bridges | Whole process, both workloads |
| --- | --- | --- |
| 100K | `-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 8 GiB |
| 1M | `-Xmx12g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 22 GiB |

Set both `BK_LUCENE_JVM_OPTS` and `BK_JVECTOR_JVM_OPTS` to the exact string for the size. Check `jvm_args` at load and end. If unavailable, verify the override hash in `env.txt`.

Share CPUs 0–7 on EX63 across **at most four concurrent runs**. Finish 100K before 1M. Use one scheduler across datasets and workloads. Rotate the order across repeats, separate memory-heavy builds, and allow only one active attempt per library, dataset, and size. Check CPU pressure and available RAM including mapped files and warm rows before filling a slot.

### Threads and memory

Pass `--threads 2` and leave library pools at their defaults. Each job gets [200 ms of CPU time per 100 ms](https://docs.kernel.org/admin-guide/cgroup-v2.html) across all threads. It can briefly use more than two cores. Quota throttling counts in the result.

Use a fresh cgroup per job. Verify affinity, `cpu.max`, `memory.max`, `memory.swap.max`, and parent limits. Record changes in CPU usage, periods, and throttling from `cpu.stat`. Keep `memory.peak` separate from library RSS because it includes the driver and charged file cache. Check supervisor and OOM logs if a kill prevents the final snapshot.

### Validate parallel runs

Before scoring each size, alternate three solo Cohere hnswlib growth controls with three matching controls in groups of four. Keep settings, binary, seed, data, and resources fixed. If qualification varies, stop and investigate, then repeat at lower concurrency for the whole group. Keep controls out of the scores.

[The sharing pilot](https://github.com/humemai/streaming-vector-bench/issues/916) found every shared p99 above the solo range. All controls qualified. These results describe shared-host performance. Report each control's scheduled p99, medians and ranges, the shared-to-solo median ratio, and actual overlap from scheduler timestamps for controls and scored runs.

Log CPU waits, heat, memory traffic (GiB/s), disk traffic (MiB/s), I/O pressure, major faults, sampling intervals, and missing readings. Host peaks alone cannot invalidate a run. Recheck controls if hardware or configuration changes. Keep results from different hosts separate.

Apply the [machine rules](method.md#when-a-run-does-not-count) with the shared limits above. Check for over 5% thermal throttling, input residency below 99.5%, and excess concurrency. Invalidate for disk interference if more than one in 1,000 observed searches took over 2 ms and incurred a major fault. This covers one arrival interval and a tenth of the p99 tail. In a static-only run, the observed searches are those of its static test. A static test is also judged alone, in a timed run too: the driver reads the throttling counter around its timed searches, and a reading over 5% or over the disk rule is replaced by a static-only run. Include short prefixes and investigate repeated exclusions. Count the attempt despite disk faults if the program failed, a deleted ID came back, or the job reached its own memory ceiling (`memory.events` shows a positive `max`, even without an OOM kill).

## Read the report

- **Initial p99** is the static test: it times the 3,000 queries that the stream asks, once each after a warm pass, on the new index before any write. Initial recall is scored on the 1,000 held-out queries. Later recall checkpoints use a shorter latency sample. Mean recall includes the initial checkpoint.
- The **static test** table lists every static reading, also for libraries that failed, with the number of readings.
- **Call p99** times the search itself during the stream. **Scheduled p99** includes waiting behind earlier calls. Only scheduled p99 determines latency qualification.
- **Start memory** is read inside the timed run, after the static test and before the first write, once freed allocator memory has been returned. **Peak and end memory** subtract the driver baseline once from total RSS and include caller-held vectors the library needs. Peak covers load, save, stream, and final work. The tuning sweep is excluded. End follows a request to release unused allocator memory. File-backed memory can fall as anonymous memory grows, so adding positive increases can overstate the total. [Release end memory differed](https://github.com/humemai/streaming-vector-bench/issues/899).

## Reproduce the comparison

Use Bash from the repository root with the [Linux tools and hardware requirements](method.md#machine-and-tools). The paired reporter checks the EX63 CPU mask. Use separate directories for each dataset and size.

### Prepare the data

- **Cohere** (`KIT_METRIC=cos`). Download the [Wikipedia prefix and queries](method.md#get-the-vectors). Use those files with the paired driver below.
- **SIFT** (`KIT_METRIC=l2`). Save bytes 0 through 1,280,000,007 of the [BIGANN base](https://dl.fbaipublicfiles.com/billion-scale-ann-benchmarks/bigann/base.1B.u8bin) as `base_prefix10M.u8bin` and the full [queries](https://dl.fbaipublicfiles.com/billion-scale-ann-benchmarks/bigann/query.public.10K.u8bin) as `query.public.10K.u8bin`. Keep the headers. The converter verifies both hashes and widens bytes to FP32 without scaling. Allow 5.2 GB on a filesystem with hard links.

```bash
uv run --no-project python -I kit/sift.py base_prefix10M.u8bin query.public.10K.u8bin "$HOME/sift-data"
```

Use the first 5,000 queries, reserving 500–1,499 for tuning and 3,000–3,999 for scoring (zero-based). The rest supply stream searches. Generate fresh truth for each dataset, size, and workload. SIFT recall uses exact top-ten IDs with ties broken by smaller ID.

### Build the drivers

Use Rust 1.101.0. The scoring driver is built from the checkout that holds the kit, so that both write and read the same result format (the published 27.1.0 tables used commit `9dae2df157ba6e02f3f6c6ef98dccc354614b80f` with the kit of that release). Fetch the pinned tuner commit with `git fetch origin <commit>` if needed. The [calibration driver](https://github.com/humemai/streaming-vector-bench/pull/922) stops after tuning. Use the same scoring binary for truth, conformance, and every timed run. Record both hashes.

```bash
build_driver() (
  set -eo pipefail
  mkdir "$1"
  git archive "$2" driver | tar -xf - -C "$1"
  cd "$1"
  unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CARGO_BUILD_RUSTFLAGS
  export RUSTUP_TOOLCHAIN=1.101.0 CARGO_TARGET_DIR="$PWD/target"
  rustc -Vv > driver-compiler.txt
  cargo build --manifest-path driver/Cargo.toml --release --locked
  sha256sum target/release/streaming-bench > driver.sha256
)
build_driver paired-driver "$(git rev-parse HEAD)"
build_driver tuner 955ff358c39d353da1c9a7cc2bd3571592f0c722
export PAIRED_DRIVER="$PWD/paired-driver/target/release/streaming-bench"
```

### Prepare a kit

Use a fresh kit for each dataset, size, and adapter revision. The kit builds the adapters from that revision and runs the scoring binary pinned above.

Set `KIT_DATA` to the vector directory, `KIT_WORK` to a fresh directory on disk per kit, and `KIT_JDK` and `BK_JDK` to JDK 25. In every terminal, export these paths, `KIT_METRIC`, the [JVM options](#process-limits), and the absolute `PAIRED_DRIVER` path. Run the environment block below, including `KIT_MATCHED=1`. Start without `KIT_SRC`, `KIT_SETTINGS`, `KIT_ANY_*`, or stream length overrides.

```bash
export KIT_REPO="$PWD" KIT_MATCHED=1 KIT_CORE_write=p KIT_CORE_aging=p
unset _JAVA_OPTIONS JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS
unset OMP_NUM_THREADS OMP_MAX_ACTIVE_LEVELS OMP_THREAD_LIMIT RAYON_NUM_THREADS LANCE_CPU_THREADS
unset OPENBLAS_NUM_THREADS OPENBLAS_DEFAULT_NUM_THREADS MKL_NUM_THREADS LANCE_IO_THREADS TOKIO_WORKER_THREADS
unset OMP_NESTED OMP_PLACES OMP_PROC_BIND GOMP_CPU_AFFINITY KMP_AFFINITY

prepare_kit() (
  set -eo pipefail
  dir=$1
  commit=$(git rev-parse --verify "$2^{commit}")
  mkdir -p "$(dirname "$dir")"
  mkdir "$dir"
  cp kit/{*.py,config.env,sums.sh} "$dir/"
  cp "$3" "$dir/settings.tsv"
  sed 's|^D=.*|D="${PAIRED_DRIVER:?export the absolute driver path}"|' kit/run_ab.sh > "$dir/run_ab.sh"
  bash -n "$dir/run_ab.sh"
  sed -i -e "s/^COMMIT=.*/COMMIT=$commit/" -e 's/^RATE=.*/RATE=500/' \
    -e 's/^SEARCH_P99_LIMIT_US=.*/SEARCH_P99_LIMIT_US=100000/' \
    -e "s/^P99_DRIVER_SHA256=.*/P99_DRIVER_SHA256=$(cut -d' ' -f1 paired-driver/driver.sha256)/" "$dir/config.env"
  cd "$dir"
  bash sums.sh
  sha256sum -c SHA256SUMS
)
```

For example, prepare the SIFT 1M kit from your checkout:

```bash
prepare_kit paired/sift/1m/kit HEAD kit/settings.tsv
```

### Check recall without scoring

First run `OUT=build`, `OUT=data`, `OUT=truth-1m`, and `OUT=smoke` with `bash <kit>/run_ab.sh` (use `truth-100k` at 100K). Then run `tuner/target/release/streaming-bench run` with the arguments of a growth run (adapter, parameters, effort grid, data, and truth files), plus `--calibrate-only 1 --target 0.955`. It stops after the effort sweep, with the build's recall and the effort it would use. These runs and smoke runs never count as scored attempts.

### Run and report

Run the build, data, truth, and smoke steps above if this kit has not had them. `OUT=truth-1m` makes the aging pool and exact answers of all three seeds. Start `OUT=keep-1m bash <kit>/run_ab.sh` in another terminal for each active kit (use `keep-100k` at 100K). It holds the rows of all three seeds, each with its own aging pool. `keep-1m-r2` holds those of one repeat, where memory is short. Wait for residency checks before the [controls](#validate-parallel-runs). Restart each keeper when it expires (12 hours by default). Use `OUT=order` for rotation only.

```bash
measure() {
  local kit=$1 label=$2 memory
  case "$label" in
    *-100k-write-[rs]*|*-100k-aging-[rs]*) memory=8 ;;
    *-1m-write-[rs]*|*-1m-aging-[rs]*) memory=22 ;;
    *) return 2 ;;
  esac
  systemd-run --user --scope -p AllowedCPUs=0-7 -p CPUQuota=200% -p CPUQuotaPeriodSec=100ms \
    -p "MemoryMax=${memory}G" -p MemorySwapMax=0 \
    env OUT="$label" bash -c '
      set -eu
      cg=/sys/fs/cgroup$(sed -n "s/^0:://p" /proc/self/cgroup)
      log=$(mktemp "$1/$OUT.resources.XXXXXXXX")
      snapshot() {
        date -u +%s.%N
        cat "$cg/cpu.stat" "$cg/memory.events"
        if test -r "$cg/memory.peak"; then cat "$cg/memory.peak"; fi
      }
      trap : TERM
      snapshot > "$log"
      trap "snapshot >> \"\$log\"" EXIT
      bash "$1/run_ab.sh"
    ' bash "$kit"
}
```

Pass all compatible result directories for one dataset and size to `next`. SIFT uses `results-l2` and Cohere uses `results`. The labels are alternatives. Check active jobs before calling `measure <kit> <label>` and check again after each attempt. The kit maps `write` to growth and `aging` to the sliding window. A label ending in `-r2` is the timed run of repeat 2. `-s2` is its static-only run, which `next` offers after a failure, or when the disk rule rejected the static reading of a timed run.

```bash
uv run --no-project python kit/paired.py next --dataset sift --size 1m paired/sift/1m/*/results-l2
uv run --no-project python kit/paired.py report --dataset sift --size 1m paired/sift/1m/*/results-l2
```

Check `RAN`, logs, resource counters, and overlap after each attempt. Archive invalid attempts with the reason before replacement. Include an archive in reporter inputs only if every attempt in it failed the final heat check. Keep other machine exclusions separate, even if they have a `RAN` marker. Never retry a counted failure.
