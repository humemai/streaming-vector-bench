# streaming-vector-bench

Which vector search library stays fast, small, and accurate when its vectors keep changing (adds, updates, deletes)?

14 libraries that run inside your own program, no database servers.

Every library runs in one process, on the CPU, through the same two tests at 100,000 and 1,000,000 vectors of 768 numbers:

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

One table for each size, with both tests side by side. After the load, each library gets the lowest search effort that reaches recall@10 of 0.97. That effort then stays the same, and the tables show the recall and the times that came out while the vectors changed.

All runs are on one machine. Within a test every library runs on the same kind of core: performance cores for write-heavy, the slower efficiency cores for the sliding window. So compare the libraries within a test, not the times of one test with those of the other.

### 100,000 vectors

<!-- table:100k -->
No results yet.
<!-- /table -->

### 1,000,000 vectors

<!-- table:1m -->
No results yet.
<!-- /table -->

## How to read the tables

- A cell is the median of the runs that ended with a result; column "runs" gives their number in the two tests. A library has three runs of each test, or five when the first three did not agree ([the rule](docs/method.md#repeats)). The [full tables](docs/results.md) have each test on its own, with the lowest and the highest run and more measures: the search call alone, adds, updates, processor time, and disk.
- Libraries that finished both tests in every run come first, then the order is by "search p99 with waits" in the test where it is worse. That is the slowest 1% of searches during the stream, including the wait behind a write or a clean-up. One thread sends all operations in order, so a search also waits when the write before it does; an application that searches from its own threads can see shorter waits.
- "Vector form" is how a library stores the numbers of a vector for its search. Each one starts with 8 bits and takes a wider form only when it cannot reach recall@10 of 0.97 after the load ([forms](docs/libraries.md)). A wider form needs more memory.
- Every library is shown. The column "notes" says when one could not keep up, crashed, ran out of memory, or returned a deleted row.
- "Could not keep up, stopped early" means that the run stopped because an operation ended more than 30 seconds late. Its other figures cover only the part before that.
- Read recall first: "lowest recall@10" is the worst checkpoint of the stream. A library that lost recall did less work for each search, so its times do not compare with the others.
- "Peak memory" is the library's own memory without what the test program holds. RaBitQ-Library is the exception: it needs the original vectors for its rebuild and leaves them with the program, so they are added. "Load time" is from the write-heavy test, which runs on the faster cores.
- A line marked "reference" is there to compare against and is not a competitor.
- Several runs went side by side on one machine, never more than its cores allow. Read small differences as equal.

## Libraries

DiskANN3, FAISS, hnswlib, JVector, Lance, Lucene, NGT, Qdrant (Edge), RaBitQ-Library, ScaNN, SVS, USearch, VSAG, zvec, and an exact scan with FAISS as a reference line. Where a library can be used in more than one way, the tables show the way that did best. Versions, vector forms, how each one changes its data, and what is not in the test: [libraries](docs/libraries.md).

## How the comparison is kept fair

Within a test: same rows, same stream, same pace, same kind of core, 2 CPUs and 2 threads, same recall target. Each library is built with its own default settings (the source of every value is in `kit/settings.tsv`); only the search effort is chosen, on queries that are not scored. Not everything is equal: vector forms differ, the adapters are mine, and some libraries are Java. Details: [fairness](docs/fairness.md).

## Found a mistake, or a better way to use a library?

I probably do not get the best out of every library: each one is used with its default build settings, through an adapter that I wrote. If you know a library better, or maintain it, please [open an issue](https://github.com/humemai/streaming-vector-bench/issues) or a pull request. A link to the library's documentation or a changed setting is enough. If the correction holds, I run that library again and update the tables, and say what changed.

## How to run it

See [`kit/`](docs/method.md#running-it): put the vector files in place, then run the labels `build`, `data`, `truth-100k`, `smoke`, `keep-100k`, and the timed runs in the order that `OUT=order` prints. To add a library, see [adding a library](docs/adding-a-library.md).

## Limits

One machine, one data set, one process, warm caches, and no tuning of any library. The full list: [limits](docs/limits.md). The machine: [machine](docs/machine.md).

## History and license

The Git history before this benchmark belongs to an earlier, discontinued project. The code is licensed under Apache-2.0 (the `LICENSE` file).
