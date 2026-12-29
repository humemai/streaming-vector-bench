# streaming-vector-bench

How fast and accurate is vector search while you add, update, and delete rows?

This CPU benchmark compares [14 vector search libraries](docs/libraries.md) on a growing collection and a sliding window. It measures recall, memory, and search latency both with and without time spent waiting behind writes.

## Published results

On Cohere, **SVS and DiskANN3** had the lowest search p99 including waits among libraries that finished both tests at 100K and 1M rows. [Release 26.12.0](docs/summary.md) used 300 operations per second. Compare libraries within each test because the two tests used different CPU core types.

[Full results](docs/results.md) · [Rebuild the tables](docs/method.md#regenerate-the-tables) · [Repeat the measurements](docs/method.md#running-it)

## Current study

The [Cohere and SIFT study](docs/paired.md) is in progress. Both workloads run on performance cores at 500 mixed operations per second, with no rescoring.

[Run the benchmark](docs/paired.md#reproduce-the-comparison) · [Add a library](docs/adding-a-library.md) · [Compare with other benchmarks](docs/related-work.md)

[Cite the release](https://doi.org/10.5281/zenodo.25678801) · [Report an issue](https://github.com/humemai/streaming-vector-bench/issues) · [Apache-2.0](https://github.com/humemai/streaming-vector-bench/blob/main/LICENSE)
