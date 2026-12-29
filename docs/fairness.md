# Fairness for 26.12.0

## What is equal

- The same rows and the same stream of operations, at the same pace of 300 operations per second.
- The same 2 CPUs and 2 threads, and one memory limit for every library of a test and size.
- The same recall target, and the same grid of search efforts when it is not reached.
- The same CPU instructions: every library is compiled for AVX2 (`x86-64-v3`), and the kit refuses a build that is not. [Which kernels each one used](libraries.md#cpu-instructions).
- Each library is built with its own default settings. The source of every value is in the comment above its line in `kit/settings.tsv`. Nothing is tuned.
- Only the search effort is chosen, by the same rule, on queries that are separate from the scored ones.
- The same limit on how busy the machine is: never more runs at once than the cores allow, at 2 CPUs for each run.
- Three runs each, and two more when the first three do not agree, by [one rule](method.md#repeats) for all.
- Every library is shown, also one that could not keep up. The tables give figures and no verdict.

## What is not equal

- **Vector form.** A library starts with its 8-bit form. If no search effort reaches recall .97 right after the load, it takes its next wider form (16 bit, then 32 bit). Build values stay the library's defaults. What happens to recall while the vectors change is the result, and nothing is tuned for it. A form changes both memory and recall. See [libraries](libraries.md).
- **The adapters are mine.** Every library is called through an adapter written for this benchmark. A library's authors might call it better.
- **Freed memory.** The C allocator can keep memory that a library has freed, and the process then looks bigger than the library is. The adapters of FAISS, DiskANN3, Qdrant, RaBitQ-Library, ScaNN, and VSAG give such memory back to the system once, after the build (`malloc_trim`); FAISS, Qdrant, and RaBitQ-Library also after a rebuild. For hnswlib, NGT, SVS, and USearch it would change the figure by at most 12 MiB at 100,000 vectors, and for zvec by about 30. Lance keeps the most, 500 to 1,000 MiB of about 4,000 to 5,000, but it does so during the stream and not after the build. The full tables have a column without freed memory.
- **Clean-up.** For libraries that mark deletes and have no clean-up of their own (FAISS HNSW and RaBitQ-Library), the adapter rebuilds the index when a tenth of the rows are dead. SVS and others have their own calls, and the adapter decides when to make them.
- **A shared machine.** Up to 4 write-heavy runs and 6 sliding-window runs went side by side, each kind on its own kind of cores. A run may use 2 CPUs' worth of time and has its own memory limit, but it is not tied to two chosen cores: the operating system places it, and all runs share the last cache, memory bandwidth, and the disk. A run did not always have the same neighbors. The repeated runs of a library show how much this changed its numbers: every cell of the [full tables](results.md) gives the lowest and the highest run. In my first runs up to 11 sliding-window runs shared the 12 cores that have room for 6, and the slowest searches of several libraries got slower. None of those runs are counted: all of them were made again. Later the machine ran short of memory while large runs went side by side, and the system dropped mapped files of Qdrant and Lucene that they were using. Those runs, and the Lance runs of that time, were made again with memory set aside for such files.
- **Runtimes.** Lucene and JVector run on a Java virtual machine inside the process. The heap is taken as a whole. Each Java library gets the smallest of 1, 2, 4, 8, or 12 GB with which it finishes the tests: Lucene 1 GB at 100,000 vectors and 4 GB at 1,000,000, JVector 2 GB and 12 GB (its clean-up of deleted vectors ran out of memory with 8 GB). The memory of a Java library mostly shows the heap it was given.
- **Several builds.** The runs do not all come from one build of this repository, because reviews found things to correct while the runs were going. After a correction, all runs of the libraries it touched were made again, so all runs of one library and size come from one build. FAISS HNSW, Lance, Qdrant, RaBitQ-Library, SVS, USearch, VSAG, and zvec ran from a later build than the others. For the libraries that were not run again, the later build differs only in comments, names, and options they do not use. Two small fixes came after the runs and touch no measured step: VSAG's adapter opens a saved index also when it is given other settings, and Qdrant's adapter refuses a wrong number of threads and reports the number in use. The commit of each run is in its `env.txt`. All three stay in this repository: [`52bb8df2`](https://github.com/humemai/streaming-vector-bench/tree/runs-first-build) (80 runs), [`1e8c63a4`](https://github.com/humemai/streaming-vector-bench/commit/1e8c63a40b1adf1eff4e748194ac7389183a586d) (14 runs of ScaNN), and [`0702dc71`](https://github.com/humemai/streaming-vector-bench/tree/runs-second-build) (102 runs).
- **Repeated runs.** A few runs were made again because something from outside disturbed them, for example a compiler of mine that ran beside them, or other runs that pushed a library's files out of memory. A run is never repeated because its result is bad.
- **Pauses at checkpoints.** The stream stands still while recall is measured. Lucene merges on threads of its own, and the test program first waits until they are idle, so some merges finish off the clock. This helps Lucene. The other libraries have no such threads.
- **Threads.** The threads of an operation are the library's business within the 2 CPUs. A clean-up, merge, or rebuild gets both threads in every library that can use them (FAISS, JVector, RaBitQ-Library, and zvec among them), so it is done sooner but competes with the searches. Qdrant Edge searches with its own default, a pool of four threads for each CPU it sees; they share the same 2 CPUs' worth of time.
- **CPU time of Qdrant Edge.** It searches on threads of its own. The test program also makes searches that only check results, outside the measured time, and there it cannot tell their CPU time from the rest. So the CPU seconds of Qdrant Edge in the full tables are too high, by up to about 15%. Its times, recall, and memory are not affected.

- **Qdrant's rare stops.** In two of its five sliding-window runs at 1,000,000 vectors, Qdrant Edge fell behind for a moment, by 1.1 and 5.6 seconds, at about the same place, two thirds through the stream. I found no outside cause, so both runs count. The median hides this; the highest run in the [full tables](results.md) shows it.

## Choices that are mine

Some libraries need a value that they do not give, and in a few places I left a default. Four independent reviews of the adapters against each library's documentation looked for such places. These remain:

| Library | My choice | Library's default or advice | Likely effect |
| --- | --- | --- | --- |
| FAISS HNSW, RaBitQ-Library, JVector, zvec | Clean up when a tenth of the rows are dead (zvec: added or changed) | No number is given | Less often: cheaper, but slower searches in between |
| SVS | `consolidate` at 2% deleted rows, no `compact` | No number is given; an example calls `compact` | `compact` would stop all work for a moment |
| RaBitQ-Library | A rebuild adds all rows in one call | Its documentation advises to add most vectors in the first call | Mixed: with batches of 10,000 rows, two write-heavy runs at 1,000,000 vectors had a search p99 with waits of 30 and 48 ms, a slowest operation of 674 and 1,789 ms, and a peak memory of 9,566 MiB. Compare with the [tables](results.md) |
| RaBitQ-Library | The search effort grows with the share of dead rows, by at most about a tenth, and falls back after a rebuild | Its documentation advises this, because removed rows take places in the candidate list | Helps recall between rebuilds, costs a little search time |
| FAISS HNSW, RaBitQ-Library, ScaNN | Memory for added rows reserved after the load | Grow when full | Helps: no copy of the whole index in the middle of the stream |
| VSAG | Vectors of length 1 with the L2 distance | A cosine distance, which stopped at recall .90 in 8 bits against .975 | Helps: VSAG keeps its 8-bit form |
| VSAG | Memory blocks of 2 MiB | 128 MiB | Helps memory at 100,000 vectors |
| USearch | Load with one thread | Several threads, which leave rows that no search finds ([issue 735](https://github.com/unum-cloud/usearch/issues/735)) | Hurts the load time |
| NGT | A search follows all links of a row, the default of the C++ library | 40 links in its command line and Python tools | Mixed, one run each at 100,000 vectors: with 40 links the search p99 with waits was 3.3 ms instead of 5.7 in the write-heavy test, and 15.8 ms instead of 9.7 in the sliding-window test |
| Lance | Old versions removed after 10 seconds | After two weeks | Helps disk use a lot |
| Lance | HNSW inside one partition | "Start with IVF_RQ" for most uses | Not tested; this benchmark compares graphs where a library has one |
| JVector | 32-bit floats | An 8-bit form, AINT8, that its documentation calls experimental | Not tested; experimental forms are left out |

## Other ways that were tried

The tables have one line for each library. Three libraries can be used in two ways that both make sense, so I ran the second way too, at least at 100,000 vectors, and kept one of them:

- **FAISS.** Its HNSW index is in the tables. It cannot delete, so the adapter marks dead rows and rebuilds. Its IVF index (1,024 lists) can delete. In the write-heavy test its search p99 with waits was 4 to 9 ms, but in the sliding-window test it was between 285 ms and 19 s in three runs.
- **VSAG.** A delete only marks the row, which is the library's default, so memory grows with every delete. Its forced removal takes the row out of the graph and frees the memory. With it, recall@10 fell to .945 in the write-heavy test. With marks only it stayed at .965. In the sliding-window test at 100,000 vectors it is the other way around: with marks only, more than three dead rows for each live one slow the searches until they fall behind, while the forced removal keeps up (recall@10 .949 to .951, search p99 with waits 71 to 322 ms in three runs). At 1,000,000 vectors the forced removal did not keep up in either test. So each way keeps up in two of the four tests. Marks only is in the tables because it is the library's default, keeps recall up, and is much faster in the write-heavy test. If your collection is small and its rows are replaced again and again, use the forced removal.
- **Lucene.** It shows a write to searches only after a refresh. Its documentation advises a refresh on a timer, but then the next search would miss the write, and here every write must be visible at once. So the adapter refreshes after every write. A refresh before the first search after a write gave a lowest recall@10 of .941 in one write-heavy run, against .958. With Lucene's default merge and buffer settings as well, it was .933.

No setting was tuned, and this costs some libraries more than others. One case that I know of: the 8-bit codes of DiskANN3 need a range, and its documentation calls 2 standard deviations a good starting value. With that range its in-memory index stops at recall .964 after loading the 100,000 vectors of these tests, in three loads out of three, so it runs with 16-bit floats here. With a range of 3 standard deviations the same index passes .97. In earlier runs of mine at 1,000,000 vectors, with a store of my own around its graph, a range of 3 reached .968 to .970 in 8 bits and used about half the memory. The tables do not show that, because it is a tuned value.

The adapters are checked by one conformance test before anything is measured (results against exact search, deleted rows never returned, errors instead of crashes).
