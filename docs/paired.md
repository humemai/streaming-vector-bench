# Cohere and SIFT under the same load

[Study #900](https://github.com/humemai/streaming-vector-bench/issues/900) uses fresh indexes to test a growing collection and a sliding window at 100K and 1M live rows. Cohere uses 768-dimensional text embeddings and cosine distance. BIGANN SIFT uses 128-dimensional image descriptors and squared L2. A change in ranking may reflect the data, the metric, or the library's implementation of that metric. Compare libraries within each dataset, size, and workload.

The [26.12.0 results](https://github.com/humemai/streaming-vector-bench/releases/tag/26.12.0) remain a separate Cohere study at 300 operations per second. Its [repeat rule](method.md#repeats) and fixed Java heaps apply only to that release. No old run contributes to the new medians.

## What counts

- Each library gets three fresh runs of [each workload](#operation-mix). Only a library that finishes all six with scheduled search p99 at most 100 ms in each run gets numbers for that dataset and size. Show the median and minimum to maximum of each set of three. Three observations give a middle value and show the observed variation. The range is not a confidence interval. A wide spread never triggers a fourth or fifth run.
- Stop scheduling that library at that size on that dataset after the first counted early stop, crash, memory-limit failure, or stream search that returns a repeated, invalid, or deleted ID. Checkpoint queries measure recall separately. Keep the failed attempt visible and mark unrun labels as skipped. A failure at 1M leaves 100K and the other dataset unaffected. Apply the same rule to the separately listed FAISS scan over 8-bit codes.
- Replace only attempts invalidated by the [machine rules](method.md#when-a-run-does-not-count). Save the reason and the evidence before retrying the same label. The 5% threshold is for thermal throttling during measured time. Check row residency (at least 99.5%) and searches over 2 ms with a major page fault (more than one in 1,000). Check this before counting an early stop. A slow stream interrupted by disk interference is invalid. The disk rule never excuses a crash, a run that hit its own memory ceiling, or a returned deleted ID. Host averages alone cannot establish interference.
- [Calibrate search effort](method.md#the-search-effort) after each build on the 1,000 tuning queries. The 0.97 recall@10 target guides effort selection. A subsequent drop in recall stays in the results. Score on 1,000 separate queries against exact neighbors of the current live rows. The scan reference does not supply the exact answers.

## Operation mix

Both workloads target one search and one update of a stored vector per five operations. The other three operations determine whether the collection grows or stays near its starting size. The percentages describe the full trace, including deletes in the burst. The seeded draws give small variations around these targets.

| Test | Search | Add | Update | Delete | How rows change |
| --- | ---: | ---: | ---: | ---: | --- |
| Growth (`write` labels) | 20% | 40% | 20% | 20% | Replace a random row's vector with a fresh one. Delete a random live row. |
| Sliding window (`aging` labels) | 20% | 30% | 20% | 30% | Pick a random live ID and move its vector 10% to 30% toward a fresh one. Keep its original place in the queue. Delete the oldest ID first. |

[VStream, section 6.1.4](https://www.vldb.org/pvldb/vol18/p1593-gao.pdf#page=8) simulates one query, three inserts, and one delete. Growth turns one of those inserts into a same-ID update. The window keeps the same target shares of searches and updates and divides the rest equally between adds and deletes. When the window is full, an add triggers a delete. Halfway through, a burst deletes the oldest tenth before the window refills. The driver draws two searches, two updates, and three adds per seven choices on average. Counting the three corresponding deletes gives ten operations.

These are synthetic scenarios. They also differ in arrival order, edit size, and duration. A change in ranking cannot identify the effect of deletion order alone. [The amendment](https://github.com/humemai/streaming-vector-bench/issues/919) followed the start of the earlier 100K series. Discard its qualifications and failures and repeat the controls for the new mixes.

## Workload length

The growth stream ends at the first multiple of ten operations where obsolete versions would reach 25% in an index without cleanup. Divide updates plus deletes by initial rows plus adds plus updates. Every adapter sees the same sequence even if it immediately reuses storage. [Qdrant Edge's vacuum test](https://github.com/qdrant/qdrant/blob/59dc45d1027ff33546093a6448b28a53d719544b/lib/edge/src/edge_shard/optimize.rs#L310-L339) deletes 250 of 1,000 points to cross a 20% cleanup threshold. This provides an independent precedent for testing beyond 20%. Our [driver audit](https://github.com/humemai/streaming-vector-bench/commit/d676a0c057c81c4d1ffa4ee214a9f38ea9e8a969) found that a shorter stream ended at 18.7% and missed a 20% rebuild trigger.

The 25% endpoint sets the length of the growth test. It gives the index time to respond after the model crosses 20%. [Qdrant's optimizer](https://qdrant.tech/documentation/ops-optimization/optimizer/) considers actual deletions within individual segments. Our model counts obsolete versions across the whole collection. It cannot predict when any library will reclaim space and has no bearing on whether a run qualifies.

For the sliding window, run until all original IDs have expired and the live count is back at its starting value, rounded to the first qualifying multiple of ten for the checkpoint schedule. This allows 5 extra replacements at 100K and 1 at 1M. [IP-DiskANN](https://arxiv.org/abs/2502.13826) also measures a full window replacement. This study adds updates and a burst of deletes. After the burst, score the first operation that restores the initial live count. The field `settle_ops` counts operations from the end of the burst to that refill.

| Size | Workload | Operations | Searches | First disqualifying slow search | Refill after burst (ops) |
| --- | --- | ---: | ---: | ---: | ---: |
| 100K | Growth | 100,110 | 19,987 | 201 | N/A |
| 100K | Sliding window | 332,910 | 66,339 | 664 | 23,078 |
| 1M | Growth | 999,380 | 198,973 | 1,991 | N/A |
| 1M | Sliding window | 3,333,280 | 666,343 | 6,664 | 233,934 |

These counts come from seed 3. Regenerate the window pools and both sets of exact answers for each dataset. Exclude every pilot, including the earlier 500 operations/s runs. No pilot failure disqualifies a library.

## Rate and search latency

[AIMultiple](https://aimultiple.com/open-source-vector-databases) compares throughput under a 100 ms p99 budget. Here each valid run must have **search p99 at most 100 ms** measured from scheduled arrival through completion. A search at exactly 100 ms still qualifies. Only stream searches count. A slow write can delay later searches.

For a trace with N planned searches, the scorer uses the zero-based rank `round(0.99 × (N − 1))`, with ties rounded up. Subtract that rank from N to get the first disqualifying count above 100 ms. The driver stops as soon as that count is reached. Checking the p99 of a prefix would incorrectly stop a run that could recover. The driver records `planned_searches`, `search_p99_limit_us`, `p99_stopped`, and `max_lag_s`. The paired driver records `max_lag_s` as `null`. Search p99 is the only latency criterion. The paired driver reports recall and the slowest operation without applying the standalone thresholds to `meets_limits`. A long write matters through the delay it adds to subsequent searches. An individual delay has no separate cutoff.

Each run schedules **500 mixed operations per second** across searches, adds, updates, and deletes. The [Zilliz VectorDBBench streaming leaderboard](https://zilliz.com/vdbbench-leaderboard) inspired the choice of 500. Its Cohere-10M test inserts 500 rows per second while searches run separately. Here a single ordered stream schedules one operation every 2 ms, even when the previous call takes longer. This rate tests whether a library keeps up with this particular mix.

Recall checks pause the schedule. The sliding window's back-to-back delete burst is measured separately. The driver applies every write in order because skipping one would change the expected neighbors. A stalled process that never returns needs investigation. An interruption without a valid result does not establish a p99 failure.

## Settings and resources

### Precision and rescoring

A search can find candidates using short codes and then rank them again with more precise vectors. That second pass can improve recall, but it costs time and may require another copy of the vectors. The paired library comparison disables this step. Every adapter receives the same FP32 inputs within a dataset. Libraries may still retain vectors for updates, rebuilding, or persistence. Count retained storage and memory even when search never reads those copies. Database experiments document their own policies separately.

1. Select precision independently for each library, dataset, and starting size. On the initial growth rows, test supported direct forms in order of 8, 16, and 32 bits per dimension. Use one fresh build per candidate and the library's fixed effort grid. Stop at the first form reaching recall@10 of at least 0.97 on the 1,000 tuning queries. Record unsupported widths separately. If none reaches the target, flag the case for review and withhold scores.
2. Keep that representation across growth, sliding window, and all repeats. The workloads start from different rows. Tune effort on each new index against its own initial exact answers, then hold effort fixed during the stream. Report measured recall, including any later misses. Neither held-out recall nor latency selects precision.
3. Save the settings, adapter and driver hashes, input fingerprints, sweep, and effective storage statistics. Check the configuration after loading and at the end of the run. A failed launch with no result still counts under the [failure rules](#what-counts) when the launch is verified. For a counted Java failure, verify the JVM options from the launch hash or the available diagnostics. For a successful run, missing storage evidence blocks reporting until the discrepancy is resolved.

**Amendment after scoring began.** The [first settings for Cohere](paired/cohere.tsv) and [SIFT](paired/sift.tsv) used the same forms at both sizes. DiskANN3 on SIFT rescored scalar codes in FP16 by default. ScaNN reordered candidates in BF16 on both datasets. Under [the amendment](https://github.com/humemai/streaming-vector-bench/issues/920), use only the tuning sweep from the first valid growth attempt at a matching setting or a separate calibration run. Keep every compatible scored outcome, including failures. Archive incompatible attempts separately and run the changed configuration from scratch. Record the source of each selection and which attempts carried over.

The candidate list in `kit/direct.py` uses the study's supported modes. For example, USearch skips signed 8-bit storage for squared L2, and JVector uses full vectors. ScaNN direct mode disables autopilot and reordering. Its 8-bit asymmetric hashing and FP32 modes use fixed partitions, one per 200 initial rows. Its BF16 mode scans all rows because the partitioned adapter cannot save those leaves. Report this change in algorithm alongside its width. The separate FAISS scan uses 8-bit codes.

### Process limits

Lucene and JVector share the same heap ceiling at each size. Leave `-Xms` unset so the JVM chooses the initial heap. Set `-Xmx` to **2 GiB at 100K and 12 GiB at 1M**, the larger of the two [previous heaps](fairness.md#what-is-not-equal) at each size. JVector previously exhausted 8 GiB at 1M. A maximum heap is a ceiling. Measure resident memory including the runtime and native allocations, and count an out-of-memory failure without raising the ceiling.

| Size | JVM options for both bridges | Whole process, both workloads |
| --- | --- | --- |
| 100K | `-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 8 GiB |
| 1M | `-Xmx12g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 22 GiB |

The process limits include the driver and apply to every library. Set both `BK_LUCENE_JVM_OPTS` and `BK_JVECTOR_JVM_OPTS` to the corresponding string before running the label. Unset `_JAVA_OPTIONS`, `JAVA_TOOL_OPTIONS`, and `JDK_JAVA_OPTIONS` before timing. Verify `jvm_args` in the load and end statistics when available. The bridge settings replace the adapter's default heap flags. The kit records the SHA256 of the bridge override in `env.txt` before launch. If a Java crash or a statistics error leaves no recorded JVM arguments, the reporter requires this evidence. Treat an unverified launch as a configuration problem and check the original logs.

Run both workloads on the same eight performance cores (CPUs 0–7 on EX63). Each run can use the whole pool with a quota of two CPUs' worth of time. Use **at most four concurrent jobs** across both datasets and workloads. Finish 100K before starting 1M. Four quotas together cover the pool's capacity.

Before each launch, check the active jobs, CPU pressure, and memory headroom for the new job, including mapped files and warm input rows. Admit fewer jobs when RAM or the controller limits admission. Interleave datasets, rotate the order across repeats, and separate memory-heavy builds. Do not overlap attempts for the same library, dataset, and size.

Use one scheduler for all kit copies. Record the admission limits, measurements, and actual start and end times, including failed and invalid attempts. For this study these shared limits replace the core-count rule in the release method and the advice printed by `order`. The launcher checks each job's quota and core type. The reporter checks the core assignments, CPU mask, quota, and memory limit for each counted attempt. Neither sees all concurrent jobs. Verify overlap from the scheduler log.

### Validate parallel runs

Before scoring each size, alternate three solo runs of the Cohere HNSWlib growth control with three runs of the same control in a group of four, including the control itself. Keep the binary, settings, seed, data, and resource limits fixed. Record which streams overlap and for how long. Keep all controls separate from the scores.

**Amendment after the pilot, before scoring.** In [the sharing study](https://github.com/humemai/streaming-vector-bench/issues/916), every shared p99 exceeded the highest solo p99 at the four-job limit. All controls qualified. We chose to measure shared-host performance at this limit. This replaces the earlier rule to reduce concurrency automatically when the shared p99 range lies above the solo range.

Publish each control's scheduled search p99, the median and range for each condition, the ratio of shared to solo medians, and the actual overlap for controls and scored runs. The comparison describes the observed shared host. A single control cannot establish equivalence to solo runs, stable rankings, or optimal concurrency.

If qualification changes between conditions or varies within either condition, stop before scoring that size. Investigate and repeat the controls at lower concurrency for the whole group. Keep the original logs and record the decision.

Collect host memory traffic in GiB/s and disk traffic in MiB/s alongside per-job CPU scheduling waits, I/O pressure, major faults, and heat. Record sampling intervals and missing readings. Disk writes during index saving can be unrelated to search latency. Use traffic to diagnose contention. A host-wide peak alone cannot show that a particular run was slowed. Apply the machine rules to each attempt and keep the evidence for every exclusion.

The disk check uses search call duration. A 2 ms call occupies one arrival interval at 500 operations/s. A major fault indicates that storage may have contributed. The 0.1% rule is one tenth of the 1% tail and predates this study. Neither threshold measures the capacity of the disk. Divide by the searches actually observed, including on an early stop. A single stall can hold up later searches. Keep evidence for short prefixes, investigate repeated exclusions, and resolve the cause before starting another replacement.

For a new host, save the CPU model and mask, quota period, RAM and channel configuration, storage devices and filesystems, kernel, compiler, driver and adapter hashes, power settings, and monitoring versions with the control results. Start with a solo baseline and measure actual overlap again after a hardware or configuration change. EX63's limits apply only to this study. Record the workload, the solo and shared measurements, and the concurrency decision together. If the CPU layout changes, update the paired reporter's CPU check for the new host and keep those results separate.

### Threads and memory

A run has one ordered stream. It calls the next operation after its predecessor returns and its scheduled arrival has passed. A slow write can therefore make later searches wait. Independent runs share the host. A free slot can take either workload without waiting for the other slots, subject to the limits above.

The [Linux CPU quota](https://docs.kernel.org/admin-guide/cgroup-v2.html) gives all threads together 200 ms of CPU time per 100 ms period. They can run on more than two performance cores briefly, exhaust the budget, and get throttled. Each adapter receives `--threads 2`. A library decides how to parallelize a call. A single-threaded search can run alongside maintenance. Record the change in `cpu.stat` over the job, including `usage_usec`, `nr_periods`, `nr_throttled`, and `throttled_usec`. Throttling within the agreed quota counts as part of the result.

Leave internal thread pools at their defaults. For example, [Tokio](https://docs.rs/tokio/latest/tokio/runtime/struct.Builder.html#method.max_blocking_threads) can create extra threads for blocking work. Garbage collection, I/O, and background work share the job budget. The number of OS threads alone cannot tell you how much CPU time a library used.

Use a fresh cgroup per job. Check the affinity mask, `cpu.max`, `memory.max`, and `memory.swap.max` before launch, including any tighter parent limits. The wrapper below saves cgroup counters before and after the command. The group’s `memory.peak`, where available, includes the driver and charged file cache. Keep this separate from the library RSS estimate. The Java heap is only part of the budget. Native buffers, stacks, and runtime code also consume memory. A whole-group kill can prevent the final snapshot. Check the supervisor’s exit and OOM evidence before classifying a missing result.

## Reproduce the comparison

Use the driver and host preparation below. For the amended study, generate **one settings file per dataset and size** before timing. The original TSV files are historical inputs. The following example lists the SIFT candidates for DiskANN3 and then replays a completed calibration from the repository root.

```bash
uv run --no-project python kit/direct.py candidates --dataset sift --size 1m --library diskann3
uv run --no-project python kit/direct.py audit --dataset sift --size 1m --library diskann3 --evidence evidence
```

For each missing candidate, use the [calibration driver](https://github.com/humemai/streaming-vector-bench/pull/922) with `run --calibrate-only 1` and the growth run's adapter, parameters, grid, input paths, and truth. Keep the scored driver pinned separately. Save one JSON record per tested width as `evidence/<dataset>/<size>/<library>/<bits>.jsonl`. A calibration stops after tuning and cannot count as a repetition. Save all screens through the first hit. The audit rejects missing earlier widths, mismatched inputs, and unexpected rescoring. Omit `--library` to check the full set.

```bash
uv run --no-project python kit/direct.py settings --dataset sift --size 1m --evidence evidence > sift-1m.tsv
uv run --no-project python kit/direct.py next --dataset sift --size 1m --evidence evidence scored/sift/1m
uv run --no-project python kit/direct.py report --dataset sift --size 1m --evidence evidence scored/sift/1m
```

Start with an empty results directory for each dataset and size. Pass all compatible attempt directories for that pair to both commands. The labels from `next` are alternatives. Check active jobs before choosing one. Keep the header of each generated TSV when splitting by adapter revision. Use the direct ScaNN adapter from this revision in its own build, with its mutation and reload check (`uv run --no-project python adapters/scann/smoke_direct.py`). For the other libraries retain the original adapter revisions. Check each resulting kit with `bash sums.sh` and `sha256sum -c SHA256SUMS` before use. Run truth and keeper labels only for the size named in its header.

### Common scoring driver

Use the [machine and tools](method.md#machine-and-tools) from the release. The paired reporter requires CPUs `0-7` and the x86 JVM bridge options in their original order. Prepare the [Cohere files](method.md#get-the-vectors) and [convert the SIFT files](https://github.com/humemai/streaming-vector-bench#bigann-sift-with-l2). Use the same row ranges and seed 3 for both datasets. Keep the two data directories, work directories, and result trees separate. Start both workloads from scratch, including write-heavy runs from any earlier trial using separate core groups.

Build one common driver with [consistent memory accounting](https://github.com/humemai/streaming-vector-bench/pull/908) and [the scheduled p99 stop](https://github.com/humemai/streaming-vector-bench/issues/914) for all six copies. Install Rust 1.101.0 with rustup. If your clone lacks the driver commit, fetch it with `git fetch origin 9dae2df157ba6e02f3f6c6ef98dccc354614b80f`. Run the Bash snippets from the repository root in the same shell.

```bash
export PAIRED_DRIVER="$PWD/paired-driver/target/release/streaming-bench"
(
set -eo pipefail
mkdir paired-driver
git archive 9dae2df157ba6e02f3f6c6ef98dccc354614b80f driver | tar -xf - -C paired-driver
cd paired-driver
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CARGO_BUILD_RUSTFLAGS
export RUSTUP_TOOLCHAIN=1.101.0
rustc -Vv > driver-compiler.txt
CARGO_TARGET_DIR="$PWD/target" cargo build --manifest-path driver/Cargo.toml --release --locked
sha256sum < "$PAIRED_DRIVER" | cut -d" " -f1 > driver.sha256
cat driver.sha256
)
```

### Original setup before the amendment

The six-copy recipe and `paired.py` commands below reproduce the original settings only. For direct scoring use the per-size files and `direct.py` commands above instead. The environment, resource checks, and measurement procedure apply to both.

Prepare six copies of the current kit in a fresh directory. Each uses the adapters of the [corresponding release build](method.md#prepare-the-three-builds). The run log names the adapter revision. Pin the newly built driver's SHA256 in every copy. The matched kit checks the binary before generating truth, running smoke checks, or starting timed work. An older driver can accept an unfamiliar mix name and run a different workload. Use `paired-driver/driver-compiler.txt` for the common driver. The Rust version in each kit’s `machine.json` describes its adapter checkout. The earlier driver was named `churn-bench`. The two copies for each revision use separate settings so the SIFT SVS conformance check covers the binary it will run.

```bash
(
set -eo pipefail
mkdir paired
for dataset in cohere sift
do
  for rev in 52bb8df2 1e8c63a4 0702dc71
  do
    commit=$(git rev-parse --verify "$rev^{commit}")
    dir="paired/$dataset/$rev/kit"
    mkdir -p "$dir"
    cp kit/{*.py,config.env,run_ab.sh,sums.sh} "$dir/"
    sed -i -e "s/^COMMIT=.*/COMMIT=$commit/" -e 's/^RATE=.*/RATE=500/' \
      -e 's/^SEARCH_P99_LIMIT_US=.*/SEARCH_P99_LIMIT_US=100000/' -e "s/^P99_DRIVER_SHA256=.*/P99_DRIVER_SHA256=$(cat paired-driver/driver.sha256)/" \
      "$dir/config.env"
    grep -qx 'RATE=500' "$dir/config.env"
    if [[ "$rev" != 0702dc71 ]]; then
      sed 's/streaming-bench/churn-bench/g' kit/run_ab.sh > "$dir/run_ab.sh.new"
      bash -n "$dir/run_ab.sh.new"
      mv "$dir/run_ab.sh.new" "$dir/run_ab.sh"
    fi
    sed 's|^D=.*|D="${PAIRED_DRIVER:?export the absolute driver path}"|' "$dir/run_ab.sh" > "$dir/run_ab.sh.new"
    bash -n "$dir/run_ab.sh.new"
    mv "$dir/run_ab.sh.new" "$dir/run_ab.sh"
    awk -v rev="$commit" '
      FILENAME != ARGV[ARGC-1] && index($0, " commit " rev " ") { keep[$1] = 1 }
      FILENAME == ARGV[ARGC-1] && $1 in keep' \
      results/*/LINE "docs/paired/$dataset.tsv" > "$dir/settings.tsv"
    test -s "$dir/settings.tsv"
    bash "$dir/sums.sh"
    (cd "$dir" && sha256sum -c SHA256SUMS)
  done
  diff <(sort "docs/paired/$dataset.tsv") <(sort paired/"$dataset"/*/kit/settings.tsv)
done
)
```

Unset `KIT_SRC`, `KIT_SETTINGS`, and all `KIT_ANY_*` overrides. Set `KIT_REPO="$PWD"`, `KIT_JDK` and `BK_JDK` to the JDK 25 directory, and export the JVM options above for 100K. For each copy set `KIT_DATA` to the corresponding vector directory, `KIT_METRIC` to `cos` or `l2`, and `KIT_WORK` to a fresh directory on disk specific to that dataset and revision. Export these variables and keep them the same for every step with that copy.

Set the following environment before the build, truth generation, smoke checks, and timing. `KIT_MATCHED=1` maps the kit labels `write` and `aging` to the driver mixes `growth` and `window`. It also selects the matching lengths and a separate truth directory. Leave the `KIT_*OPS*` and `KIT_SETTLE_*` overrides unset. Each copy above pins `RATE=500`, `SEARCH_P99_LIMIT_US=100000`, both window lengths, and the refill positions in its checksummed configuration for both timed workloads at both sizes. The standalone kit defaults to 300 and the smoke check has its own rate. Use this Bash function for each label with the matching kit directory and exports. For example, `measure paired/cohere/52bb8df2/kit hnswlib-100k-aging-r1` uses the full performance pool.

```bash
export KIT_MATCHED=1 KIT_CORE_write=p KIT_CORE_aging=p
unset OMP_NUM_THREADS OMP_MAX_ACTIVE_LEVELS OMP_THREAD_LIMIT RAYON_NUM_THREADS LANCE_CPU_THREADS
unset OPENBLAS_NUM_THREADS OPENBLAS_DEFAULT_NUM_THREADS MKL_NUM_THREADS LANCE_IO_THREADS TOKIO_WORKER_THREADS
unset OMP_NESTED OMP_PLACES OMP_PROC_BIND GOMP_CPU_AFFINITY KMP_AFFINITY
measure() {
  local kit=$1 label=$2 memory
  case "$label" in
    *-100k-write-r*|*-100k-aging-r*) memory=8 ;;
    *-1m-write-r*|*-1m-aging-r*) memory=22 ;;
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

1. Follow the [build and check steps](method.md#build-and-check) with each copy's `run_ab.sh` and the exports above. Run `build`, `data`, `truth-100k`, `truth-1m`, and `smoke` before timing. The small smoke test checks the integration and never eliminates a library.
2. Start the [keeper](method.md#run-a-label) for each active copy at the current size with the same exports used for that copy’s build, including the absolute `PAIRED_DRIVER` path in any new terminal. Select the JVM options for that size. Complete the [solo and shared controls](#validate-parallel-runs) before scoring that size. Use `OUT=order` for rotation only. From `next` below, choose eligible labels at the current size and use the paired `measure` function for both workloads. Finish all attempts at that size before switching sizes.
3. Run a label with the copy whose settings contain that library. Between attempts, check `RAN`, the log, heat, memory, and actual concurrency. Archive an invalid attempt outside the result directories with its reason before replacing it. An interrupted attempt without `RAN` has no counted result. The reporter recognizes a final heat check above the limit even without `RAN`. Pass an archive as another results directory only if every attempt in it failed the final heat check. Keep other machine exclusions, including excess concurrency, in a separate log outside all reporter inputs even when they have a `RAN` marker. Never retry a counted failure.
4. Run the following from the repository root. Change `next` to `report` for Markdown tables. The directory arguments cover all three revisions for one dataset. The printed labels are alternatives, and the tool does not know which jobs are already running. A library may have a pending label in each workload. Choose one and check again after it ends.

```bash
uv run --no-project python kit/paired.py next --dataset cohere \
  --settings docs/paired/cohere.tsv paired/cohere/*/kit/results
uv run --no-project python kit/paired.py next --dataset sift \
  --settings docs/paired/sift.tsv paired/sift/*/kit/results-l2
```

## Read the report

After tuning and before writes, run the 1,000 held-out scoring queries once to warm up the index. Time each query once on the next pass. Use those 1,000 timings for initial p99 and the same answers for initial recall. This gives about ten observations in the slowest 1%. The paired reporter checks the count in `idle_timed_queries`. Later checkpoints retain the shorter latency sample. Neither the warm-up nor the initial timings enter the stream p99.

During the stream, time each search twice. Call p99 measures the search itself during the stream. Scheduled p99 includes time spent waiting behind earlier calls. Mean recall includes the initial checkpoint. The report computes each run's figures first and summarizes the three runs separately for each workload.

Peak and end memory use the [release accounting](method.md#what-is-measured), including original vectors a library needs the caller to keep. Peak covers load, save, stream, and final work. End is taken after asking the C allocator to release unused memory. Both subtract the driver baseline. The paired driver subtracts the baseline once from each RSS total. A decrease in file-backed pages can offset growth in anonymous memory. Individual component increases are clamped at zero, so adding them can overstate the total. The [original release](https://github.com/humemai/streaming-vector-bench/issues/899) handled end memory differently.
