"""The fixed three-run Cohere and SIFT study. Run from the repository root.

    uv run --no-project python kit/paired.py report --dataset cohere RESULTS...
    uv run --no-project python kit/paired.py next --dataset sift RESULTS...

Repeats 1 to 3 use the seeds of SEEDS, the same for every library. Each seed has its own operation
sequence, stream lengths, and exact answers. A library that failed gets no further timed runs of that
size, and `next` then offers static-only runs (labels ending in -s1 to -s3) until both workloads have
three static readings.

Use one dataset per call. Each run uses 500 mixed operations/s and a two-CPU quota on
performance cores 0-7. Finish 100K before starting 1M. Across both datasets and workloads,
use at most four concurrent jobs, subject to RAM and controller limits. Before scoring each
size, compare solo and four-job controls. Record actual overlap and slowdown separately.
Each result directory contains the original kit run folders.
Use an empty directory for a fresh study. Run next between attempts. Its labels are alternatives,
one per pending workload. Never overlap attempts for the same dataset, library and size.
"""

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median

import heat
import summary

DATASETS = {"cohere": ("cosine", 768), "sift": ("l2", 128)}
CPUS = "0-7"
RATE = 500
# Tuned on the tuning queries with a margin of 0.005 over the 0.95 that is judged (TARGET in config.env).
TARGET = 0.955
# The one set of settings of the series: no option takes another, so nothing else can be reported as it.
SETTINGS = Path(__file__).with_name("settings.tsv")
SEARCH_P99_LIMIT_US = 100_000
SIZES = {"100k": 100_000, "1m": 1_000_000}
MIX = {"write": "growth", "aging": "window"}
REPS = range(1, 4)
SEEDS = {1: 3, 2: 4, 3: 5}
# The static test times every query that the stream asks: 5,000 less the scored and the tuning ones.
STREAM_QUERIES = 3000
# Operations, pool rows (including blended updates), and searches, for the seed of each repeat.
# The lengths follow the rules in docs/paired.md, which depend on the operation sequence.
STREAMS = {
    ("100k", "write"): ((100_110, 160_153, 19_987), (99_770, 159_860, 19_780), (100_450, 160_266, 20_177)),
    ("100k", "aging"): ((332_910, 333_127, 66_339), (333_590, 334_456, 66_356), (333_180, 332_892, 66_734)),
    ("1m", "write"): ((999_380, 1_600_010, 198_973), (1_002_200, 1_601_602, 200_434), (1_002_090, 1_602_059, 199_990)),
    ("1m", "aging"): (
        (3_333_280, 3_333_871, 666_343),
        (3_332_600, 3_332_338, 666_428),
        (3_333_060, 3_331_993, 667_062),
    ),
}
# Adds, updates, and deletes including the burst.
WRITES = {
    ("100k", "write"): ((40_083, 20_070, 19_970), (40_023, 19_837, 20_130), (40_206, 20_060, 20_007)),
    ("100k", "aging"): ((100_005, 66_561, 100_005), (100_004, 67_226, 100_004), (100_000, 66_446, 100_000)),
    ("1m", "write"): ((400_402, 199_608, 200_397), (401_363, 200_239, 200_164), (401_584, 200_475, 200_041)),
    ("1m", "aging"): (
        (1_000_001, 666_935, 1_000_001),
        (1_000_002, 666_168, 1_000_002),
        (1_000_001, 665_996, 1_000_001),
    ),
}
SETTLE = {"100k": (23_078, 23_302, 23_440), "1m": (233_934, 232_198, 233_661)}
MEMORY = {"100k": 8, "1m": 22}
GRID = "10,16,20,24,32,40,48,64,80,96,120,160,192,240,320,384,480,640,800,1000,1500,2000"
FAILURES = ("program failed", "killed by the memory limit", "a deleted row came back")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(text):
    """Reject duplicate fields and non-finite numbers, which json.loads normally accepts."""

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON field")
        return obj

    def finite(token):
        value = float(token)
        require(math.isfinite(value), "non-finite JSON number")
        return value

    obj = json.loads(text, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)
    require(isinstance(obj, dict), "expected a JSON object")
    return obj


def number(value, name):
    require(type(value) in (float, int) and math.isfinite(value) and value >= 0, f"invalid {name}")
    return value


def count(value, name):
    require(type(value) is int and value >= 0, f"invalid {name}")
    return value


def match(record, **fields):
    for name, value in fields.items():
        actual = record[name]
        require(actual == value and type(actual) is type(value), f"unexpected {name}: {actual!r}")


