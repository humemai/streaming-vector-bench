# SIFT (squared L2)

500 mixed operations/s per run. Each run has a two-CPU quota on performance cores 0-7.

Write-heavy (growth) and sliding window (window) each target 20% searches and 20% updates.

Shared host, up to four concurrent jobs. Scheduled search p99 must be at most 100 ms in each run.

Three runs per workload. Each cell gives the median (minimum to maximum).

## Libraries

| Library | Size | Workload | Initial p99 (ms) | Call p99 (ms) | Scheduled p99 (ms) | Initial recall@10 | Mean recall@10 | Lowest recall@10 | Peak (MiB) | End (MiB) | Heat (%) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hnswlib | 1m | write-heavy | 0.147 (0.143 to 0.176) | 0.226 (0.225 to 0.236) | 0.311 (0.306 to 0.332) | 0.9707 (0.9706 to 0.9726) | 0.9690 (0.9689 to 0.9710) | 0.9679 (0.9677 to 0.9698) | 910.1 (910.0 to 910.2) | 876.8 (876.8 to 876.9) | 0.00 (0.00 to 0.00) |
| hnswlib | 1m | sliding window | 0.406 (0.392 to 0.415) | 0.455 (0.442 to 0.471) | 0.526 (0.510 to 0.551) | 0.9656 (0.9650 to 0.9661) | 0.9787 (0.9782 to 0.9788) | 0.9531 (0.9519 to 0.9532) | 774.5 (774.5 to 774.6) | 754.0 (754.0 to 754.0) | 0.00 (0.00 to 0.00) |
| usearch | 1m | write-heavy | 0.255 (0.242 to 0.293) | 0.354 (0.340 to 0.364) | 0.422 (0.408 to 0.432) | 0.9709 (0.9709 to 0.9709) | 0.9588 (0.9588 to 0.9588) | 0.9478 (0.9478 to 0.9478) | 616.5 (616.5 to 616.5) | 573.7 (573.7 to 573.7) | 0.00 (0.00 to 0.00) |
| usearch | 1m | sliding window | 0.731 (0.656 to 0.813) | 0.915 (0.901 to 0.931) | 0.989 (0.968 to 1.025) | 0.9653 (0.9653 to 0.9653) | 0.9533 (0.9533 to 0.9533) | 0.9090 (0.9090 to 0.9090) | 553.5 (553.4 to 554.1) | 483.5 (483.5 to 483.5) | 0.00 (0.00 to 0.00) |
| ngt | 1m | write-heavy | 1.046 (1.028 to 1.197) | 1.080 (1.077 to 1.119) | 1.142 (1.140 to 1.187) | 0.9901 (0.9901 to 0.9903) | 0.9906 (0.9906 to 0.9908) | 0.9894 (0.9892 to 0.9895) | 818.6 (818.6 to 818.7) | 818.4 (818.3 to 818.4) | 0.00 (0.00 to 0.00) |
| ngt | 1m | sliding window | 2.326 (2.127 to 2.498) | 2.247 (2.233 to 2.280) | 2.327 (2.313 to 2.365) | 0.9827 (0.9823 to 0.9827) | 0.9878 (0.9876 to 0.9879) | 0.9802 (0.9797 to 0.9805) | 765.0 (764.8 to 765.1) | 764.7 (764.5 to 764.8) | 0.00 (0.00 to 0.00) |
| faiss | 1m | write-heavy | 0.205 (0.202 to 0.227) | 0.336 (0.328 to 0.350) | 0.405 (0.396 to 0.433) | 0.9676 (0.9676 to 0.9676) | 0.9664 (0.9660 to 0.9666) | 0.9643 (0.9632 to 0.9648) | 1060.6 (1060.5 to 1061.4) | 527.4 (527.2 to 528.1) | 0.00 (0.00 to 0.00) |
| faiss | 1m | sliding window | 0.666 (0.619 to 0.742) | 0.859 (0.829 to 0.866) | 0.927 (0.898 to 0.940) | 0.9671 (0.9671 to 0.9671) | 0.9777 (0.9775 to 0.9778) | 0.9630 (0.9623 to 0.9642) | 884.9 (884.6 to 886.1) | 455.3 (455.2 to 455.4) | 0.00 (0.00 to 0.00) |
| qdrant | 1m | write-heavy | 0.151 (0.145 to 0.246) | 1.489 (1.351 to 1.744) | 1.950 (1.844 to 2.146) | 0.9707 (0.9707 to 0.9707) | 0.9679 (0.9679 to 0.9680) | 0.9653 (0.9652 to 0.9658) | 1939.7 (1939.4 to 1939.8) | 387.3 (385.8 to 388.1) | 0.00 (0.00 to 0.00) |
| qdrant | 1m | sliding window | 0.313 (0.300 to 1.096) | 0.961 (0.952 to 1.034) | 1.083 (1.067 to 1.223) | 0.9651 (0.9651 to 0.9651) | 0.9764 (0.9764 to 0.9765) | 0.9641 (0.9638 to 0.9641) | 1943.1 (1942.5 to 1944.0) | 433.6 (430.4 to 435.2) | 0.00 (0.00 to 0.00) |
| rabitq | 1m | write-heavy | 0.099 (0.094 to 0.106) | 0.189 (0.188 to 0.189) | 5.708 (5.604 to 5.871) | 0.9689 (0.9688 to 0.9689) | 0.9684 (0.9684 to 0.9684) | 0.9670 (0.9670 to 0.9672) | 2248.9 (2248.9 to 2248.9) | 1271.0 (1271.0 to 1271.1) | 0.00 (0.00 to 0.00) |
| rabitq | 1m | sliding window | 0.272 (0.267 to 0.281) | 0.376 (0.374 to 0.379) | 5.920 (5.837 to 6.010) | 0.9635 (0.9635 to 0.9636) | 0.9756 (0.9755 to 0.9758) | 0.9578 (0.9576 to 0.9579) | 1928.0 (1927.0 to 1935.9) | 1074.5 (1073.4 to 1087.1) | 0.00 (0.00 to 0.00) |
| diskann3 | 1m | write-heavy | 0.081 (0.076 to 0.083) | 0.173 (0.140 to 0.177) | 0.243 (0.209 to 0.247) | 0.9674 (0.9669 to 0.9684) | 0.9667 (0.9662 to 0.9673) | 0.9650 (0.9637 to 0.9654) | 565.7 (559.4 to 566.7) | 541.3 (541.3 to 541.4) | 0.00 (0.00 to 0.00) |
| diskann3 | 1m | sliding window | 0.201 (0.191 to 0.204) | 0.296 (0.285 to 0.304) | 0.366 (0.354 to 0.375) | 0.9646 (0.9635 to 0.9648) | 0.9804 (0.9801 to 0.9805) | 0.9579 (0.9578 to 0.9584) | 480.7 (475.1 to 483.3) | 460.3 (460.3 to 460.4) | 0.00 (0.00 to 0.00) |

