# Cohere (cosine)

500 mixed operations/s per run. Each run has a two-CPU quota on performance cores 0-7.

Write-heavy (growth) and sliding window (window) each target 20% searches and 20% updates.

Shared host, up to four concurrent jobs. Scheduled search p99 must be at most 100 ms in each run.

Three runs per workload. Each cell gives the median (minimum to maximum).

## Libraries

| Library | Size | Workload | Initial p99 (ms) | Call p99 (ms) | Scheduled p99 (ms) | Initial recall@10 | Mean recall@10 | Lowest recall@10 | Peak (MiB) | End (MiB) | Heat (%) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hnswlib | 1m | write-heavy | 0.863 (0.844 to 0.945) | 0.962 (0.910 to 0.968) | 3.028 (2.909 to 3.241) | 0.9690 (0.9686 to 0.9692) | 0.9630 (0.9626 to 0.9631) | 0.9603 (0.9593 to 0.9605) | 3839.7 (3839.6 to 3839.8) | 3806.4 (3806.4 to 3806.4) | 0.00 (0.00 to 0.00) |
| hnswlib | 1m | sliding window | 3.267 (3.031 to 3.359) | 3.337 (3.248 to 3.385) | 6.933 (6.347 to 9.854) | 0.9653 (0.9637 to 0.9657) | 0.9561 (0.9561 to 0.9573) | 0.9465 (0.9449 to 0.9465) | 3216.0 (3216.0 to 3216.0) | 3182.7 (3182.7 to 3182.8) | 0.00 (0.00 to 0.00) |
| qdrant | 1m | write-heavy | 0.622 (0.447 to 0.895) | 1.045 (1.016 to 1.126) | 1.416 (1.270 to 1.707) | 0.9684 (0.9684 to 0.9684) | 0.9720 (0.9719 to 0.9721) | 0.9684 (0.9684 to 0.9684) | 3172.9 (3172.8 to 3173.2) | 1199.7 (1189.6 to 1204.6) | 0.00 (0.00 to 0.00) |
| qdrant | 1m | sliding window | 1.714 (1.709 to 1.715) | 3.480 (2.905 to 3.527) | 22.277 (21.727 to 22.896) | 0.9677 (0.9677 to 0.9677) | 0.9652 (0.9651 to 0.9655) | 0.9514 (0.9508 to 0.9523) | 3178.5 (3174.9 to 3178.6) | 998.1 (963.8 to 1037.1) | 0.00 (0.00 to 0.00) |
| diskann3 | 1m | write-heavy | 0.624 (0.619 to 0.704) | 0.749 (0.715 to 0.764) | 0.816 (0.781 to 0.834) | 0.9713 (0.9708 to 0.9717) | 0.9720 (0.9711 to 0.9729) | 0.9700 (0.9695 to 0.9707) | 2117.2 (2117.0 to 2117.2) | 2079.5 (2079.5 to 2079.6) | 0.00 (0.00 to 0.00) |
| diskann3 | 1m | sliding window | 2.528 (2.434 to 2.653) | 2.573 (2.480 to 2.656) | 2.953 (2.716 to 3.101) | 0.9695 (0.9694 to 0.9709) | 0.9705 (0.9702 to 0.9709) | 0.9648 (0.9627 to 0.9655) | 1779.4 (1779.3 to 1779.5) | 1742.1 (1742.1 to 1742.1) | 0.00 (0.00 to 0.00) |
| svs | 1m | write-heavy | 0.625 (0.582 to 0.635) | 0.754 (0.708 to 0.803) | 0.819 (0.772 to 0.870) | 0.9734 (0.9734 to 0.9734) | 0.9690 (0.9689 to 0.9690) | 0.9628 (0.9628 to 0.9628) | 7443.6 (7424.3 to 7444.0) | 7333.9 (7333.9 to 7338.2) | 0.00 (0.00 to 0.00) |
| svs | 1m | sliding window | 1.885 (1.837 to 2.020) | 2.169 (2.159 to 2.235) | 2.257 (2.242 to 2.332) | 0.9693 (0.9693 to 0.9693) | 0.9655 (0.9654 to 0.9657) | 0.9595 (0.9594 to 0.9596) | 6203.4 (6203.0 to 6211.7) | 6153.0 (6152.9 to 6161.0) | 0.00 (0.00 to 0.00) |

## Scan reference

No qualifying runs.

## Incomplete pairs

- Failed: usearch-1m-aging-r1 (search p99 over 100 ms)
- Skipped: usearch-1m-write-r2, usearch-1m-write-r3, usearch-1m-aging-r2, usearch-1m-aging-r3
- Failed: ngt-1m-aging-r1 (search p99 over 100 ms)
- Skipped: ngt-1m-write-r2, ngt-1m-write-r3, ngt-1m-aging-r2, ngt-1m-aging-r3
- Failed: scann-1m-aging-r1 (killed by the memory limit)
- Skipped: scann-1m-write-r1, scann-1m-write-r2, scann-1m-write-r3, scann-1m-aging-r2, scann-1m-aging-r3
- Failed: lucene-1m-write-r1 (search p99 over 100 ms)
- Skipped: lucene-1m-write-r2, lucene-1m-write-r3, lucene-1m-aging-r1, lucene-1m-aging-r2, lucene-1m-aging-r3
- Failed: faiss-1m-aging-r1 (search p99 over 100 ms)
- Skipped: faiss-1m-write-r2, faiss-1m-write-r3, faiss-1m-aging-r2, faiss-1m-aging-r3
- Failed: rabitq-1m-aging-r1 (search p99 over 100 ms)
- Skipped: rabitq-1m-write-r1, rabitq-1m-write-r2, rabitq-1m-write-r3, rabitq-1m-aging-r2, rabitq-1m-aging-r3
- Failed: vsag-1m-aging-r1 (search p99 over 100 ms)
- Skipped: vsag-1m-write-r1, vsag-1m-write-r2, vsag-1m-write-r3, vsag-1m-aging-r2, vsag-1m-aging-r3
- Failed: lance-1m-write-r1 (search p99 over 100 ms)
- Skipped: lance-1m-write-r2, lance-1m-write-r3, lance-1m-aging-r1, lance-1m-aging-r2, lance-1m-aging-r3
- Failed: jvector-1m-aging-r1 (search p99 over 100 ms)
- Skipped: jvector-1m-write-r1, jvector-1m-write-r2, jvector-1m-write-r3, jvector-1m-aging-r2, jvector-1m-aging-r3
- Failed: faiss-flat-1m-write-r1 (search p99 over 100 ms)
- Skipped: faiss-flat-1m-write-r2, faiss-flat-1m-write-r3, faiss-flat-1m-aging-r1, faiss-flat-1m-aging-r2, faiss-flat-1m-aging-r3
- Failed: zvec-1m-aging-r1 (search p99 over 100 ms)
- Skipped: zvec-1m-write-r1, zvec-1m-write-r2, zvec-1m-write-r3, zvec-1m-aging-r2, zvec-1m-aging-r3

## Excluded attempts

None.
