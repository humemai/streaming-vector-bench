# Cohere and SIFT under the same load

14 vector search libraries and, as a reference, an exhaustive scan of 8-bit codes, searched while their vectors change, at 100,000 and one million vectors of Cohere (cosine, 768 dimensions) and SIFT (squared L2, 128 dimensions). Each run offers 500 operations per second with two CPUs' worth of time. [The method](../../docs/paired.md) has the workloads and every setting.

A library passes a dataset and size when three runs of the growth workload and three of the sliding window all keep the 99th percentile of search time, waiting included, at or under 100 ms, with no crash, memory kill, or invalid result. 32 of 56 cases pass. DiskANN3, hnswlib, and Qdrant Edge pass all four.

Correction, 2 January 2027: Qdrant Edge built the graphs of segments of 30,000 vectors or more with its PiPNN builder, which does not use `ef_construct`, so the listed value of 100 did not apply to those graphs. The measured numbers are unchanged.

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
| Scan of 8-bit codes (reference) | too slow | pass | too slow | too slow |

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
| `evidence/` | The tuning sweeps that chose each library's number width (no rescoring), and in [`binaries.tsv`](evidence/binaries.tsv) the binaries behind each |
| `overlap-*.json` | What ran beside each run, and how each attempt was counted |
| [`controls/`](controls/README.md) | Solo against shared runs on the same host |
| [`new-index/`](new-index/README.md) | Memory of each index built again, before and after freed memory is released |

Of the 233 counted runs, 196 are from the first series and were left unchanged by the precision change in [#920](https://github.com/humemai/streaming-vector-bench/issues/920), and 37 were run after it. The 18 runs it replaced are not counted. Neither is one Lance attempt on Cohere 100K, thrown out for disk waits: 1 of its 813 searches took over 2 ms with a major page fault, more than one in 1,000, and it did not reach its memory limit. [Its files](excluded/cohere/lance-100k-aging-r1/) are kept. The overlap files list every attempt.

Rebuild a table from the published files, in a checkout of release 27.1.0:

```bash
uv run --no-project python kit/direct.py report --dataset cohere --size 100k \
    --evidence results/paired/evidence results/paired/runs/cohere/100k results/paired/excluded/cohere
```

The last folder holds the attempt that was thrown out, which the table lists and does not count. The other three tables have none, so leave it out for them.

## Binaries behind the tuning sweeps

[`evidence/binaries.tsv`](evidence/binaries.tsv) names, for every sweep, what made it and the SHA-256 of the driver and adapter binaries, as recorded at the time. 41 sweeps are the tuning of a growth run. The other 35 come from screening jobs, which tune and stop, with a separate tuner built at [`30e3a8ed`](https://github.com/humemai/streaming-vector-bench/commit/30e3a8edc9acc25a50cb416bbb8d8f5e43ee767a). Every screening job used an adapter binary that counted runs also used. SVS has 8-bit codes only in its plain index, so its 8-bit sweeps on Cohere use that build, as its SIFT runs do.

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
| Scan of 8-bit codes (reference) | `52bb8df2374a2fd032bd79aa2c7ead49c6f250ab` |
