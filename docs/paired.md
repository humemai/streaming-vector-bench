# Cohere and SIFT under the same load

[Study #900](https://github.com/humemai/streaming-vector-bench/issues/900) repeats both tests from fresh builds of the indexes at 100K and 1M live rows. Cohere uses 768-dimensional text embeddings and cosine distance. BIGANN SIFT uses 128-dimensional image descriptors and squared L2. A change in ranking may reflect the data, the metric, or the library's implementation of that metric. Compare libraries within each dataset, size, and workload.

The [26.12.0 results](https://github.com/humemai/streaming-vector-bench/releases/tag/26.12.0) remain a separate Cohere study at 300 operations per second. Its [repeat rule](method.md#repeats) and fixed Java heaps apply only to that release. No old run contributes to the new medians.

## What counts

- Each library gets three fresh runs of [each workload](method.md#the-two-tests). Only a library that finishes all six with scheduled search p99 at most 100 ms in each run gets numbers for that dataset and size. Show the median and minimum to maximum of each set of three. Three observations give a middle value and show the observed variation. The range is not a confidence interval. A wide spread never triggers a fourth or fifth run.
- Stop scheduling that library at that size on that dataset after the first counted early stop, crash, memory-limit failure, or returned deleted ID. Keep the failed attempt visible and mark unrun labels as skipped. A failure at 1M leaves 100K and the other dataset unaffected. Apply the same rule to the separately listed FAISS scan over 8-bit codes.
- Replace only attempts invalidated by the [machine rules](method.md#when-a-run-does-not-count). Save the reason and the evidence before retrying the same label. The 5% threshold is for thermal throttling during measured time. Check row residency (at least 99.5%) and searches over 2 ms with a major page fault (more than one in 1,000). Check this before counting an early stop. A slow stream interrupted by disk interference is invalid. The disk rule never excuses a crash, a run that hit its own memory ceiling, or a returned deleted ID. Host averages alone cannot establish interference.
- [Calibrate search effort](method.md#the-search-effort) after each build on the 1,000 tuning queries. The 0.97 recall@10 target guides effort selection. A subsequent drop in recall stays in the results. Score on 1,000 separate queries against exact neighbors of the current live rows. The scan reference does not supply the exact answers.

## Workload length

The write-heavy stream ends at the first multiple of ten operations where obsolete versions would reach 25% in an index without cleanup. Divide updates plus deletes by initial rows plus adds plus updates. Every adapter sees the same sequence even if it immediately reuses storage. The [driver audit](https://github.com/humemai/streaming-vector-bench/commit/d676a0c057c81c4d1ffa4ee214a9f38ea9e8a969) found that the earlier workload ended at 18.7%, missing a 20% rebuild trigger. Individual segments can reach a cleanup threshold at different times.

For the sliding window, run until all original IDs have expired and the live count is back at its starting value, rounded to the first qualifying multiple of ten for the checkpoint schedule. This allows three extra replacements at 100K and eight at 1M. [IP-DiskANN](https://arxiv.org/abs/2502.13826) also measures a full window replacement. This study adds updates and a burst of deletes. After the burst, score the first operation that restores the initial live count. The field `settle_ops` counts operations from the end of the burst to that refill.

| Size | Workload | Operations | Searches | First disqualifying slow search | Refill after burst (ops) |
| --- | --- | ---: | ---: | ---: | ---: |
| 100K | Write-heavy | 93,700 | 10,258 | 104 | N/A |
| 100K | Sliding window | 263,940 | 52,816 | 529 | 16,479 |
| 1M | Write-heavy | 939,920 | 103,764 | 1,039 | N/A |
| 1M | Sliding window | 2,639,570 | 528,344 | 5,284 | 163,873 |

These counts come from seed 3. Regenerate the window pools and exact answers for both datasets. Exclude every pilot, including the earlier 500 operations/s runs. No pilot failure disqualifies a library.

## Rate and latency limits

[AIMultiple](https://aimultiple.com/open-source-vector-databases) compares throughput under a 100 ms p99 budget. Here each valid run must have **search p99 at most 100 ms** measured from scheduled arrival through completion. A search at exactly 100 ms still qualifies. Only stream searches count. A slow write can delay later searches.

For a trace with N planned searches, the scorer uses the zero-based rank `round(0.99 × (N − 1))`, with ties rounded up. Subtract that rank from N to get the first disqualifying count above 100 ms. The driver stops as soon as that count is reached. Checking the p99 of a prefix would incorrectly stop a run that could recover. The driver records `planned_searches`, `search_p99_limit_us`, `p99_stopped`, and `max_lag_s`. A separate emergency limit takes precedence if both trigger on the same operation.

Each run schedules **500 mixed operations per second** across searches, adds, updates, and deletes. The [Zilliz VectorDBBench streaming leaderboard](https://zilliz.com/vdbbench-leaderboard) inspired the choice of 500. Its Cohere-10M test inserts 500 rows per second while searches run separately. Here a single ordered stream schedules one operation every 2 ms, even when the previous call takes longer. A slow write can delay the searches behind it. This rate tests whether a library keeps up with this particular mix.

The driver stops after a paced operation finishes **more than 30 seconds after it was due**. This gives a library time to catch up after a brief pause and bounds how far behind it can fall before the driver stops the stream. A single slow call can also cross the limit. The check runs when a call returns. It cannot interrupt a hung call. Recall checks pause the schedule, and the sliding window's back-to-back delete burst is measured separately. Skipping overdue writes would change which rows the next search ought to find.

The 30-second cutoff is a study choice. [TopK Bench](https://www.topk.io/blog/20251201-topk-bench) describes its 60-second query warmup timeout as twice the measurement timeout, implying a 30-second query timeout. Our cutoff includes time spent waiting behind earlier calls. [PostgreSQL pgbench](https://www.postgresql.org/docs/current/pgbench.html) also measures from the scheduled start at a fixed rate. With a configurable latency limit it can skip overdue transactions. Our stream requires every write in order.

In the [182 published library runs](https://github.com/humemai/streaming-vector-bench/tree/26.12.0/results) at 300 operations per second, excluding the scan, the same 12 libraries at 100K and eight at 1M finished both tests in every repeat under cutoffs of 15, 20, and 30 seconds. To check this, take the largest `sched_max_us` across nonempty search, add, update, and delete records in every completed run. Keep a library at a size only if every run of both tests finished and stayed within the cutoff. Report this sensitivity among completed runs separately from the search p99 rule. A stopped stream cannot show whether it would have recovered with more time.

## Settings and resources

Use the [Cohere settings](paired/cohere.tsv) and [SIFT settings](paired/sift.tsv) throughout both sizes. Cohere keeps the released vector forms. On SIFT we checked the supported low-precision forms on the 100K tuning queries before timing. NGT needed float16 to reach the target. ScaNN's fixed-point L2 reordering did not support mutation, so it uses bfloat16 reordering. SIFT uses the plain SVS adapter for scalar quantization. The settings files record the index parameters and effort grids.

Lucene and JVector share the same heap ceiling at each size. Leave `-Xms` unset so the JVM chooses the initial heap. Set `-Xmx` to **2 GiB at 100K and 12 GiB at 1M**, the larger of the two [previous heaps](fairness.md#what-is-not-equal) at each size. JVector previously exhausted 8 GiB at 1M. A maximum heap is a ceiling. Measure resident memory including the runtime and native allocations, and count an out-of-memory failure without raising the ceiling.

| Size | JVM options for both bridges | Whole process, write-heavy | Whole process, sliding window |
| --- | --- | --- | --- |
| 100K | `-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 8 GiB | 8 GiB |
| 1M | `-Xmx12g -XX:ActiveProcessorCount=2 -XX:+UseG1GC` | 20 GiB | 22 GiB |

The process limits include the driver and apply to every library. Set both `BK_LUCENE_JVM_OPTS` and `BK_JVECTOR_JVM_OPTS` to the corresponding string before running the label. Unset `_JAVA_OPTIONS`, `JAVA_TOOL_OPTIONS`, and `JDK_JAVA_OPTIONS` before timing. Verify `jvm_args` in the load and end statistics when available. The bridge settings replace the adapter's default heap flags. The kit records the SHA256 of the bridge override in `env.txt` before launch. If a Java crash or a statistics error leaves no recorded JVM arguments, the reporter requires this evidence. Treat an unverified launch as a configuration problem and check the original logs.

Run both workloads on the same eight performance cores (CPUs 0–7 on EX63). Each run can use the whole pool with a quota of two CPUs' worth of time. Run **one size at a time** across both datasets and workloads. The ceilings are **12 concurrent runs at 100K** and **eight at 1M**. These are upper bounds. The sum of the quotas can exceed the pool's capacity.

Adjust admission using measured contention and available RAM. Before each launch, check the active jobs, CPU pressure, and memory headroom for the new job, including mapped files and warm input rows. Use the lower limit whenever the controller admits fewer jobs. Interleave datasets, rotate the order across repeats, and separate memory-heavy builds. Do not overlap attempts for the same library, dataset, and size.

Use one scheduler for all kit copies. Record the admission limits, measurements, and actual start and end times, including failed and invalid attempts. For this study these shared limits replace the core-count rule in the release method and the advice printed by `order`. The launcher checks each job's quota and core type. The reporter checks the core assignments, CPU mask, quota, and memory limit for each counted attempt. Neither sees all concurrent jobs. Verify overlap from the scheduler log.

### Validate parallel runs

Before scoring, compare identical controls alone and with neighbors at each size under [the sharing study](https://github.com/humemai/streaming-vector-bench/issues/916). Keep the binary, settings, seed, data, and resource limits fixed. Record the jobs that actually overlap during measurement. A queue of twelve jobs does not establish twelve-way overlap. Repeat the same control three times in each condition. Keep all control results separate from the comparison.

Compare the ranges of search p99 including waits. Reduce concurrency and repeat the controls if all three shared values exceed the highest isolated value, or a control that qualifies in every isolated run fails under sharing. Treat a reversed outcome or a mixed solo verdict as inconclusive and investigate before using that level. Overlapping ranges alone cannot prove equivalence. Publish the control measurements and any unresolved differences. Do not select thresholds after inspecting which libraries qualify.

Collect host memory traffic in GiB/s and disk traffic in MiB/s alongside per-job CPU scheduling waits, I/O pressure, major faults, and heat. Record sampling intervals and missing readings. Disk writes during index saving can be unrelated to search latency. Use traffic to diagnose contention and adjust admission. A host-wide peak alone cannot show that a particular run was slowed. If a control reveals interference, quarantine the affected group and repeat it at lower concurrency, including successes. Keep the original logs and the decision. Never rerun only a slow library on that evidence.

The disk check uses search call duration. A 2 ms call occupies one arrival interval at 500 operations/s. A major fault indicates that storage may have contributed. The 0.1% rule is one tenth of the 1% tail and predates this study. Neither threshold measures the capacity of the disk. Divide by the searches actually observed, including on an early stop. A single stall can hold up later searches. Keep evidence for short prefixes, investigate repeated exclusions, and resolve the cause before starting another replacement.

For a new host, save the CPU model and mask, quota period, RAM and channel configuration, storage devices and filesystems, kernel, compiler, driver and adapter hashes, power settings, and monitoring versions with the control results. Start with a solo baseline and measure actual overlap again after a hardware or configuration change. EX63's limits apply only to this study. Record the workload, the solo and shared measurements, and the concurrency decision together. If the CPU layout changes, update the paired reporter's CPU check for the new host and keep those results separate.

### Threads and memory

A run has one ordered stream. It calls the next operation after its predecessor returns and its scheduled arrival has passed. A slow write can therefore make later searches wait. Independent runs share the host. A free slot can take either workload without waiting for the other slots, subject to the limits above.

The [Linux CPU quota](https://docs.kernel.org/admin-guide/cgroup-v2.html) gives all threads together 200 ms of CPU time per 100 ms period. They can run on more than two performance cores briefly, exhaust the budget, and get throttled. Each adapter receives `--threads 2`. A library decides how to parallelize a call. A single-threaded search can run alongside maintenance. Record the change in `cpu.stat` over the job, including `usage_usec`, `nr_periods`, `nr_throttled`, and `throttled_usec`. Throttling within the agreed quota counts as part of the result.

Leave internal thread pools at their defaults. For example, [Tokio](https://docs.rs/tokio/latest/tokio/runtime/struct.Builder.html#method.max_blocking_threads) can create extra threads for blocking work. Garbage collection, I/O, and background work share the job budget. The number of OS threads alone cannot tell you how much CPU time a library used.

Use a fresh cgroup per job. Check the affinity mask, `cpu.max`, `memory.max`, and `memory.swap.max` before launch, including any tighter parent limits. The wrapper below saves cgroup counters before and after the command. The group’s `memory.peak`, where available, includes the driver and charged file cache. Keep this separate from the library RSS estimate. The Java heap is only part of the budget. Native buffers, stacks, and runtime code also consume memory. A whole-group kill can prevent the final snapshot. Check the supervisor’s exit and OOM evidence before classifying a missing result.

## Reproduce the comparison

Use the [machine and tools](method.md#machine-and-tools) from the release. The paired reporter requires CPUs `0-7` and the x86 JVM bridge options in their original order. Prepare the [Cohere files](method.md#get-the-vectors) and [convert the SIFT files](https://github.com/humemai/streaming-vector-bench#bigann-sift-with-l2). Use the same row ranges and seed 3 for both datasets. Keep the two data directories, work directories, and result trees separate. Start both workloads from scratch, including write-heavy runs from any earlier trial using separate core groups.

Build one common driver with [consistent memory accounting](https://github.com/humemai/streaming-vector-bench/pull/908) and [the scheduled p99 stop](https://github.com/humemai/streaming-vector-bench/issues/914) for all six copies. Install Rust 1.101.0 with rustup. If your clone lacks the driver commit, fetch it with `git fetch origin 63f6a5e72f7ba66edd206e9809b3508625530b24`. Run the Bash snippets from the repository root in the same shell.

```bash
export PAIRED_DRIVER="$PWD/paired-driver/target/release/streaming-bench"
(
set -eo pipefail
mkdir paired-driver
git archive 63f6a5e72f7ba66edd206e9809b3508625530b24 driver | tar -xf - -C paired-driver
cd paired-driver
unset RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CARGO_BUILD_RUSTFLAGS
export RUSTUP_TOOLCHAIN=1.101.0
rustc -Vv > driver-compiler.txt
CARGO_TARGET_DIR="$PWD/target" cargo build --manifest-path driver/Cargo.toml --release --locked
sha256sum < "$PAIRED_DRIVER" | cut -d" " -f1 > driver.sha256
cat driver.sha256
)
```

Prepare six copies of the current kit in a fresh directory. Each uses the adapters of the [corresponding release build](method.md#prepare-the-three-builds). The run log names the adapter revision. Pin the newly built driver's SHA256 in every copy. The kit checks it before a timed run with a p99 limit, including runs that crash before writing any results. Use `paired-driver/driver-compiler.txt` for the common driver. The Rust version in each kit’s `machine.json` describes its adapter checkout. The earlier driver was named `churn-bench`. The two copies for each revision use separate settings so the SIFT SVS conformance check covers the binary it will run.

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
      -e 's/^AGING_OPS_100k=.*/AGING_OPS_100k=263940/' -e 's/^SETTLE_100k=.*/SETTLE_100k=16479/' \
      -e 's/^AGING_OPS_1m=.*/AGING_OPS_1m=2639570/' -e 's/^SETTLE_1m=.*/SETTLE_1m=163873/' "$dir/config.env"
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

Set the following environment before the build, smoke checks, and timing. Each copy above pins `RATE=500`, `SEARCH_P99_LIMIT_US=100000`, both window lengths, and the refill positions in its checksummed configuration for both timed workloads at both sizes. The standalone kit defaults to 300 and the smoke check has its own rate. Use this Bash function for each label with the matching kit directory and exports. For example, `measure paired/cohere/52bb8df2/kit hnswlib-100k-aging-r1` uses the full performance pool.

```bash
export KIT_CORE_write=p KIT_CORE_aging=p
unset OMP_NUM_THREADS OMP_MAX_ACTIVE_LEVELS OMP_THREAD_LIMIT RAYON_NUM_THREADS LANCE_CPU_THREADS
unset OPENBLAS_NUM_THREADS OPENBLAS_DEFAULT_NUM_THREADS MKL_NUM_THREADS LANCE_IO_THREADS TOKIO_WORKER_THREADS
unset OMP_NESTED OMP_PLACES OMP_PROC_BIND GOMP_CPU_AFFINITY KMP_AFFINITY
measure() {
  local kit=$1 label=$2 memory
  case "$label" in
    *-100k-write-r*|*-100k-aging-r*) memory=8 ;;
    *-1m-write-r*) memory=20 ;;
    *-1m-aging-r*) memory=22 ;;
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
2. Start the [keeper](method.md#run-a-label) for each active copy at the current size with the same exports used for that copy’s build, including the absolute `PAIRED_DRIVER` path in any new terminal. Select the JVM options for that size. Use `OUT=order` for rotation only. From `next` below, choose eligible labels at the current size and use the paired `measure` function for both workloads. Finish all attempts at that size before switching sizes.
3. Run a label with the copy whose settings contain that library. Between attempts, check `RAN`, the log, heat, memory, and actual concurrency. Archive an invalid attempt outside the result directories with its reason before replacing it. An interrupted attempt without `RAN` has no counted result. The reporter recognizes a final heat check above the limit even without `RAN`. Pass an archive as another results directory only if every attempt in it failed the final heat check. Keep other machine exclusions, including excess concurrency, in a separate log outside all reporter inputs even when they have a `RAN` marker. Never retry a counted failure.
4. Run the following from the repository root. Change `next` to `report` for Markdown tables. The directory arguments cover all three revisions for one dataset. The printed labels are alternatives, and the tool does not know which jobs are already running. A library may have a pending label in each workload. Choose one and check again after it ends.

```bash
uv run --no-project python kit/paired.py next --dataset cohere \
  --settings docs/paired/cohere.tsv paired/cohere/*/kit/results
uv run --no-project python kit/paired.py next --dataset sift \
  --settings docs/paired/sift.tsv paired/sift/*/kit/results-l2
```

## Read the report

Initial p99 measures searches after loading, before writes. Call p99 measures the search itself during the stream. Scheduled p99 includes time spent waiting behind earlier calls. Mean recall includes the initial checkpoint. The report computes each run's figures first and summarizes the three runs separately for each workload.

Peak and end memory use the [release accounting](method.md#what-is-measured), including original vectors a library needs the caller to keep. Peak covers load, save, stream, and final work. End is taken after asking the C allocator to release unused memory. Both subtract the driver baseline. The paired driver subtracts the baseline once from each RSS total. A decrease in file-backed pages can offset growth in anonymous memory. Individual component increases are clamped at zero, so adding them can overstate the total. The [original release](https://github.com/humemai/streaming-vector-bench/issues/899) handled end memory differently.
