### 100K controls for the #919 workload

I measured a median search p99 including waits of **1.338 ms solo and 1.491 ms shared** (+11.4%) for HNSWlib on the Cohere growth test. All six reference runs passed. I kept the four-job limit for #900 and excluded the controls from the scores.

| Pair | Solo p99 (ms) | Shared p99 (ms) | Four streams together (s) | Share of reference stream |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.415 | 1.478 | 130.6 | 63.6% |
| 2 | 1.338 | 1.491 | 131.4 | 64.0% |
| 3 | 1.314 | 1.528 | 131.5 | 64.0% |

I alternated solo and shared runs. The other streams were USearch and NGT on SIFT and DiskANN3 on Cohere. The overlap column measures the intersection of the four stream intervals, excluding index builds. Every shared p99 exceeded the solo maximum. This comparison measures one reference under partial overlap. It cannot establish equal slowdowns or stable rankings across libraries.

The reference runs recorded no thermal throttling or major page faults. Time with at least one task waiting on I/O across the build and benchmark ranged from 0.0 to 11.5 ms. Those counters do not identify the cause of the slowdown. I will check 1M separately before scoring that size.
