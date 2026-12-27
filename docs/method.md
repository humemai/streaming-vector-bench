# Method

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

## Running it

You need Linux, a C and C++ compiler, CMake, Rust through rustup, [uv](https://docs.astral.sh/uv/), and for Lucene and JVector a JDK (`KIT_JDK`). Some libraries need more; each adapter folder has its fetch and build scripts.

The data is two files in `KIT_DATA`: a pool of rows and a file of 5,000 queries, both Cohere embeddings of Wikipedia text with 768 numbers. They are the files of the Wikipedia-Cohere set of [Big ANN Benchmarks](https://github.com/harsha-simhadri/big-ann-benchmarks/blob/main/benchmark/datasets.py): [`wikipedia_query.bin`](https://comp21storage.z5.web.core.windows.net/wiki-cohere-35M/wikipedia_query.bin) and the first 10,000,000 rows (30,720,000,008 bytes) of [`wikipedia_base.bin`](https://comp21storage.z5.web.core.windows.net/wiki-cohere-35M/wikipedia_base.bin), saved as `wikipedia_base_prefix10M.bin`. The whole base file is 107.5 GB, so ask the server for that byte range only. The set was made for the inner product; here the distance is cosine, and the exact answers are computed by the kit. The answers published with the set are not used, and recall here does not compare with recall on this set under the inner product: over the first 100,000 rows, the two distances share only about 18% of the 10 nearest rows (500 queries). That source states no license for the vectors, so they are not copied into this repository. A file is a 32-bit row count, a 32-bit dimension, and 32-bit floats. The names and the row ranges are in `kit/config.env`.

Set `COMMIT` in `kit/config.env` to the commit to build (or `KIT_SRC` to a checkout), then run `bash kit/sums.sh`. A label is one step:

```sh
cd kit
OUT=build bash run_ab.sh
OUT=data bash run_ab.sh
OUT=truth-100k bash run_ab.sh
OUT=smoke bash run_ab.sh
OUT=order bash run_ab.sh
OUT=keep-100k bash run_ab.sh &
systemd-run --user --scope -p CPUQuota=200% -p MemoryMax=8G -p MemorySwapMax=0 env OUT=hnswlib-100k-write-r1 bash run_ab.sh
OUT=summary bash run_ab.sh
```

A timed run refuses to start unless its control group limits it to 2 CPUs and to the memory of its size and test, with no swap (`memory.swap.max` of 0 on a machine that has swap). On a processor with performance and efficiency cores, write-heavy runs go on the first kind and sliding-window runs on the second (`AllowedCPUs=` of systemd, or empty `CORE_write` and `CORE_aging` in the config to switch the check off).
