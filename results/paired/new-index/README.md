# Memory of a new index

The resident memory a run reports at its first checkpoint can include memory that the library freed while building and that the C allocator still holds. To see how much, each of the 192 runs of the passing cases was built a second time on the same host with the same build settings, and stopped before the stream. Search effort was tuned again, as in every run, and came out different from the run's in 39 of the 192. Nothing here is timed.

Each file holds three readings in KiB of the process's resident memory, less the driver's own. They leave out the vectors that the driver keeps for a library that only borrows them, as RaBitQ-Library does: for the MiB of the result tables take `(total_kib + borrowed_bytes_load / 1024) / 1024`, with a `null` counted as zero.

| Field | Read |
| --- | --- |
| `as_scored` | As a run reads it at its first checkpoint |
| `trimmed` | After glibc was asked to return freed memory (`malloc_trim`) |
| `drained_trimmed` | After background maintenance drained, and another `malloc_trim` |

Across the runs, `as_scored` is 1.00 times the first checkpoint of the matching run in the median (range 0.51 to 2.09). In 10 of 64 cases and workloads, `drained_trimmed` is more than a tenth below `as_scored` (median of three runs), the most for ScaNN on SIFT 100K, where 15% remains.

[`driver.patch`](driver.patch) is the change to the driver at `9dae2df157ba6e02f3f6c6ef98dccc354614b80f` that takes these readings. Set `SVB_NEW_INDEX_ONLY=1` to take them; without it the patched driver runs the full benchmark. The patched driver writes one record to `--out` and replaces the file, so give it a new path.
