#!/usr/bin/env bash
# The stress test of searches beside writes (stress.cpp), for one library: each config of it, L2 and cosine, without the lock and with it.
# Build the adapter first (its folder's Makefile, or cargo), then
#     bash run.sh <library> <libbk_*.so> [seeds]          TSAN=1 bash run.sh <library> <a ThreadSanitizer build of the .so> [seeds]
# <library>: svs lucene jvector lance diskann3 qdrant vsag usearch. Each has configs that store codes or exact vectors (exact: every returned
# distance is checked), and that reach code the small sizes would miss.
# CHURN=1: many searchers on a small index that is rewritten many times over, without the lock. It found a slot that SVS reused under a running
# search, which the default sizes missed. N, WRITES, EFFORT, DIM, SEARCHERS, METRICS and LOCKS override the sizes and the passes. Exit status 1 when any run did not pass.
#
# A ThreadSanitizer .so needs the same flags on the adapter and the library. For a Rust adapter (`RUSTFLAGS=-Zsanitizer=thread cargo
# +nightly build -Zbuild-std --target ...`) set TSAN_RUNTIME to the toolchain's librustc-nightly_rt.tsan.a: the harness links that instead.
# No ThreadSanitizer run for lucene and jvector: HotSpot's threads and memory accesses are not instrumented.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
lib="${1:?library}" so="${2:?adapter .so}" seeds="${3:-3}"
[[ "$seeds" =~ ^[1-9][0-9]*$ ]] || { echo "seeds must be a positive integer, got '$seeds'" >&2; exit 2; }
mkdir -p "$HERE/build"
if [ -z "${TSAN:-}" ]; then
  bin="$HERE/build/stress"
  ${CXX:-g++} -O2 -g -std=c++17 -Wall -Wextra -rdynamic -o "$bin" "$HERE/stress.cpp" -ldl -pthread
elif [ -z "${TSAN_RUNTIME:-}" ]; then
  bin="$HERE/build/stress-tsan"
  ${CXX:-g++} -O1 -g -std=c++17 -fsanitize=thread -DSTRESS_TSAN -rdynamic -o "$bin" "$HERE/stress.cpp" -ldl -pthread
else
  bin="$HERE/build/stress-tsan-rust"
  ${CXX:-g++} -O1 -g -std=c++17 -fsanitize=thread -DSTRESS_TSAN -c -o "$bin.o" "$HERE/stress.cpp"
  ${CXX:-g++} -rdynamic -o "$bin" "$bin.o" -Wl,--whole-archive "$TSAN_RUNTIME" -Wl,--no-whole-archive -ldl -pthread -lrt -lm
fi
n=8000 writes=30000 effort=48 searchers=2
configs=() # "distance tolerance|params"
case "$lib" in
  svs) configs=('0.01|{"repr":"f16","R":32,"L_build":200}' '0.001|{"repr":"full","R":32,"L_build":200,"consolidate_at":0.01,"compact_at":0.05}'
                '0.001|{"repr":"full","R":32,"L_build":200,"consolidate_at":0}') ;;
  lucene) configs=('-1|{"format":"sq","encoding":"UNSIGNED_BYTE","M":16,"beam_width":100,"rescore":false,"heap_mb":2048,"warmup":false}'
                   '0.001|{"format":"hnsw","M":16,"beam_width":100,"heap_mb":2048,"warmup":false}') ;;
  jvector) configs=('0.001|{"repr":"full","M":32,"beam_width":100,"cleanup_deleted_pct":10,"heap_mb":2048,"warmup":false}'
                    '0.001|{"repr":"full","M":8,"ef_construction":40,"cleanup_deleted_pct":1,"heap_mb":2048,"warmup":false}'
                    '0.001|{"repr":"pq","M":32,"cleanup_deleted_pct":5,"heap_mb":2048,"warmup":false}'
                    '0.001|{"repr":"ash","M":32,"cleanup_deleted_pct":5,"heap_mb":2048,"warmup":false}') ;;
  lance) n=3000 writes=3000
         configs=('0.001|{"quantization":"none","m":20,"ef_construction":150,"partitions":1,"nprobes":1,"rescore":false,"optimize_every":20}'
                  '0.001|{"quantization":"none","optimize_every":20,"keep_versions_s":1}') ;;
  diskann3) configs=('0.01|{"repr":"full","bits":16,"R":28,"max_degree":32,"L_build":100,"alpha":1.2}'
                     '0.001|{"repr":"full","bits":32,"R":28,"max_degree":32,"L_build":100}') ;;
  qdrant) n=6000 writes=15000
          configs=('-1|{"m":16,"ef_construct":100,"quantization":"tq8only","rescore":false,"indexing_threshold_kb":256,"full_scan_threshold_kb":64}'
                   '0.001|{"quantization":"none","indexing_threshold_kb":256,"full_scan_threshold_kb":64}') ;;
  vsag) configs=('-1|{"base":"sq8","rerank":"none","max_degree":64,"ef_construction":400,"remove_batch":0}'
                 '0.001|{"base":"fp32","rerank":"none","max_degree":32,"ef_construction":200,"remove_batch":8}') ;;
  # one searcher, so that a run without the lock shows search beside write alone: the adapter never claimed two searches at once (each uses usearch's
  # thread context 0), and two crash it
  usearch) searchers=1
           configs=('0.02|{"dtype":"bf16","connectivity":16,"expansion_add":128}' '0.001|{"dtype":"f32","connectivity":16,"expansion_add":128}') ;;
  *) echo "unknown library $lib" >&2; exit 2 ;;
esac
if [ -n "${CHURN:-}" ]; then
  n=2000 writes=40000 effort=800 searchers=24 LOCKS="${LOCKS:-0}" METRICS="${METRICS:-l2}"
  case "$lib" in
    lance) n=1000 writes=2000 searchers=8 ;;
    usearch) searchers=1 ;;
  esac
fi
export TSAN_OPTIONS="${TSAN_OPTIONS:-halt_on_error=0:report_signal_unsafe=0:exitcode=66}"
status=0
for config in "${configs[@]}"; do
  for metric in ${METRICS:-l2 cosine}; do
    for lock in ${LOCKS:-0 1}; do
      for seed in $(seq 1 "$seeds"); do
        rc=0
        "$bin" --adapter "$so" --params "${config#*|}" --dist-tol "${config%%|*}" --metric "$metric" --lock "$lock" --seed "$seed" \
          --n "${N:-$n}" --writes "${WRITES:-$writes}" --effort "${EFFORT:-$effort}" --dim "${DIM:-32}" --searchers "${SEARCHERS:-$searchers}" || rc=$?
        echo "exit=$rc config=${config#*|}"
        if [ "$rc" != 0 ]; then status=1; fi
      done
    done
  done
done
exit $status
