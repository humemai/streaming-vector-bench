# streaming-vector-bench

Which vector search library stays fast, small, and accurate when its vectors keep changing (adds, updates, deletes)?

14 libraries that run inside your own program, no database servers.

Each library runs in one process on the CPU. The two tests start with 100,000 or 1,000,000 vectors.

- **Write-heavy**: a stream that is mostly adds, updates, and deletes, with a few searches between them.
- **Sliding window** (long use; `aging` in the files): a collection of constant size whose oldest rows are replaced by new ones, with some updates between them and one burst of deletes halfway. At 100,000 vectors the rows are replaced about three times over; at 1,000,000 vectors a little more than half of them are replaced, so that test says less about very long use. See [the method](docs/method.md).

## What is different here

Most well-known benchmarks build an index once and then only search it. Some change the vectors while they search, and this benchmark builds on them. It asks a practical question: which library can you install today and keep using while your data changes?

| Benchmark | Adds | Deletes | Updates of a stored row | What is compared |
| --- | --- | --- | --- | --- |
| [ann-benchmarks](https://github.com/erikbern/ann-benchmarks) | no | no | no | Many libraries |
| [VectorDBBench, streaming case](https://github.com/zilliztech/VectorDBBench) | yes | no | no | Mostly databases and services |
| [CANDY](https://arxiv.org/abs/2406.19651) | yes | no | no | Algorithms in one framework |
| [Big-ANN 2023, streaming track](https://arxiv.org/abs/2409.17424) | yes | yes | no | A DiskANN baseline and four entries |
| [CANDOR-Bench](https://doi.org/10.1145/3786630) | yes | yes | no | 19 algorithms, most of them research code |
| **This benchmark** | yes | yes | yes | 14 published libraries |

- **Updates.** A stored row gets a new vector under the same id, as when a text is edited. Many libraries have no call for it and must remove the row and add it again.
- **Libraries as you install them.** Published libraries with their own default build settings, all brought to the same recall target.
- **Memory beside speed.** Every library's peak memory and load time stand in the same table as its recall and search time.
- **Figures, not a verdict.** The tables give what was measured, also when a library falls behind. You decide what is good enough for your use.

I found no other study that runs this many published libraries through the same adds, updates, and deletes, and also reports memory. Others go further in size (up to a billion vectors) and in the number of data sets. Details and sources: [related work](docs/related-work.md).

## Results

These tables cover release 26.12.0 on 768-dimensional Cohere vectors at 300 operations per second. The separate [Cohere and SIFT comparison](docs/paired.md) starts fresh on both datasets at **500 mixed operations per second**. Both [workloads](docs/paired.md#operation-mix) target 20% searches and 20% updates. Growth adds twice as many rows as it deletes. The sliding window replaces the oldest rows first, with equal numbers of adds and deletes overall. Each run has a two-CPU quota for the driver, library, and background threads together on the same eight performance cores. The [shared-host comparison](docs/paired.md#validate-parallel-runs) runs 100K first and then 1M, with at most four concurrent jobs at either size, subject to available RAM. Before scoring each size, compare the same control alone and in a group of four. Report the slowdown and actual overlap. Each library must complete three runs of both workloads with search p99 at most 100 ms including waits in every run. This is the only latency criterion for the paired comparison. The new sliding window replaces the original collection once at both sizes.

Both workloads use the same whole-process memory ceiling at each size, 8 GiB at 100K and 22 GiB at 1M. Before writes, each run warms up on 1,000 held-out queries and times each once for initial p99. During the stream, the driver records each search with and without queueing time.

One table for each size, with both tests side by side. After the load, each library gets the lowest search effort that reaches recall@10 of 0.97. That effort then stays the same, and the tables show the recall and the times that came out while the vectors changed.

All runs are on one machine. Within a test every library runs on the same kind of core: performance cores for write-heavy, the slower efficiency cores for the sliding window. So compare the libraries within a test, not the times of one test with those of the other.

### What stands out

- **Size changes the picture.** At 100,000 vectors, 12 of the 14 libraries finished both tests in every run. At 1,000,000 it was 8: DiskANN3, FAISS, hnswlib, NGT, Qdrant Edge, RaBitQ-Library, SVS, and USearch. Lucene, ScaNN, VSAG, and zvec finished only the write-heavy test in every run there, and JVector and Lance neither.
- **Shortest waits: SVS and DiskANN3**, in both tests and at both sizes. At 1,000,000 vectors their search p99 with waits was 1.0 and 0.9 ms in the write-heavy test, and 3.0 and 3.2 ms in the sliding window. SVS needed 7,670 and 6,232 MiB for it, DiskANN3 2,204 and 1,780 MiB.
- **Peak memory differs by a factor of six.** Among the libraries that finished every run at 1,000,000 vectors, it went from 2,168 MiB (USearch) to 13,806 MiB (RaBitQ-Library) in the write-heavy test.
- **Recall held for all but one.** For every library except USearch, the median of the runs’ lowest checkpoint recalls was at least 0.956 (a run that stopped early covers only its first part). USearch fell to 0.944 and 0.940 at 100,000 vectors, and to 0.947 and 0.958 at 1,000,000.
- **Clean-up causes many of the long waits.** JVector's writes wait for its clean-up, which took 9 to 13 seconds at its longest at 100,000 vectors and 75 to 148 seconds at 1,000,000. zvec's `optimize()` and the rebuild of RaBitQ-Library run beside the searches but share their CPU time: at 1,000,000 vectors, zvec's was busy for 36 to 41% of the write-heavy test, and RaBitQ-Library's for 91 to 92% of the sliding window. VSAG has no clean-up in the form shown, and ended the sliding window at 100,000 vectors with more than three dead rows for each live one.
- **An exhaustive 8-bit scan can be enough for a small collection with few searches.** At 100,000 vectors it finished the write-heavy test with a p99 of 22 ms, recall of 0.990, and 142 MiB. With more searches (sliding window) and at 1,000,000 vectors it fell behind.

Why some libraries fall behind, and what I chose for them, is in [libraries](docs/libraries.md) and [fairness](docs/fairness.md).

### 100,000 vectors

<!-- table:100k -->
| library | vector form | write-heavy: lowest recall@10 | write-heavy: search p99 with waits (ms) | write-heavy: slowest operation (ms) | write-heavy: peak memory (MiB) | sliding window: lowest recall@10 | sliding window: search p99 with waits (ms) | sliding window: slowest operation (ms) | sliding window: peak memory (MiB) | load time (s) | runs | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| svs | 16-bit | 0.9653 | 0.5 | 2.5 | 1,243 | 0.9680 | 2.1 | 8.7 | 1,111 | 51.9 | 3 + 3 | none |
| diskann3 | 16-bit | 0.9668 | 0.4 | 3.1 | 286 | 0.9682 | 2.2 | 19.3 | 243 | 8.8 | 3 + 3 | none |
| hnswlib | 32-bit | 0.9564 | 0.7 | 48.9 | 412 | 0.9602 | 3.6 | 65.0 | 333 | 25.1 | 3 + 3 | none |
| faiss | 8-bit | 0.9588 | 0.7 | 7.9 | 300 | 0.9665 | 4.2 | 83.2 | 245 | 10.2 | 3 + 3 | none |
| qdrant | 8-bit | 0.9677 | 1.3 | 57.1 | 498 | 0.9676 | 4.5 | 117.0 | 467 | 5.4 | 3 + 3 | none |
| usearch | 16-bit | 0.9444 | 1.0 | 2.3 | 230 | 0.9397 | 5.1 | 27.7 | 187 | 34.0 | 3 + 3 | none |
| ngt | 16-bit | 0.9856 | 5.7 | 40.1 | 248 | 0.9569 | 9.7 | 369.5 | 212 | 15.7 | 3 + 3 | none |
| lucene | 8-bit | 0.9585 | 1.9 | 69.7 | 1,816 | 0.9675 | 13.5 | 129.8 | 1,725 | 34.2 | 3 + 3 | none |
| rabitq | 8-bit | 0.9683 | 13.6 | 110.1 | 1,401 | 0.9671 | 21.3 | 121.0 | 1,159 | 32.9 | 3 + 3 | none |
| zvec | 16-bit | 0.9679 | 5.4 | 26.8 | 782 | 0.9682 | 29.5 | 84.5 | 1,349 | 53.1 | 3 + 3 | none |
| scann | 4-bit + 16-bit | 0.9623 | 26.7 | 130.4 | 1,701 | 0.9693 | 286.4 | 1,065.2 | 1,350 | 11.3 | 3 + 5 | none |
| jvector | 32-bit | 0.9640 | 10,453.7 | 12,923.5 | 2,197 | 0.9687 | 6,976.9 | 10,571.3 | 2,232 | 28.9 | 3 + 3 | none |
| vsag | 8-bit | 0.9653 | 0.8 | 6.4 | 396 | 0.9631 | 16,751.1 | 20,430.4 | 531 | 63.6 | 3 + 5 | sliding window: could not keep up, stopped early (2 of 5 runs) |
| lance | 32-bit | 0.9677 | 28,495.9 | 30,179.8 | 4,959 | 0.9641 | 29,477.9 | 30,008.4 | 3,820 | 40.0 | 3 + 3 | write-heavy: could not keep up, stopped early; sliding window: could not keep up, stopped early |
| faiss-flat (reference) | 8-bit | 0.9903 | 22.0 | 59.4 | 142 | 0.9885 | 13,112.0 | 14,505.1 | 142 | 0.3 | 3 + 5 | sliding window: could not keep up, stopped early (1 of 5 runs) |
<!-- /table -->

### 1,000,000 vectors

<!-- table:1m -->
| library | vector form | write-heavy: lowest recall@10 | write-heavy: search p99 with waits (ms) | write-heavy: slowest operation (ms) | write-heavy: peak memory (MiB) | sliding window: lowest recall@10 | sliding window: search p99 with waits (ms) | sliding window: slowest operation (ms) | sliding window: peak memory (MiB) | load time (s) | runs | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| svs | 16-bit | 0.9636 | 1.0 | 230.2 | 7,670 | 0.9734 | 3.0 | 45.1 | 6,232 | 880.8 | 3 + 3 | none |
| diskann3 | 16-bit | 0.9665 | 0.9 | 19.2 | 2,204 | 0.9731 | 3.2 | 9.3 | 1,780 | 150.3 | 3 + 3 | none |
| hnswlib | 32-bit | 0.9586 | 2.1 | 99.2 | 4,001 | 0.9718 | 9.0 | 98.5 | 3,216 | 400.7 | 3 + 5 | none |
| qdrant | 8-bit | 0.9666 | 1.9 | 91.5 | 3,176 | 0.9705 | 12.1 | 163.8 | 3,173 | 71.8 | 3 + 5 | none |
| usearch | 16-bit | 0.9474 | 2.6 | 34.8 | 2,168 | 0.9576 | 13.5 | 69.5 | 1,778 | 745.1 | 3 + 3 | none |
| faiss | 8-bit | 0.9651 | 1.8 | 22.7 | 2,616 | 0.9717 | 21.2 | 111.4 | 2,256 | 188.6 | 3 + 3 | none |
| ngt | 16-bit | 0.9816 | 18.5 | 310.5 | 2,439 | 0.9724 | 108.9 | 451.9 | 1,985 | 326.1 | 3 + 5 | none |
| rabitq | 8-bit | 0.9693 | 28.0 | 175.8 | 13,806 | 0.9705 | 1,690.4 | 2,596.0 | 11,244 | 824.2 | 3 + 3 | none |
| jvector | 32-bit | 0.9708 | 2.0 | 113,972.6 | 12,599 | 0.9745 | 9.8 | 78,908.9 | 12,334 | 485.3 | 3 + 3 | write-heavy: could not keep up, stopped early; sliding window: could not keep up, stopped early |
| zvec | 16-bit | 0.9703 | 787.5 | 2,868.6 | 7,368 | 0.9741 | 23,741.2 | 30,036.4 | 6,668 | 1,236.2 | 3 + 3 | sliding window: could not keep up, stopped early |
| vsag | 8-bit | 0.9680 | 2.7 | 191.6 | 1,877 | 0.9710 | 25,191.4 | 30,001.5 | 1,508 | 1,049.6 | 3 + 5 | sliding window: could not keep up, stopped early (4 of 5 runs) |
| scann | 4-bit + 16-bit | 0.9658 | 68.8 | 776.2 | 12,331 | 0.9715 | 28,511.5 | 30,009.8 | 11,597 | 418.8 | 3 + 3 | sliding window: could not keep up, stopped early |
| lucene | 8-bit | 0.9568 | 8.0 | 348.4 | 10,096 | 0.9719 | 29,258.4 | 30,003.5 | 6,253 | 209.3 | 5 + 3 | sliding window: could not keep up, stopped early |
| lance | 32-bit | 0.9719 | 29,327.0 | 30,025.0 | 8,792 | 0.9734 | 29,262.2 | 30,040.3 | 8,118 | 553.9 | 3 + 3 | write-heavy: could not keep up, stopped early; sliding window: could not keep up, stopped early |
| faiss-flat (reference) | 8-bit | 0.9926 | 29,702.4 | 30,013.8 | 874 | 0.9900 | 29,756.4 | 30,048.7 | 874 | 2.6 | 3 + 3 | write-heavy: could not keep up, stopped early; sliding window: could not keep up, stopped early |
<!-- /table -->

## How to read the tables

- A cell is the median of the runs that ended with a result; column "runs" gives their number in the two tests. A library has three runs of each test, or five when the first three did not agree ([the rule](docs/method.md#repeats)). The [full tables](docs/results.md) have each test on its own, with the lowest and the highest run and more measures: the search call alone, adds, updates, processor time, and disk.
- Libraries that finished both tests in every run come first, then the order is by "search p99 with waits" in the test where it is worse. That is the slowest 1% of searches during the stream, including the wait behind a write or a clean-up. One thread sends all operations in order, so a search also waits when the write before it does; an application that searches from its own threads can see shorter waits.
- "Vector form" is how a library stores the numbers of a vector for its search. Each one starts with 8 bits and takes a wider form only when it cannot reach recall@10 of 0.97 after the load ([forms](docs/libraries.md)). A wider form needs more memory.
- Every library is shown. The column "notes" says when one could not keep up, crashed, ran out of memory, or returned a deleted row.
- "Could not keep up, stopped early" means that the run stopped because an operation ended more than 30 seconds late. Its other figures cover only the part before that.
- Read recall first: "lowest recall@10" is the worst checkpoint of the stream. A library that lost recall did less work for each search, so its times do not compare with the others.
- "Peak memory" is the library's own memory without what the test program holds. RaBitQ-Library is the exception: it needs the original vectors for its rebuild and leaves them with the program, so they are added. "Load time" is from the write-heavy test, which runs on the faster cores.
- Before writes, the paired `growth` and `window` workloads warm up on all 1,000 scoring queries and time one more pass for initial search p99. Effort tuning uses separate queries.
- The optional driver flag `--search-p99-limit-us 100000` stops the stream as soon as the full trace cannot meet a 100 ms search p99, including queueing. It counts only stream searches that finish over the limit. The allowed count follows the same rounded percentile rank as the final report. This replaces the per-operation delay cutoff. A single long stall counts through its effect on searches. With this flag, `meets_limits` requires a complete stream within the requested search p99, no repeated, invalid, or deleted IDs in stream search results, and no maintenance error. Recall and the slowest operation remain measurements. Combining this flag with `--max-lag-s` is an error. Omitting the p99 flag preserves the original behavior.
- For new runs, the driver subtracts the same total resident memory baseline from each phase peak and its readings within that phase, with a floor of zero. Each component reports its own increase. In 26.12.0, the driver added these increases for the end readings, so a drop in file-backed memory could put the end above the peak ([#899](https://github.com/humemai/streaming-vector-bench/issues/899)).
- A line marked "reference" is there to compare against and is not a competitor.
- Several runs went side by side on one machine, never more than its cores allow. Read small differences as equal.

## Libraries

DiskANN3, FAISS, hnswlib, JVector, Lance, Lucene, NGT, Qdrant (Edge), RaBitQ-Library, ScaNN, SVS, USearch, VSAG, zvec, and an exhaustive 8-bit scan with FAISS as a reference line. Where a library can be used in more than one way, the tables show one of them, and [fairness](docs/fairness.md#other-ways-that-were-tried) says what the other gave. Versions, vector forms, how each one changes its data, and what is not in the test: [libraries](docs/libraries.md).

[Adapter corrections after 26.12.0](docs/libraries.md#adapter-corrections-after-26120) cover small VSAG updates, simultaneous searches, and saved vector sizes, plus the search effort in RaBitQ-Library's fresh-index comparison. The published tables are unchanged.

## How the comparison is kept fair

Within a test: same rows, same stream, same pace, same kind of core, 2 CPUs and 2 threads, same recall target. Each library is built with its own default settings (the source of every value is in `kit/settings.tsv`); only the search effort is chosen, on queries that are not scored. Not everything is equal: vector forms differ, the adapters are mine, and some libraries are Java. Details: [fairness](docs/fairness.md).

## Found a mistake, or a better way to use a library?

I probably do not get the best out of every library: each one is used with its default build settings, through an adapter that I wrote. If you know a library better, or maintain it, please [open an issue](https://github.com/humemai/streaming-vector-bench/issues) or a pull request. A link to the library's documentation or a changed setting is enough. If the correction holds, I run that library again and update the tables, and say what changed.

## How to run it

For a precision check, add `--calibrate-only 1` to a driver's `run` command with a separate output file. Use the same input rows, truth, and effort grid as the planned run. The driver builds the index, measures recall on the tuning queries, writes a `kind=calibration` record with the sweep, and exits before searching held-out queries or applying writes. Keep these records separate from stream results. Use the same verified scoring binary for all measured runs.

You can [regenerate the tables](docs/method.md#regenerate-the-tables) from the 196 published runs with just Git and uv. To [repeat the measurements](docs/method.md#running-it), get the vectors, build the three revisions used in 26.12.0, and run both tests at both sizes. For a new adapter, see [adding a library](docs/adding-a-library.md).

### BIGANN SIFT with L2

For a separate run, take bytes 0 through 1,280,000,007 of [the BIGANN base](https://dl.fbaipublicfiles.com/billion-scale-ann-benchmarks/bigann/base.1B.u8bin) as `base_prefix10M.u8bin` and the full [public queries](https://dl.fbaipublicfiles.com/billion-scale-ann-benchmarks/bigann/query.public.10K.u8bin) as `query.public.10K.u8bin`. Keep the original headers. The converter checks both files against the SHA256 hashes of these downloads and widens the 128 unsigned bytes per row to float32 without scaling or normalization. Allow about 5.2 GB for the converted files on a filesystem that supports hard links. An interruption can leave a partial copy in a `.sift-stage-*` directory. Check the available space before retrying and keep any directory still in use. If conversion stops after installing the queries, repeat the same command. It reuses the query file only when every byte matches the verified conversion and the base file is absent.

For a local SIFT trial, use a fresh work directory on disk and keep these exports for all steps. To reproduce the [three-run comparison](docs/paired.md#reproduce-the-comparison), follow that guide after conversion.

```bash
export KIT_METRIC=l2 KIT_DATA="$HOME/sift-data" KIT_WORK="$HOME/sift-work" KIT_SRC="$PWD"
export KIT_SETTINGS="$PWD/docs/paired/sift.tsv"
export KIT_CORE_write=p KIT_CORE_aging=p
export BK_LUCENE_JVM_OPTS="-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC"
export BK_JVECTOR_JVM_OPTS="$BK_LUCENE_JVM_OPTS"
uv run --no-project python -I kit/sift.py base_prefix10M.u8bin query.public.10K.u8bin "$KIT_DATA"
OUT=data bash kit/run_ab.sh
```

The check should report 10,000,000 base rows and 10,000 queries, both with dimension 128. The driver uses the first 5,000 queries, with 500 through 1,499 for effort, 3,000 through 3,999 for scoring, and the rest of those 5,000 for the stream. It recomputes exact L2 neighbors over the live rows at each checkpoint. The row ranges, seed, and pace of 300 operations per second follow [the method](docs/method.md). As with Wikipedia-Cohere, recall@10 counts matching IDs in the exact top ten. When L2 scores tie, the smaller ID ranks first. Returning another ID tied at the cutoff can lower recall.

With the same exports, prepare the build and both sizes in the current checkout.

```bash
for step in build truth-100k truth-1m smoke order
do
  OUT="$step" bash kit/run_ab.sh || break
done
```

Start `OUT=keep-100k bash kit/run_ab.sh` in another terminal with the same exports. Wait for the resident shares to print and restart the keeper when it expires. For example, on a machine with performance and efficiency cores, run this label if it is in your order.

```bash
systemd-run --user --scope -p "AllowedCPUs=$(cat /sys/devices/cpu_core/cpus)" \
  -p CPUQuota=200% -p MemoryMax=8G -p MemorySwapMax=0 \
  env OUT=hnswlib-100k-write-r1 bash kit/run_ab.sh
```

Use the same performance cores for sliding window. Count both workloads and sizes together and run at most one job per two performance cores, fewer when memory is tight. For 1m change `-Xmx2g` to `-Xmx12g` in both JVM exports, start `keep-1m`, and set `MemoryMax` to 20G for write-heavy or 22G for sliding window. On a machine with one kind of core, export `KIT_CORE_write= KIT_CORE_aging=` before `order` and omit `AllowedCPUs`. Such local trials use `core any` and are outside the paired comparison. Start labels in the printed order within each test.

L2 uses `kit/results-l2/` and a separate truth cache. The default `KIT_METRIC=cos` uses `kit/results/`. The `summary` step follows the [original repeat rule](docs/method.md#repeats). For the [paired comparison](docs/paired.md#reproduce-the-comparison), use fresh kit copies with the paired driver, rate, search limit, and window lengths. Follow the shared resource limits and use the paired reporter.

## Limits

One machine, one data set, one process, warm caches, and no tuning of any library. The full list: [limits](docs/limits.md). The machine: [machine](docs/machine.md).

## How to cite

The release 26.12.0 holds these results: Taewoon Kim, *streaming-vector-bench*, 26.12.0, 2026, [doi:10.5281/zenodo.25678801](https://doi.org/10.5281/zenodo.25678801). [`CITATION.cff`](https://github.com/humemai/streaming-vector-bench/blob/main/CITATION.cff) has the same as a file for reference managers.

## History and license

The Git history before this benchmark belongs to an earlier, discontinued project. The code is licensed under Apache-2.0 (the `LICENSE` file).
