# streaming-vector-bench

How fast and accurate is vector search while you add, update, and delete rows?

This CPU benchmark compares [14 vector search libraries](docs/libraries.md) on a growing collection and a sliding window. It measures recall, memory, and search latency both with and without time spent waiting behind writes.

## Results

### Cohere and SIFT, release 27.1.0

14 libraries at 100K and 1M rows, under growth and a sliding window, at 500 mixed operations per second with no rescoring. **DiskANN3, hnswlib, and Qdrant Edge** kept search p99, waiting included, at or under 100 ms in every run at both sizes on both datasets.

[Pass and fail for every library](https://github.com/humemai/streaming-vector-bench/blob/main/results/paired/README.md) · [Method](docs/paired.md)

### Cohere, release 26.12.0

**SVS and DiskANN3** had the lowest search p99 including waits among libraries that finished both tests at 100K and 1M rows. It used 300 operations per second, and the two tests used different CPU core types, so compare libraries within each test.

[Summary](docs/summary.md) · [Full results](docs/results.md) · [Rebuild the tables](docs/method.md#regenerate-the-tables) · [Repeat the measurements](docs/method.md#running-it)

[Run the benchmark](docs/paired.md#reproduce-the-comparison) · [Add a library](docs/adding-a-library.md) · [Compare with other benchmarks](docs/related-work.md)

[Cite](https://github.com/humemai/streaming-vector-bench/blob/main/CITATION.cff) · [Report an issue](https://github.com/humemai/streaming-vector-bench/issues) · [Apache-2.0](https://github.com/humemai/streaming-vector-bench/blob/main/LICENSE)
