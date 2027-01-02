# Method

This page describes release 26.12.0. Reproduce it from that release's checkout: `kit/settings.tsv` on `main` holds the settings of the [paired series](paired.md). See the [Cohere and SIFT protocol](paired.md) for the new repeat rule, Java limits, and reporting commands.

## The two tests

The two tests are separate runs, each from a fresh load, because they ask different things: whether a library keeps up while its collection grows under many writes, and whether it stays good when its rows have been replaced many times. Both load the collection, replay a seeded stream of operations at 300 operations per second, and score ten or more checkpoints against exact answers computed beforehand. Every library gets the same stream: the same operations on the same rows in the same order. Latency is counted from the moment an operation was due, so a library that falls behind pays for it.

One thread sends the operations in order, one at a time. The second thread is for the library's clean-up, when the library allows it beside other calls. So a write that waits for a clean-up also holds up the searches that are due after it, even in a library whose searches can run beside its clean-up. JVector is the clearest case: only its writes have to wait for `cleanup()`, and its long search waits in the stream come from the writes before them. The [full tables](results.md) show the search call alone beside the figure with waits, so the two can be told apart.

| Test | The stream | Collection |
| --- | --- | --- |
| Write-heavy (`write` in the files) | Mostly adds, updates, and deletes, with 1 search for every 8 writes. It ends when a quarter of the stored rows are dead. | Grows and shrinks |
| Sliding window (`aging` in the files) | About 20% searches. Every add is followed by the delete of the oldest row, 10% of the writes are updates of a random row, and halfway the oldest tenth is deleted back to back. New rows arrive in clusters that drift. | Constant size |

| Sliding window | Operations | Adds | Updates | Rows added, as a share of the collection |
| --- | --- | --- | --- | --- |
| 100,000 vectors | 810,000 | 306,774 | 34,059 | 3.07 |
| 1,000,000 vectors | 1,500,000 | 568,287 | 63,323 | 0.57 |

An update gives a stored row a new vector under the same id. In the write-heavy test it is the vector of another text. In the sliding window it is the old vector moved 10 to 30% of the way toward the vector of another text, as after an edit of the text (cosine similarity to the old vector: 0.988 on average, never below 0.956).

At 100,000 vectors the rows are replaced about three times over. At 1,000,000 vectors a little more than half of them are replaced (0.57), so the test at that size says less about very long use.

## The search effort