@dataclass
class Library:
    name: str
    adapter: str
    params: str
    flags: dict

    def grid(self):
        return self.flags.get("grid", GRID).replace(":", ",")

    def sized(self, size):
        """The params with SQRT_N filled in, as run_ab.sh fills it."""
        return self.params.replace("SQRT_N", str(round(SIZES[size] ** 0.5)))

    def line(self, size, mix, metric, commit, rep, static=False):
        """Reproduce the exact timed LINE for the matched study."""
        n = SIZES[size]
        ops = STREAMS[size, mix][rep - 1][0]
        gigabytes = MEMORY[size]
        suffix = " metric l2" if metric == "l2" else ""
        return (
            f"{self.name} {self.sized(size)} adapter {self.adapter} commit {commit} size {size} n {n} "
            f"ops {ops} settle {SETTLE[size][rep - 1]} rate {RATE} seed {SEEDS[rep]} threads 2 "
            f"grid {self.grid()} core p memory_gb {gigabytes} rows 5000000+4800000 "
            f"scored 3000+1000 effort 500+1000 target {TARGET} search_p99_limit_us {SEARCH_P99_LIMIT_US} max_lag_s none mix {MIX[mix]}{suffix}{' static' if static else ''}"
        )


def settings(file):
    libs = {}
    for line in file.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, adapter, params, *rest = line.split("\t")
        require(len(rest) <= 1 and name not in libs, f"duplicate or malformed settings for {name}")
        for value in (name, adapter):
            require(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", value), f"invalid name {value}")
        flags = {}
        for flag in rest[0].split(",") if rest and rest[0] else ():
            key, sep, value = flag.partition("=")
            require(
                key not in flags
                and (flag == "reference" or (key in ("grid", "form", "so", "threads") and sep and value)),
                f"{name}: unexpected flag {flag}",
            )
            flags[key] = value
        parsed = parse(Library(name, adapter, params, flags).sized("100k"))
        require("heap_mb" not in parsed, f"{name}: set Java heaps in the JVM options")
        require(flags.get("threads", "2") == "2", f"{name}: expected two threads")
        lib = Library(name, adapter, params, flags)
        require("capacity_hint" not in parsed, f"{name}: capacity_hint belongs to the driver")
        require(all(number(float(x), "grid") > 0 for x in lib.grid().split(",")), f"{name}: invalid grid")
        libs[name] = lib
    require(libs, "empty settings")
    return libs


def repeat(label):
    """The repeat of a label, and whether it is a static-only run."""
    kind, rep = re.search(r"-([rs])([0-9])$", label).groups()
    return int(rep), kind == "s"


def build(folder, lib, size, mix, metric, env):
    line = (folder / "LINE").read_text().rstrip("\n")
    commit = line.split(" commit ", 1)[1].split(" ", 1)[0]
    require(re.fullmatch(r"[0-9a-f]{40}|local", commit), "invalid build commit")
    expected = lib.line(size, mix, metric, commit, *repeat(folder.name))
    require(line == expected, "LINE does not match the settings or protocol")
    require(f"line {line}" in env.splitlines(), "env.txt and LINE disagree")
    assignments = [s for s in env.splitlines() if s.startswith("core assignments:")]
    require(assignments == ["core assignments: write=p aging=p"], "expected performance cores for both workloads")
    labels = [s for s in env.splitlines() if s.startswith("label ")]
    require(
        labels == [f"label {folder.name} commit {commit} cpus {CPUS}"], "unexpected label, commit or CPUs in env.txt"
    )
    if "KIT_ANY_" not in env:
        limits = re.findall(r"^cpu.max (\d+) (\d+), memory.max (\d+)$", env, re.M)
        require(len(limits) == 1, "missing or ambiguous CPU and memory limits")
        quota, period, memory = map(int, limits[0])
        require(period > 0 and quota == 2 * period, "unexpected CPU quota")
        require(memory == MEMORY[size] * 2**30, "unexpected memory limit")
    hashes = re.findall(r"^([0-9a-f]{64})  -$", env, re.M)
    require(len(hashes) == 2, "expected driver and adapter SHA256 in env.txt")
    return commit, *hashes


# The build values each adapter's statistics hold. FAISS reports neither M nor ef_construction; ScaNN's partitions are matched above.
REPORTS = {
    "diskann3": ("R", "max_degree", "L_build", "alpha"),
    "hnswlib": ("M", "ef_construction"),
    "jvector": ("M", "ef_construction", "overflow"),
    "lance": ("m", "ef_construction", "partitions"),
    "lucene": ("M", "beam_width"),
    "ngt": ("edges", "epsilon_build"),
    "qdrant": ("m", "ef_construct"),
    "svs": ("R", "L_build"),
    "usearch": ("connectivity", "expansion_add"),
    "vsag": ("max_degree", "ef_construction"),
    "zvec": ("M", "ef_construction"),
}


def check_storage(lib, params, stats, metric, dim):
    """32-bit vectors and index, no rescoring, and the build values the library reports are the ones asked for."""
    name = lib.adapter  # a label is free to differ from its adapter
    if name in ("lance", "lucene", "qdrant"):
        match(params, rescore=False)
        match(stats, rescore=False)
    if name == "lucene":
        match(params, format="hnsw")
        match(stats, format="hnsw", encoding="FLOAT32")
    elif name == "faiss":
        index = params["index"]
        require(
            index in (("ivfflat",) if "reference" in lib.flags else ("hnswflat", "ivfflat")), "expected a float32 index"
        )
        match(params, index=index, rerank_k=0)
        match(stats, index=index, rerank_k=0, code_bytes_per_row=dim * 4)
        if index == "ivfflat":  # with more lists a search would not be exhaustive
            match(params, nlist=1)
            match(stats, nlist=1)
        require(number(stats["bytes_rerank_store"], "bytes_rerank_store") == 0, "unexpected rerank storage")
    elif name == "diskann3":
        match(params, repr="full", bits=32)
        match(stats, repr="full", bits=32, rerank_f16=False)
    else:
        match(stats, code_bits=32)
        if name == "scann":
            match(params, reorder="none", code_bits=32)
            match(stats, reorder="none", reorder_candidates=0, partitions=params["leaves"])
        elif name == "vsag":
            match(params, base="fp32", rerank="none")
            match(stats, base="fp32", rerank="none")
        elif name in ("jvector", "svs"):
            match(params, repr="full")
            match(stats, repr="full")
        elif name == "usearch":
            match(params, dtype="f32")
            match(stats, dtype="f32")
        elif name == "ngt":
            match(params, object="f32")
            match(stats, object="f32")
        elif name == "qdrant":
            match(params, quantization="none")
            match(stats, quantization="none")
            # the default, auto, builds large segments with PiPNN, which does not use ef_construct
            match(params, indexing_algorithm="hnsw")
            match(stats, indexing_algorithm="hnsw")
        elif name == "lance":
            match(params, quantization="none")
        elif name == "zvec":
            match(params, quantize="none")
        else:
            require(name == "hnswlib", f"unknown library {name}")
    for key in REPORTS.get(name, ()):  # a record without them proves nothing about what was built
        require(key in stats, f"the adapter's record has no {key}")
    built = ("M", "m", "connectivity", "max_degree", "R", "edges", "ef_construction", "ef_construct", "expansion_add",
             "beam_width", "L_build", "epsilon_build", "overflow", "partitions")  # fmt: skip
    for key in built:
        if key in params and key in stats:
            match(stats, **{key: params[key]})
    if "alpha" in params and "alpha" in stats:  # DiskANN3 reports the float32 it holds
        require(math.isclose(stats["alpha"], params["alpha"], rel_tol=1e-6), f"unexpected alpha: {stats['alpha']!r}")
    if name in ("qdrant", "lance"):  # these report the bottom layer itself
        match(stats, m0=2 * params["m"])
    off = (
        ("rescore", False),
        ("rerank", "none"),
        ("rerank_f16", False),
        ("rerank_k", 0),
        ("reorder", "none"),
        ("reorder_candidates", 0),
    )
    for key, value in off:
        for fields in (params, stats):
            if key in fields:
                match(fields, **{key: value})


def tuning(row, lib):
    """Replay the driver's ascending grid and integer bisection, including near-best misses."""
    grid = list(map(float, lib.grid().split(",")))
    actual = row["effort_grid"]
    require(isinstance(actual, list) and [number(x, "grid") for x in actual] == grid, "unexpected effort grid")
    sweep = row["sweep"]
    require(isinstance(sweep, list) and sweep, "missing sweep")
    trials = iter(sweep)

    def trial(effort, bisect):
        item = next(trials, None)
        require(isinstance(item, dict) and number(item["setting"], "setting") == effort, "incomplete or invalid sweep")
        match(item, bisect=bisect)
        recall = number(item["tune_recall"], "tune_recall")
        require(recall <= 1 and recall == round(recall, 4), "invalid recall for 1000 queries at k=10")
        return recall

    recalls = []
    for effort in grid:
        recalls.append(trial(effort, False))
        if recalls[-1] >= TARGET:
            break
    best = max(recalls)
    met = best >= TARGET
    need = TARGET if met else max(best - 0.002, 0.95 if best >= 0.95 else 0) - 1e-9
    i = next(i for i, recall in enumerate(recalls) if recall >= need)
    hi, chosen = grid[i], recalls[i]
    if i:
        lo = grid[i - 1]
        if lo.is_integer() and hi.is_integer():
            while hi - lo > max(1, math.floor(hi * 0.02)):
                mid = math.floor((lo + hi) / 2)
                recall = trial(mid, True)
                if recall >= need:
                    hi, chosen = mid, recall
                else:
                    lo = mid
    require(not list(trials), "unexpected extra trials")
    # target_met describes the grid alone, not the midpoints tried after it.
    match(row, target_met=met)
    require(number(row["setting"], "setting") == hi, "inconsistent chosen setting")
    match(row, effort_tune_recall=chosen)


def check(row, lib, failed=False):
    """What every counted run of this series must show beside its line: the storage form and the tuning sweep."""
    size = next(name for name, n in SIZES.items() if n == row["n"])
    phases = ("adapter_stats_load",) if row["kind"] == "static" else ("adapter_stats_load", "adapter_stats_end")
    for phase in phases:
        stats = row[phase]
        # A failed Java run may have no statistics left to read.
        if (
            failed
            and lib.adapter in ("lucene", "jvector")
            and (isinstance(stats, str) or (isinstance(stats, dict) and set(stats) == {"stats_error"}))
        ):
            continue
        check_storage(lib, parse(lib.sized(size)), stats, row["metric"], row["truth"]["dim"])
    tuning(row, lib)


def identity(row, label, lib, size, mix, dataset, verified_launch):
    metric, dim = DATASETS[dataset]
    n = SIZES[size]
    rep, static = repeat(label)
    ops, rows, searches = STREAMS[size, mix][rep - 1]
    # the series sends one call at a time; a driver without the option says nothing
    require(row.get("thread_mode", "one-at-a-time") == "one-at-a-time", "a run with two threads")
    match(
        row,
        arm=label,
        rep=rep,
        kind="static" if static else "core",
        cpus_allowed=CPUS,
        cpus_requested=CPUS,
        result_version=4,
        metric=metric,
        n=n,
        ops=ops,
        mix=MIX[mix],
        seed=SEEDS[rep],
        rate=float(RATE),
        threads=2,
        target=TARGET,
        tune_queries=1000,
        tune_truth_from_file=True,
    )
    if not static:
        match(row, search_p99_limit_us=SEARCH_P99_LIMIT_US, planned_searches=searches)
        require(row["max_lag_s"] is None, "unexpected per-operation delay limit")
    adapter = {"qdrant": "qdrant-edge", "rabitq": "rabitqlib"}.get(lib.adapter, lib.adapter)
    if lib.adapter == "svs" and lib.flags.get("so") == "libbk_svs_plain.so":
        adapter = "svs-plain"
    match(row["adapter"], name=adapter)
    require(metric in row["adapter"]["metrics"], "adapter does not support metric")
    expected = parse(lib.sized(size))
    expected["capacity_hint"] = count(row["capacity_hint"], "capacity_hint")
    require(
        json.dumps(row["params"], sort_keys=True) == json.dumps(expected, sort_keys=True), "params differ from settings"
    )
    require(row["effort_grid"] == list(map(float, lib.grid().split(","))), "unexpected effort grid")
    match(
        row,
        effort_rule="least effort with tune recall@10 >= target, else within 0.002 of the best, at least 0.95 when the best is",
    )
    if lib.adapter in ("lucene", "jvector"):
        flags = []
        for phase in ("adapter_stats_load", "adapter_stats_end"):
            stats = row.get(phase)
            if isinstance(stats, dict) and "jvm_args" in stats:
                require(isinstance(stats["jvm_args"], str), "invalid JVM arguments")
                flags.append(stats["jvm_args"].split())
        require(verified_launch or flags, "unverified Java launch options")
        heap = "-Xmx2g" if size == "100k" else "-Xmx12g"
        # These are the fixed x86 bridge options and the entire study override. Accepting
        # extra flags would also allow aliases such as -XX:MaxHeapSize to override -Xmx.
        expected_flags = [
            "--add-modules=jdk.incubator.vector",
            "--enable-native-access=ALL-UNNAMED",
            "-Xrs",
            "-XX:-UsePerfData",
            "-XX:UseAVX=2",
            heap,
            "-XX:ActiveProcessorCount=2",
            "-XX:+UseG1GC",
        ]
        require(all(args == expected_flags for args in flags), "unexpected JVM heap or options")
    initial = row["checkpoints"][0]
    require(initial.get("idle_timed_queries") == STREAM_QUERIES, "expected 3,000 initial search timings")
    truth = row["truth"]
    match(
        truth,
        metric=metric,
        dim=dim,
        k=10,
        version=2,
        seed=SEEDS[rep],
        mix=MIX[mix],
        n=n,
        ops=ops,
        rows=rows,
        first_row=0 if mix == "aging" else 5_000_000,
        first_scored_query=3000,
        scored_queries=1000,
        first_tune_query=500,
        tune_queries=1000,
        settle_ops=SETTLE[size][rep - 1] if mix == "aging" else None,
        checkpoints=13 if mix == "aging" else 11,
    )
    for field in ("pool", "queries"):
        require(re.fullmatch("[0-9a-f]{16}", truth[field]), f"invalid {field} fingerprint")


def slow_limit(n):
    """First count above 100 ms that reaches the driver's rounded p99 rank."""
    return n - (99 * (n - 1) + 50) // 100


def outcome(row, marker, size, mix, rep):
    """Use the full stream's search count even when only a prefix ran."""
    ops = row["ops"]
    done = count(row["ops_done"], "ops_done")
    aborted = count(row["aborted_at_op"], "aborted_at_op")
    deleted = count(row["violations_deleted_returned"], "violations_deleted_returned")
    require(0 < done <= ops and aborted in (0, done), "inconsistent operation counts")
    require(marker != FAILURES[2] or deleted, "deleted-row marker disagrees with result")

    # The unpaced burst counts toward ops_done but is absent from the delete latency record.
    paced = [row[name] for name in ("search", "add", "update", "delete")]
    total = sum(count(record["n"], "operation count") for record in paced)
    burst = 0
    if row["mix"] == "window":
        burst = count(row["aging"]["burst"]["deletes"], "burst deletes")
        require(burst == (row["n"] // 10 if done > ops // 2 else 0), "unexpected burst size")
        total += burst
    require(total == done, "inconsistent operation counts")
    writes = (row["add"]["n"], row["update"]["n"], row["delete"]["n"] + burst)
    expected = WRITES[size, mix][rep - 1]
    if done == ops:
        require(writes == expected, "unexpected write counts")
        match(row, live_end=row["n"] + writes[0] - writes[2])
    else:
        require(all(a <= b for a, b in zip(writes, expected)), "unexpected write counts")

    search = row["search"]
    n = search["n"]
    planned = row["planned_searches"]
    slow = count(search["over_100ms"], "searches over 100 ms")
    waits = count(search["over_2ms_with_major_fault"], "disk waits")
    require(n <= planned and planned - n <= ops - done and slow <= n and waits <= n, "invalid search counts")
    p99 = count(search["sched_p99_us"], "scheduled p99")
    maxima = [count(record["sched_max_us"], "scheduled maximum") for record in paced]
    require(p99 <= maxima[0] and (maxima[0] > SEARCH_P99_LIMIT_US) == bool(slow), "inconsistent search maximum")
    require((p99 > SEARCH_P99_LIMIT_US) == (slow >= slow_limit(n)), "inconsistent scheduled p99")

    limit = slow_limit(planned)
    require(slow <= limit, "too many searches over 100 ms")
    missed = slow == limit
    p99_stopped = missed and done < ops
    match(row, p99_stopped=p99_stopped)
    require(aborted == (done if p99_stopped else 0) and (p99_stopped or done == ops), "inconsistent stop")

    failures = []
    if missed:
        failures.append("search p99 over 100 ms")
    if deleted:
        failures.append("deleted ID returned")
    return ", ".join(failures)


def figures(row, share):
    checks = row["checkpoints"]
    require(len(checks) == row["truth"]["checkpoints"], "missing checkpoints")
    require([c["ckpt"] for c in checks] == list(range(len(checks))), "invalid checkpoint order")
    positions = [count(c["op"], "checkpoint position") for c in checks]
    expected = [i * row["ops"] // 10 for i in range(11)]
    if row["mix"] == "window":
        burst_end = row["ops"] // 2 + row["n"] // 10
        expected.extend([burst_end, burst_end + row["truth"]["settle_ops"]])
    require(positions == sorted(expected), "unexpected checkpoint positions")
    recalls = [number(c["recall"], "recall") for c in checks]
    require(
        max(recalls) <= 1 and min(recalls) == number(row["recall_min"], "recall_min"), "invalid or inconsistent recall"
    )
    search = row["search"]
    require(type(row["target_met"]) is bool, "invalid target flag")
    call = number(search["p99_us"], "call p99")
    scheduled = search["sched_p99_us"]
    require(call <= scheduled, "scheduled p99 below call p99")
    for phase in summary.PHASES:
        count(row["mem"][f"library_peak_{phase}"]["total_kib"], "peak memory")
    count(row["mem"]["library_end_trimmed"]["total_kib"], "end memory")
    if row["vectors_borrowed"]:
        for phase, key in (("load", "after_load"), ("end", "end")):
            borrowed = row[f"adapter_stats_{phase}"]["borrowed_bytes"]
            require(borrowed == row[f"vectors_caller_must_keep_bytes_{key}"], "inconsistent borrowed bytes")
    # The driver preserves unparseable adapter diagnostics as strings. Only
    # adapters borrowing caller storage need these stats for memory accounting.
    for source, key in [
        (row, "adapter_stats_load"),
        (row, "adapter_stats_end"),
        *((c, "adapter_stats") for c in checks),
    ]:
        stats = source.get(key)
        if stats is not None and not isinstance(stats, dict):
            require(not row["vectors_borrowed"], "invalid statistics for borrowed vectors")
            source[key] = {}
        elif stats and "borrowed_bytes" in stats:
            count(stats["borrowed_bytes"], "borrowed bytes")
    count(row["mem"]["library_start_trimmed"]["total_kib"], "start memory")
    return (
        number(checks[0]["idle_p99_us"], "initial p99") / 1000,
        call / 1000,
        scheduled / 1000,
        recalls[0],
        mean(recalls),
        min(recalls),
        summary.at_start(row),
        summary.peak(*summary.PHASES)(row),
        summary.at_end(row),
        share * 100,
        number(row["effort_tune_recall"], "tuning recall"),
    )


def static_reading(row, failed):
    """The static test of a result line: search p50 and p99 in ms, recall, and the memory the library holds before the first write.
    None of them for a failed run that cannot say how many borrowed bytes belong to its memory, or for a static test whose searches
    waited for the disk, unless the static test itself reached the memory limit, or ran while the package was throttled beyond the heat rule (both rules on
    the static test alone: the stream of a full run can be clean beside it)."""
    stats = row.get("adapter_stats_load")
    if row["vectors_borrowed"] and not (isinstance(stats, dict) and "borrowed_bytes" in stats):
        require(failed, "invalid statistics for borrowed vectors")
        return ()
    if not isinstance(stats, dict):
        row = row | {"adapter_stats_load": {}}
    elif "borrowed_bytes" in stats:  # it goes into the start memory
        count(stats["borrowed_bytes"], "borrowed bytes")
    initial = row["checkpoints"][0]
    count(row["mem"]["library_start_trimmed"]["total_kib"], "start memory")
    p50, p99 = (number(initial[f"idle_{k}_us"], f"initial {k}") for k in ("p50", "p99"))
    require(p50 <= p99, "initial p99 below p50")
    recall = number(initial["recall"], "initial recall")
    require(recall <= 1, "invalid recall")
    searches = count(initial["idle_timed_queries"], "timed searches")
    waited = count(initial["idle_over_2ms_with_major_fault"], "searches that read from the disk")
    require(waited <= searches, "more disk reads than searches")
    seconds, throttled = number(initial["idle_s"], "static test time"), initial["idle_throttled_ms"]
    # the limit of the static test alone: one reached later in the stream says nothing about these searches. None: no counter
    reached = initial["idle_memory_max_events"]
    at_limit = reached is not None and count(reached, "memory limit events") > 0
    # None: the driver could not read the counter, so nothing says the package was not throttled
    require(seconds > 0, "invalid static test time")
    hot = throttled is None or heat.too_hot(number(throttled, "throttled time") / 1000, seconds)
    if hot or (not at_limit and waited > summary.FROM_DISK * searches):
        return ()
    return p50 / 1000, p99 / 1000, recall, summary.at_start(row)


def heat_share(folder, row, env):
    """Check the original counter samples, not the rounded percentage in env.txt."""
    samples = [tuple(map(float, s.split("\t"))) for s in (folder / "heat.tsv").read_text().splitlines()]
    for i, (t, v) in enumerate(samples):
        require(math.isfinite(t) and math.isfinite(v) and v >= 0, "invalid heat counter")
        if i:
            require(t > samples[i - 1][0] and v >= samples[i - 1][1], "unordered heat samples")
    if row.get("kind") == "static":
        seconds, duration = heat.static_test(row)
        require(
            number(duration, "static test time") > 0 and number(seconds, "throttled time") >= 0,
            "invalid heat of the static test",
        )
    else:
        seconds, duration = heat.measured(samples, number(row["stream_start_unix_s"], "start of the measured time"))
    share = seconds / duration
    require(heat.message(seconds, duration) in env.splitlines(), "heat.tsv and env.txt disagree")
    return share


@dataclass
class Attempt:
    build: tuple
    truth: dict
    failure: str
    values: tuple
    static: tuple = ()
    source: str = ""


def read(folder, lib, size, mix, dataset, verify=None):
    marker = (folder / "RAN").read_text().strip()
    require(marker in ("result", *FAILURES), f"unknown RAN marker {marker!r}")
    rep, static = repeat(folder.name)
    require(not static or marker != FAILURES[2], "a static-only run has no stream to return a row in")
    env = (folder / "env.txt").read_text()
    binary = build(folder, lib, size, mix, DATASETS[dataset][0], env)
    sources = re.findall(r"^source vectors: ([0-9a-f]{64})$", env, re.M)
    require(len(sources) == 1, "missing fingerprint of the source vectors")
    source = sources[0]
    verified_launch = False
    if lib.adapter in ("lucene", "jvector"):
        heap = "-Xmx2g" if size == "100k" else "-Xmx12g"
        options = f"{heap} -XX:ActiveProcessorCount=2 -XX:+UseG1GC"
        recorded = [s for s in env.splitlines() if s.startswith("JVM options SHA256 ")]
        # Completed runs from the original launcher have jvm_args in the JSON instead.
        if recorded or marker in FAILURES[:2]:
            digest = hashlib.sha256(options.encode()).hexdigest()
            require(recorded == [f"JVM options SHA256 {digest}"], "unverified Java launch options")
            verified_launch = True
    if marker in FAILURES[:2]:
        # A kill can interrupt the JSON write. Only the marker and provenance count.
        return Attempt(binary, None, marker, (), source=source), 0
    lines = (folder / "result.jsonl").read_text().splitlines()
    require(len(lines) == 1, "expected one result JSON line")
    row = parse(lines[0])
    identity(row, folder.name, lib, size, mix, dataset, verified_launch)
    if static:
        checks = row["checkpoints"]
        require(len(checks) == 1 and checks[0]["ckpt"] == 0 and checks[0]["op"] == 0, "expected the static test alone")
        failure, measured = "", True
    else:
        failure = outcome(row, marker, size, mix, rep)
        measured = marker == "result" and not row["violations_deleted_returned"]
    if measured:
        require("rows in memory at the end: yes " in env, "missing residency check")
    share = heat_share(folder, row, env) if measured else 0
    if verify is not None and not heat.too_hot(share, 1) and summary.read_from_disk(folder) <= summary.FROM_DISK:
        # identity() has checked JVM options from the launch hash or recorded flags.
        verify(row, lib, bool(failure))
    values = () if failure or static else figures(row, share)
    static_values = static_reading(row, bool(failure))
    return Attempt(binary, row.get("truth"), failure, values, static_values, source), share


def labels(lib, size, mix, kind="r"):
    return [f"{lib}-{size}-{mix}-{kind}{i}" for i in REPS]


def collect(folders, libs, dataset, *, size_only=None, verify=None, unresolved=()):
    """Validate before issuing any labels. A failed run can have an empty result file."""
    known = {
        label: (lib, size, mix)
        for lib in (*libs, *unresolved)
        for size, mix in STREAMS
        for kind in "rs"
        for label in labels(lib, size, mix, kind)
    }
    attempts, excluded = {}, []
    for root in folders:
        require(root.is_dir(), f"missing result directory {root}")
        # The launcher logs the final heat calculation before rejecting a hot
        # run without RAN. Absence of RAN by itself says nothing about a live job.
        for log in sorted(root.glob("*/env.txt")):
            folder = log.parent
            if folder.name not in known or (folder / "RAN").exists():
                continue
            env = log.read_text()
            if "package throttled in the measured time:" not in env or "KIT_ANY_" in env:
                continue
            try:
                row = parse((folder / "result.jsonl").read_text())
                if heat.too_hot(heat_share(folder, row, env), 1):
                    if size_only is not None:
                        require(
                            folder.name in known and known[folder.name][1] == size_only,
                            f"{folder.name}: unexpected heat exclusion",
                        )
                    excluded.append((folder.name, "heat above 5%"))
            except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                raise ValueError(f"{folder.name}: {exc}") from exc
        for ran in sorted(root.glob("*/RAN")):
            folder = ran.parent
            if "KIT_ANY_" in (folder / "env.txt").read_text():
                excluded.append((folder.name, "trial override"))
                continue
            require(folder.name in known, f"unexpected label {folder.name}")
            lib, size, mix = known[folder.name]
            require(size_only is None or size == size_only, f"{folder.name}: wrong size for the selected settings")
            if lib in unresolved:
                excluded.append((folder.name, "unresolved precision"))
                continue
            try:
                attempt, share = read(folder, libs[lib], size, mix, dataset, verify)
            except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                raise ValueError(f"{folder.name}: {exc}") from exc
            attempts[folder] = attempt, share
    runs, builds, inputs = {}, {}, {}
    for folder, (attempt, share) in attempts.items():
        label = folder.name
        if attempt.failure not in FAILURES[:2] and summary.read_from_disk(folder) > summary.FROM_DISK:
            excluded.append((label, "disk waits"))
            continue
        if heat.too_hot(share, 1):
            excluded.append((label, "heat above 5%"))
            continue
        # a static-only run is nothing but its reading: one that is not accepted is no run, and the label is offered again
        if repeat(label)[1] and not attempt.failure and not attempt.static:
            excluded.append((label, "static reading rejected"))
            continue
        if label in runs:
            sys.exit(f"{label} has a counted run in two folders")
        lib, size, mix = known[label]
        driver = attempt.build[1]
        require(inputs.setdefault("driver", driver) == driver, f"{label}: driver changed")
        # each repeat has its own truth and aging pool: this says that all of them come from the same file of vectors
        require(inputs.setdefault("source", attempt.source) == attempt.source, f"{label}: different source vectors")
        require(builds.setdefault(lib, attempt.build) == attempt.build, f"{label}: build changed")
        if attempt.truth:
            fingerprint = attempt.truth["queries"]
            require(inputs.setdefault("queries", fingerprint) == fingerprint, f"{label}: different queries")
            key = size, mix, repeat(label)[0]
            require(inputs.setdefault(key, attempt.truth) == attempt.truth, f"{label}: different stream or pool")
        runs[label] = attempt
    return runs, excluded


def static_readings(runs, lib, size, mix):
    """The accepted static readings, at most one for each repeat: the timed run's, else the static-only run's."""
    for pair in zip(labels(lib, size, mix), labels(lib, size, mix, "s")):
        if found := next((runs[x].static for x in pair if x in runs and runs[x].static), None):
            yield found


def static_due(runs, lib, size, mix):
    """The next static-only run for a repeat that has no reading and gets no further timed run, or None. A static-only run that failed ends
    them for the workload."""
    for timed, alone in zip(labels(lib, size, mix), labels(lib, size, mix, "s")):
        if alone in runs:
            if runs[alone].failure:
                return None
        elif not (timed in runs and runs[timed].static):
            return alone
    return None


def schedule(libs, runs, sizes=SIZES):
    """Offer the first missing repetition of either workload. One failure stops the whole pair, and static-only runs then fill in the static
    readings that are missing."""
    for size in sizes:
        for lib in libs:
            groups = [labels(lib, size, mix) for mix in summary.NAMES]
            if any(runs[label].failure for group in groups for label in group if label in runs):
                yield from filter(None, (static_due(runs, lib, size, mix) for mix in summary.NAMES))
                continue
            for group in groups:
                first = next((label for label in group if label not in runs), None)
                if first:
                    yield first
            # a timed run whose static reading was rejected is not run again: a static-only run gives that reading
            for mix, group in zip(summary.NAMES, groups):
                if all(label in runs for label in group) and (alone := static_due(runs, lib, size, mix)):
                    yield alone


def cell(values, digits):
    if not values:
        return "none"
    return f"{median(values):.{digits}f} ({min(values):.{digits}f} to {max(values):.{digits}f})"


def report(libs, runs, excluded, dataset, sizes=SIZES):
    title = "Cohere (cosine)" if dataset == "cohere" else "SIFT (squared L2)"
    print(f"# {title}\n")
    print(f"{RATE} mixed operations/s per run. Each run has a two-CPU quota on performance cores {CPUS}.\n")
    print("Write-heavy (growth) and sliding window (window) each target 20% searches and 20% updates.\n")
    print("Shared host, up to four concurrent jobs. Scheduled search p99 must be at most 100 ms in each run.\n")
    print("Three runs per workload. Each cell gives the median (minimum to maximum).\n")
    print(
        f"Tuning recall@10 is at the chosen effort. Below {TARGET}, no value of the effort grid reached the target.\n"
    )
    headings = [
        "Library",
        "Size",
        "Workload",
        "Initial p99 (ms)",
        "Call p99 (ms)",
        "Scheduled p99 (ms)",
        "Initial recall@10",
        "Mean recall@10",
        "Lowest recall@10",
        "Start (MiB)",
        "Peak (MiB)",
        "End (MiB)",
        "Heat (%)",
        "Tuning recall@10",
    ]
    tables = {False: [], True: []}
    status = []
    for size in sizes:
        for lib, spec in libs.items():
            groups = [labels(lib, size, mix) for mix in summary.NAMES]
            alone = (x for mix in summary.NAMES for x in labels(lib, size, mix, "s"))
            if broken := [f"{x} ({runs[x].failure})" for x in alone if x in runs and runs[x].failure]:
                status.append(f"- Static test failed: {', '.join(broken)}")
            failures = [f"{x} ({runs[x].failure})" for group in groups for x in group if x in runs and runs[x].failure]
            missing = [x for group in groups for x in group if x not in runs]
            if failures or missing:
                if failures:
                    status.append(f"- Failed: {', '.join(failures)}")
                if missing:
                    state = "Skipped" if failures else "Pending"
                    status.append(f"- {state}: {', '.join(missing)}")
                continue
            for mix, group in zip(summary.NAMES, groups):
                values = list(zip(*(runs[label].values for label in group)))
                values[0] = [reading[1] for reading in static_readings(runs, lib, size, mix)]  # initial p99
                cells = [cell(v, d) for v, d in zip(values, (3, 3, 3, 4, 4, 4, 1, 1, 1, 2, 4))]
                if len(values[0]) < len(group):  # a static reading was not accepted: `next` still asks for it
                    cells[0] += f", {len(values[0])} of {len(group)} readings"
                tables["reference" in spec.flags].append([lib, size, summary.NAMES[mix], *cells])
    for reference, title in ((False, "Libraries"), (True, "Scan reference")):
        print(f"## {title}\n")
        print(summary.lines_of(headings, tables[reference]) if tables[reference] else "No qualifying runs.")
        print()
    report_static(libs, runs, sizes)
    print("## Incomplete pairs\n")
    print("\n".join(status) or "None.")
    print("\n## Excluded attempts\n")
    print("\n".join(f"- {label} ({reason})" for label, reason in excluded) or "None.")


def report_static(libs, runs, sizes):
    """Every static reading, also those of libraries that failed later or only ran the static test."""
    headings = ["Library", "Size", "Workload", "Readings", "p50 (ms)", "p99 (ms)", "Recall@10", "Start (MiB)"]
    rows = []
    for size in sizes:
        for lib in libs:
            for mix in summary.NAMES:
                found = list(static_readings(runs, lib, size, mix))
                if found:
                    cells = [cell(v, d) for v, d in zip(zip(*found), (3, 3, 4, 1))]
                    rows.append([lib, size, summary.NAMES[mix], str(len(found)), *cells])
    print("## Static test\n")
    print(f"Searches on the new index before any write, on the {STREAM_QUERIES:,} queries that the stream asks.\n")
    print(summary.lines_of(headings, rows) if rows else "No readings.")
    print()


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("report", "next"))
    cli.add_argument("--dataset", choices=DATASETS, required=True)
    cli.add_argument("--size", choices=SIZES, help="only this size, as the result folders of one kit hold it")
    cli.add_argument("folders", nargs="+", type=Path)
    args = cli.parse_args(argv)
    try:
        libs = settings(SETTINGS)
        folders = dict.fromkeys(folder.resolve() for folder in args.folders)
        sizes = (args.size,) if args.size else tuple(SIZES)
        runs, excluded = collect(folders, libs, args.dataset, size_only=args.size, verify=check)
        if args.action == "next":
            print(
                f"{RATE} mixed operations/s per run. Two-CPU quota on performance cores {CPUS}. Labels are alternatives.",
                file=sys.stderr,
            )
            print(
                "Finish 100K before starting 1M. At most four concurrent jobs across both datasets and workloads.",
                file=sys.stderr,
            )
            print(
                "Use fewer jobs for RAM or controller limits. Check solo and four-job controls before scoring each size.",
                file=sys.stderr,
            )
            print("Never overlap attempts for one dataset, library, and size.", file=sys.stderr)
            for label in schedule(libs, runs, sizes):
                print(label)
        else:
            report(libs, runs, excluded, args.dataset, sizes)
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
