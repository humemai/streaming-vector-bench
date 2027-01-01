# Cohere and SIFT under the same load

14 vector search libraries and an exact scan, searched while their vectors change, at 100,000 and one million vectors of Cohere (cosine, 768 dimensions) and SIFT (squared L2, 128 dimensions). Each run offers 500 operations per second with two CPUs' worth of time. [The method](../../docs/paired.md) has the workloads and every setting.

A library passes a dataset and size when three runs of the growth workload and three of the sliding window all keep the 99th percentile of search time, waiting included, at or under 100 ms, with no crash, memory kill, or invalid result. 32 of 56 cases pass. DiskANN3, hnswlib, and Qdrant Edge pass all four.

| Library | Cohere 100K | SIFT 100K | Cohere 1M | SIFT 1M |
| --- | --- | --- | --- | --- |
| DiskANN3 | pass | pass | pass | pass |
| hnswlib | pass | pass | pass | pass |
| Qdrant Edge | pass | pass | pass | pass |
| FAISS | pass | pass | too slow | pass |
| NGT | pass | pass | too slow | pass |
| USearch | pass | pass | too slow | pass |
| Lucene | pass | pass | too slow | too slow |
| RaBitQ-Library | too slow | pass | too slow | pass |
| SVS | pass | too slow | pass | too slow |
| VSAG | pass | pass | too slow | too slow |
| zvec | pass | pass | too slow | too slow |
| ScaNN | out of memory | pass | out of memory | out of memory |
| JVector | too slow | too slow | too slow | too slow |
| Lance | too slow | too slow | too slow | too slow |
| Exact scan (reference) | too slow | pass | too slow | too slow |

## Tables

Search time, recall, and memory for the passing cases, with the median and range of three runs, and the list of failed and skipped runs:

- [Cohere 100K](cohere-100k.md)
- [SIFT 100K](sift-100k.md)
- [Cohere 1M](cohere-1m.md)
- [SIFT 1M](sift-1m.md)

Compare libraries within one table and one workload. Data and distance function both change between Cohere and SIFT.

## Files

| Path | Holds |
| --- | --- |
| `runs/<dataset>/<size>/` | The files of the 233 counted runs. `write` is growth and `aging` is the sliding window. |
| `evidence/` | The tuning sweeps that chose each library's number width (no rescoring) |
| `overlap-*.json` | What ran beside each run, and how each attempt was counted |
| [`controls/`](controls/README.md) | Solo against shared runs on the same host |
| [`new-index/`](new-index/README.md) | Memory of each index built again, before and after freed memory is released |

Attempts made before the precision change in [#920](https://github.com/humemai/streaming-vector-bench/issues/920), and one attempt thrown out for disk waits, are not counted. The overlap files list them.

Rebuild a table from the published files:

```bash
uv run --no-project python kit/direct.py report --dataset cohere --size 100k \
    --evidence results/paired/evidence results/paired/runs/cohere/100k
```

## Source of each run

All runs use the driver at `9dae2df157ba6e02f3f6c6ef98dccc354614b80f`. Each adapter was built from the commit below.

| Library | Commit |
| --- | --- |
| DiskANN3 | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
| hnswlib | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
| Qdrant Edge | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| FAISS | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| NGT | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
| USearch | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| Lucene | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
| RaBitQ-Library | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| SVS | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| VSAG | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| zvec | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| ScaNN | `c7e4e63c4d2c5a25e5f3ad51ebb955de38b3905f` |
| JVector | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
| Lance | `0702dc7189d3401c7bc49370588f3c1a2261b6bc` |
| Exact scan (reference) | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