After the load, the driver tries the values of one effort grid on queries that are not scored and takes the lowest that reaches recall@10 of 0.97. If none does, it takes the lowest within 0.002 of the best, when the best is at least 0.95. The effort then stays the same for the whole stream (RaBitQ-Library's adapter raises it a little for dead rows, as the library advises: see [fairness](fairness.md#choices-that-are-mine)). The grid is the same for every library whose effort is a search beam width; a library with another kind of effort has its own grid, given in `kit/settings.tsv` (NGT: 1 plus epsilon; ScaNN: the number of partitions searched). Scored queries and effort queries are separate ranges.

## What is measured

- Recall@10 at every checkpoint, against exact search over the rows that are live at that moment.
- Search p50 and p99 back to back at the checkpoints, when nothing else runs in the library.
- Search p50 and p99 in the stream: the search call alone, while the library also handles writes and its clean-up. A wait inside the library, such as on its own lock, is part of the call.
- Search p99 in the stream with waits, counted from the moment the search was due: it includes the wait behind a slow write or a clean-up.
- Add and update latency in the stream, counted the same way, and the slowest single operation.
- CPU seconds per 1,000 operations, and the load time.
- Memory of the library: the process's memory without what the driver held before the library was opened. The kernel's high-water mark is read for the load and for the stream. RaBitQ-Library stores its codes only, and its rebuild reads the original vectors, which stay with the test program. Those vectors are added to its memory: 293 MiB for 100,000 rows. An application that keeps them on disk would need less memory, and its rebuild would be slower.
- Disk use at the end, new rows that a search for their own vector does not find, and deleted rows that come back.

Each Java library gets the smallest of 1, 2, 4, 8, or 12 GB with which it finishes the tests: Lucene 1 GB at 100,000 vectors and 4 GB at 1,000,000, JVector 2 GB and 12 GB (its clean-up of deleted vectors ran out of memory with 8 GB). The memory of a Java library mostly shows the heap it was given.

The vector form of a library follows one rule. A library starts with its 8-bit form. If no search effort reaches recall .97 right after the load, it takes its next wider form (16 bit, then 32 bit). Build values stay the library's defaults. What happens to recall while the vectors change is the result, and nothing is tuned for it.

## When a run stops early

There is no pass or fail: the tables show what was measured. A run stops early when an operation ends more than 30 seconds after it was due: the library cannot keep up, or one clean-up took that long. The table then says "could not keep up, stopped early", and the figures of that run cover only the part before the stop. They can look better than the library is, because the slowest part is missing from them.

## Repeats

Three runs of every library and test. Two more runs are made when the first three fall on both sides of one of these lines: recall@10 of 0.95 at every checkpoint, search p99 with waits of 100 ms, 1 s for the slowest operation, the stream finished, no deleted row returned. The lines were fixed before the runs and decide only how often a test is repeated. The [full tables](results.md) give the lowest and the highest run beside the median, so the spread is visible. `OUT=summary` names the runs that are still due.

## When a run does not count

A run is repeated, not counted, when it was stopped from outside, the disk failed, rows of the data left memory during the run, more than 1 in 1,000 searches took over 2 ms because a page of a mapped file had to be read from the disk again (unless the run was at its own memory limit, failed, or returned a deleted row: that is the library's own result), more runs went at the same time than the cores of their kind allow, or the processor was slowed by heat for more than 5% of the measured time (the [full tables](results.md) show the share when it is above 1%). The kit measures the heat, checks that the rows stay in memory, and leaves out the runs whose searches waited for the disk; the number of runs side by side is not checked by the kit and is up to whoever starts them. A crash of the library, a kill by the memory limit, and a returned deleted row are the library's results and are counted.

## Regenerate the tables

The [26.12.0 release](https://github.com/humemai/streaming-vector-bench/releases/tag/26.12.0) includes the files of all 196 counted runs. With Git and [uv](https://docs.astral.sh/uv/), you can rebuild the two short tables and four full tables without the vectors or any of the libraries. Start with a fresh clone and use Bash for the commands below.

```bash
git clone --branch 26.12.0 https://github.com/humemai/streaming-vector-bench.git
cd streaming-vector-bench
(cd kit && sha256sum -c SHA256SUMS)
uv run --no-project python -I kit/summary.py results --settings kit/settings.tsv \
  --into README.md --into docs/results.md
git diff --exit-code -- README.md docs/results.md
```

The last lines of the summary should read `## Runs still due` and `None.` The diff should be empty. The checksums cover the kit files. Git supplies the result files at the tag. Each run has a `LINE` with its settings, an `env.txt` with the build and CPU limits, a `RAN` marker, and a `result.jsonl` with the measurements.

## Running it

To repeat the measurements, use the same release checkout. The streams use seed 3. Times, memory use, and which runs need repeating can vary with the machine and other work on it. Keep your results separate from the published ones.

### Machine and tools

See [the machine and library versions](machine.md) for the original setup. Use x86-64 Linux with AVX2, cgroup v2, and a systemd user manager that can set CPU, memory, swap, and CPU affinity limits. The published runs used the two core kinds listed in `/sys/devices/cpu_core/cpus` and `/sys/devices/cpu_atom/cpus`. The kit reads the thermal counter at `/sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_total_time_ms`. In the published runs it held wake-up latency at 10 µs through writable `/dev/cpu_dma_latency`.

Install Git, Bash, GNU core utilities, util-linux, curl, tar with xz support, patch, Make, CMake, C and C++ compilers with OpenMP, Rust through rustup, and uv. ScaNN needs Python with headers (`uv python install 3.15` supplies both). Set `KIT_JDK` to the root of your JDK 25 installation. The builds fetch the pinned sources, crates, jars, and other tools. See each adapter's `PIN`, fetch and build scripts, and Cargo lockfiles for details.

### Get the vectors

The data is two files in `KIT_DATA`: a pool of rows and a file of 5,000 queries, both Cohere embeddings of Wikipedia text with 768 numbers. They are the files of the Wikipedia-Cohere set of [Big ANN Benchmarks](https://github.com/harsha-simhadri/big-ann-benchmarks/blob/main/benchmark/datasets.py): [`wikipedia_query.bin`](https://comp21storage.z5.web.core.windows.net/wiki-cohere-35M/wikipedia_query.bin) and the first 10,000,000 rows (30,720,000,008 bytes) of [`wikipedia_base.bin`](https://comp21storage.z5.web.core.windows.net/wiki-cohere-35M/wikipedia_base.bin), saved as `wikipedia_base_prefix10M.bin`. The whole base file is 107.5 GB, so ask the server for that byte range only. The set was made for the inner product; here the distance is cosine, and the exact answers are computed by the kit. The answers published with the set are not used, and recall here does not compare with recall on this set under the inner product: over the first 100,000 rows, the two distances share only about 18% of the 10 nearest rows (500 queries). That source states no license for the vectors, so they are not copied into this repository. A file is a 32-bit row count, a 32-bit dimension, and 32-bit floats. The names and the row ranges are in `kit/config.env`.

```bash
export KIT_DATA="$HOME/vector-data"
export REPLAY_WORK="$HOME/streaming-vector-work"
export KIT_WORK="$REPLAY_WORK"
export KIT_JDK=/path/to/jdk-25
mkdir -p "$KIT_DATA" "$KIT_WORK"
base=https://comp21storage.z5.web.core.windows.net/wiki-cohere-35M
curl -fL "$base/wikipedia_query.bin" -o "$KIT_DATA/wikipedia_query.bin"
curl -fL --range 0-30720000007 --max-filesize 30720000008 \
  "$base/wikipedia_base.bin" -o "$KIT_DATA/wikipedia_base_prefix10M.bin"
test "$(wc -c < "$KIT_DATA/wikipedia_base_prefix10M.bin")" -eq 30720000008
test "$(wc -c < "$KIT_DATA/wikipedia_query.bin")" -eq 15360008
OUT=data bash kit/run_ab.sh
```

Use a disk for `KIT_WORK` with room for builds, exact answers, temporary indexes, and the sliding-window pools. The data check should report 10,000,000 pool rows of dimension 768 and 5,000 queries. It prints hashes of samples for comparing copies. Keep the original eight-byte header. The kit counts the rows in the prefix from its length. The kit reserves pool rows 5,000,000 through 9,799,999 and uses queries 500 through 1,499 for effort, and queries 3,000 through 3,999 for scoring, all zero-based.

### Prepare the three builds

The [build history](fairness.md#what-is-not-equal) explains why there are three revisions. The release kit's default `COMMIT` points to a later build. Use each revision's own kit because the driver name changed. Use the release settings, including the 12 GiB heap for JVector at 1m. The published `vsag` is the `vsag-marks` run with `remove_batch=0`.

From the release root, create three fresh directories. This selects the libraries by the commit in each published `LINE`, then updates the checksums in each copy before any run. Leave `KIT_SRC`, `KIT_SETTINGS`, and the `KIT_ANY_*` overrides unset.

```bash
(
set -eo pipefail
mkdir replay
for commit in 52bb8df2374a2fd032bd79aa2c7ead49c6f250ab \
              1e8c63a40b1adf1eff4e748194ac7389183a586d \
              0702dc7189d3401c7bc49370588f3c1a2261b6bc
do
  dir="replay/${commit:0:8}"
  mkdir "$dir"
  git archive "$commit" kit | tar -xf - -C "$dir"
  sed -i "s/^COMMIT=.*/COMMIT=$commit/" "$dir/kit/config.env"
  awk -v commit="$commit" '
    FILENAME != "kit/settings.tsv" && index($0, " commit " commit " ") { keep[$1] = 1 }
    FILENAME == "kit/settings.tsv" && $1 in keep' \
    results/*/LINE kit/settings.tsv > "$dir/kit/settings.tsv"
  bash "$dir/kit/sums.sh"
  (cd "$dir/kit" && sha256sum -c SHA256SUMS)
done
)
```

| Directory | Libraries | Published runs |
| --- | --- | --- |
| `replay/52bb8df2` | diskann3, faiss-flat, hnswlib, jvector, lucene, ngt | 80 |
| `replay/1e8c63a4` | scann | 14 |
| `replay/0702dc71` | faiss, lance, qdrant, rabitq, svs, usearch, vsag, zvec | 102 |

### Build and check

From the release root, run these steps before timing anything. Each build gets a fresh work directory so it fetches its own pins. The build checks CPU instructions and adapter conformance. The truth steps generate both streams' exact answers and the sliding-window pools. The smoke step runs both tests on a small set.

```bash
export KIT_REPO="$PWD"
(
set -e
for dir in replay/*/kit
do
  export KIT_WORK="$REPLAY_WORK/$(basename "$(dirname "$dir")")"
  for step in build data truth-100k truth-1m smoke
  do
    OUT="$step" bash "$dir/run_ab.sh"
  done
done
OUT=order bash kit/run_ab.sh
)
```

The last command prints the first three rounds across all libraries. It starts no jobs. The published labels can differ from this list. For example, `diskann3-1m-write-r4` is the third counted run of that test. Find the kit for each label in the table above. For example, `hnswlib-100k-write-r1` belongs to `replay/52bb8df2/kit`.

### Run a label

In a Bash shell at the release root, with the same exports, use this function to set the CPU and memory limits. It uses the full set of CPUs of the right kind, as in the published runs. The quota gives each run two CPUs' worth of time.

```bash
measure() {
  local build=$1 label=$2 kind memory
  case "$label" in
    *-100k-write-r*) kind=core; memory=8 ;;
    *-100k-aging-r*) kind=atom; memory=8 ;;
    *-1m-write-r*)   kind=core; memory=20 ;;
    *-1m-aging-r*)   kind=atom; memory=22 ;;
    *) return 2 ;;
  esac
  local cpus
  local -a affinity=()
  if [[ -n ${KIT_CORE_write-p} || -n ${KIT_CORE_aging-e} ]]; then
    cpus=$(cat "/sys/devices/cpu_$kind/cpus") || return
    affinity=(-p "AllowedCPUs=$cpus")
  fi
  systemd-run --user --scope "${affinity[@]}" -p CPUQuota=200% \
    -p "MemoryMax=${memory}G" -p MemorySwapMax=0 \
    env KIT_WORK="$REPLAY_WORK/$build" OUT="$label" \
    bash "replay/$build/kit/run_ab.sh"
}
```

On a machine with just one kind of core, run `export KIT_CORE_write= KIT_CORE_aging=` before `OUT=order` and the measurements. This disables the core-kind check and leaves the CPU quota in place. Count all jobs together against the available CPUs.

Before starting a size, run its `keep` step in another terminal for the relevant build. It warms the rows and keeps them in memory for 12 hours. Wait for the resident shares to print, then start the timed run. Restart the keeper when it expires. For example, for the first hnswlib run, start this in the other terminal with the same `KIT_DATA` and `REPLAY_WORK` settings.

```bash
KIT_WORK="$REPLAY_WORK/52bb8df2" OUT=keep-100k \
  bash replay/52bb8df2/kit/run_ab.sh
```

Then run the label in the shell that defines `measure`.

```bash
measure 52bb8df2 hnswlib-100k-write-r1
```

For 1m use `keep-1m` and the 1m labels. Start the labels in the printed order within each test. The tests can run together. Across all builds, run at most four write-heavy and six sliding-window jobs at once on the original machine, fewer when memory is tight. Leave room for the rows and mapped files in memory. The kit checks each job's limits. You control how many run together.

### Check the repeats and make new tables

Use the release summarizer across the three new result folders. It prints the tables and the labels still due. Run those labels with the same build and limits until the list is empty. The [repeat rule](#repeats) decides which groups get two extra runs. If the summary excludes a run for disk waits, move its folder aside before repeating that label.

```bash
uv run --no-project python -I kit/summary.py replay/*/kit/results \
  --settings kit/settings.tsv > replay/tables.md
sed -n '1,/^## /{ /^- /p; }; /^## Runs still due/,$p' replay/tables.md
```

A run with a `RAN` marker can count even if the command returned an error, for example on a library crash. Check the marker and [the exclusion rules](#when-a-run-does-not-count). Compare the new `LINE` and `env.txt` with those in the release for each matching label. The two SHA-256 values in `env.txt` are the driver and adapter binaries, in that order.