## Scan reference

No qualifying runs.

## Incomplete pairs

- Failed: scann-1m-aging-r1 (killed by the memory limit)
- Skipped: scann-1m-write-r1, scann-1m-write-r2, scann-1m-write-r3, scann-1m-aging-r2, scann-1m-aging-r3
- Failed: lucene-1m-aging-r1 (search p99 over 100 ms)
- Skipped: lucene-1m-write-r1, lucene-1m-write-r2, lucene-1m-write-r3, lucene-1m-aging-r2, lucene-1m-aging-r3
- Failed: vsag-1m-aging-r1 (search p99 over 100 ms)
- Skipped: vsag-1m-write-r2, vsag-1m-write-r3, vsag-1m-aging-r2, vsag-1m-aging-r3
- Failed: lance-1m-write-r1 (search p99 over 100 ms)
- Skipped: lance-1m-write-r2, lance-1m-write-r3, lance-1m-aging-r1, lance-1m-aging-r2, lance-1m-aging-r3
- Failed: jvector-1m-aging-r1 (search p99 over 100 ms)
- Skipped: jvector-1m-write-r1, jvector-1m-write-r2, jvector-1m-write-r3, jvector-1m-aging-r2, jvector-1m-aging-r3
- Failed: svs-1m-aging-r1 (search p99 over 100 ms)
- Skipped: svs-1m-write-r1, svs-1m-write-r2, svs-1m-write-r3, svs-1m-aging-r2, svs-1m-aging-r3
- Failed: faiss-flat-1m-write-r1 (search p99 over 100 ms)
- Skipped: faiss-flat-1m-write-r2, faiss-flat-1m-write-r3, faiss-flat-1m-aging-r1, faiss-flat-1m-aging-r2, faiss-flat-1m-aging-r3
- Failed: zvec-1m-aging-r1 (search p99 over 100 ms)
- Skipped: zvec-1m-write-r1, zvec-1m-write-r2, zvec-1m-write-r3, zvec-1m-aging-r2, zvec-1m-aging-r3

## Excluded attempts

None.
