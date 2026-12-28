"""The fixed three-run Cohere and SIFT study. Run from the repository root.

    uv run --no-project python kit/paired.py report --dataset cohere --settings SETTINGS RESULTS...
    uv run --no-project python kit/paired.py next --dataset sift --settings SETTINGS RESULTS...

Use one dataset per call. Each run uses 500 mixed operations/s and a two-CPU quota on
performance cores 0-7. Run one size at a time across both datasets and workloads.
Adapt concurrency to measured contention and RAM, up to 12 runs at 100k or 8 at 1m.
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
SEARCH_P99_LIMIT_US = 100_000
MAX_LAG_S = 30
SIZES = {"100k": 100_000, "1m": 1_000_000}
# Operations, pool rows (including blended updates), and searches for seed 3.
STREAMS = {
    ("100k", "write"): (93_700, 166_765, 10_258),
    ("100k", "aging"): (263_940, 222_239, 52_816),
    ("1m", "write"): (939_920, 1_669_009, 103_764),
    ("1m", "aging"): (2_639_570, 2_222_428, 528_344),
}
SETTLE = {"100k": 16_479, "1m": 163_873}
MEMORY = {("100k", "write"): 8, ("100k", "aging"): 8, ("1m", "write"): 20, ("1m", "aging"): 22}
GRID = "10,16,20,24,32,40,48,64,80,96,120,160,192,240,320,384,480,640,800,1000,1500,2000"
REPS = range(1, 4)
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

    def line(self, size, mix, metric, commit):
        """Reproduce the exact timed LINE, including the kit's implicit defaults."""
        n = SIZES[size]
        ops = STREAMS[size, mix][0] if mix == "aging" else "default"
        gigabytes = MEMORY[size, mix]
        suffix = " metric l2" if metric == "l2" else ""
        return (
            f"{self.name} {self.params} adapter {self.adapter} commit {commit} size {size} n {n} "
            f"ops {ops} settle {SETTLE[size]} rate {RATE} seed 3 threads 2 "
            f"grid {self.grid()} core p memory_gb {gigabytes} rows 5000000+4800000 "
            f"scored 3000+1000 effort 500+1000 search_p99_limit_us {SEARCH_P99_LIMIT_US}{suffix}"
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
        parsed = parse(params)
        require("heap_mb" not in parsed, f"{name}: set Java heaps in the JVM options")
        require(flags.get("threads", "2") == "2", f"{name}: expected two threads")
        lib = Library(name, adapter, params, flags)
        require("capacity_hint" not in parsed, f"{name}: capacity_hint belongs to the driver")
        require(all(number(float(x), "grid") > 0 for x in lib.grid().split(",")), f"{name}: invalid grid")
        libs[name] = lib
    require(libs, "empty settings")
    return libs


def build(folder, lib, size, mix, metric, env):
    line = (folder / "LINE").read_text().rstrip("\n")
    commit = line.split(" commit ", 1)[1].split(" ", 1)[0]
    require(re.fullmatch(r"[0-9a-f]{40}|local", commit), "invalid build commit")
    require(line == lib.line(size, mix, metric, commit), "LINE does not match the settings or protocol")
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
        require(memory == MEMORY[size, mix] * 2**30, "unexpected memory limit")
    hashes = re.findall(r"^([0-9a-f]{64})  -$", env, re.M)
    require(len(hashes) == 2, "expected driver and adapter SHA256 in env.txt")
    return commit, *hashes


def identity(row, label, lib, size, mix, dataset, verified_launch):
    metric, dim = DATASETS[dataset]
    n = SIZES[size]
    ops, rows, searches = STREAMS[size, mix]
    match(
        row,
        arm=label,
        kind="core",
        cpus_allowed=CPUS,
        cpus_requested=CPUS,
        result_version=3,
        metric=metric,
        n=n,
        ops=ops,
        mix=mix,
        seed=3,
        rate=float(RATE),
        search_p99_limit_us=SEARCH_P99_LIMIT_US,
        planned_searches=searches,
        threads=2,
        target=0.97,
        tune_queries=1000,
        tune_truth_from_file=True,
    )
    require(number(row["max_lag_s"], "max_lag_s") == MAX_LAG_S, "unexpected max_lag_s")
    adapter = {"qdrant": "qdrant-edge", "rabitq": "rabitqlib"}.get(lib.adapter, lib.adapter)
    if lib.adapter == "svs" and lib.flags.get("so") == "libbk_svs_plain.so":
        adapter = "svs-plain"
    match(row["adapter"], name=adapter)
    require(metric in row["adapter"]["metrics"], "adapter does not support metric")
    expected = parse(lib.params)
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
    truth = row["truth"]
    match(
        truth,
        metric=metric,
        dim=dim,
        k=10,
        version=2,
        seed=3,
        mix=mix,
        n=n,
        ops=ops,
        rows=rows,
        first_row=0 if mix == "aging" else 5_000_000,
        first_scored_query=3000,
        scored_queries=1000,
        first_tune_query=500,
        tune_queries=1000,
        settle_ops=SETTLE[size] if mix == "aging" else None,
        checkpoints=13 if mix == "aging" else 11,
    )
    for field in ("pool", "queries"):
        require(re.fullmatch("[0-9a-f]{16}", truth[field]), f"invalid {field} fingerprint")


def slow_limit(n):
    """First count above 100 ms that reaches the driver's rounded p99 rank."""
    return n - (99 * (n - 1) + 50) // 100


def outcome(row, marker):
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
    if row["mix"] == "aging":
        burst = count(row["aging"]["burst"]["deletes"], "burst deletes")
        require(burst == (row["n"] // 10 if done > ops // 2 else 0), "unexpected burst size")
        total += burst
    require(total == done, "inconsistent operation counts")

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

    # The driver checks lag first, including on the search that exhausts the p99 budget.
    lag = max(maxima) > MAX_LAG_S * 1_000_000
    limit = slow_limit(planned)
    require(slow <= limit, "too many searches over 100 ms")
    missed = slow == limit and not lag
    p99_stopped = missed and done < ops
    match(row, p99_stopped=p99_stopped)
    stopped = lag or p99_stopped
    require(aborted == (done if stopped else 0) and (stopped or done == ops), "inconsistent stop")

    failures = []
    if missed:
        failures.append("search p99 over 100 ms")
    elif lag:
        failures.append("stopped early")
    if deleted:
        failures.append("deleted ID returned")
    return ", ".join(failures)


def figures(row, share):
    checks = row["checkpoints"]
    require(len(checks) == row["truth"]["checkpoints"], "missing checkpoints")
    require([c["ckpt"] for c in checks] == list(range(len(checks))), "invalid checkpoint order")
    positions = [count(c["op"], "checkpoint position") for c in checks]
    require(
        positions[0] == 0 and positions[-1] == row["ops"] and sorted(set(positions)) == positions,
        "incomplete checkpoint sequence",
    )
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
    return (
        number(checks[0]["idle_p99_us"], "initial p99") / 1000,
        call / 1000,
        scheduled / 1000,
        recalls[0],
        mean(recalls),
        min(recalls),
        summary.peak(*summary.PHASES)(row),
        summary.at_end(row),
        share * 100,
    )


def heat_share(folder, row, env):
    """Check the original counter samples, not the rounded percentage in env.txt."""
    samples = [tuple(map(float, s.split("\t"))) for s in (folder / "heat.tsv").read_text().splitlines()]
    for i, (t, v) in enumerate(samples):
        require(math.isfinite(t) and math.isfinite(v) and v >= 0, "invalid heat counter")
        if i:
            require(t > samples[i - 1][0] and v >= samples[i - 1][1], "unordered heat samples")
    seconds, duration = heat.measured(samples, number(row["stream_start_unix_s"], "stream start"))
    share = seconds / duration
    message = f"package throttled in the measured time: {seconds:.1f} s of {duration:.1f} s ({share * 100:.2f}%)"
    require(message in env.splitlines(), "heat.tsv and env.txt disagree")
    return share


@dataclass
class Attempt:
    build: tuple
    truth: dict
    failure: str
    values: tuple


def read(folder, lib, size, mix, dataset):
    marker = (folder / "RAN").read_text().strip()
    require(marker in ("result", *FAILURES), f"unknown RAN marker {marker!r}")
    env = (folder / "env.txt").read_text()
    binary = build(folder, lib, size, mix, DATASETS[dataset][0], env)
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
        return Attempt(binary, None, marker, ()), 0
    lines = (folder / "result.jsonl").read_text().splitlines()
    require(len(lines) == 1, "expected one result JSON line")
    row = parse(lines[0])
    identity(row, folder.name, lib, size, mix, dataset, verified_launch)
    failure = outcome(row, marker)
    measured = marker == "result" and not row["violations_deleted_returned"]
    if measured:
        require("rows in memory at the end: yes " in env, "missing residency check")
    share = heat_share(folder, row, env) if measured else 0
    values = () if failure else figures(row, share)
    return Attempt(binary, row.get("truth"), failure, values), share


def labels(lib, size, mix):
    return [f"{lib}-{size}-{mix}-r{i}" for i in REPS]


def collect(folders, libs, dataset):
    """Validate before issuing any labels. A failed run can have an empty result file."""
    known = {label: (lib, size, mix) for lib in libs for size, mix in STREAMS for label in labels(lib, size, mix)}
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
                if heat_share(folder, row, env) > heat.LIMIT:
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
            try:
                attempt, share = read(folder, libs[lib], size, mix, dataset)
            except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                raise ValueError(f"{folder.name}: {exc}") from exc
            attempts[folder] = attempt, share
    runs, builds, inputs = {}, {}, {}
    for folder, (attempt, share) in attempts.items():
        label = folder.name
        if attempt.failure not in FAILURES[:2] and summary.read_from_disk(folder) > summary.FROM_DISK:
            excluded.append((label, "disk waits"))
            continue
        if share > heat.LIMIT:
            excluded.append((label, "heat above 5%"))
            continue
        if label in runs:
            sys.exit(f"{label} has a counted run in two folders")
        lib, size, mix = known[label]
        require(builds.setdefault(lib, attempt.build) == attempt.build, f"{label}: build changed")
        if attempt.truth:
            fingerprint = attempt.truth["queries"]
            require(inputs.setdefault("queries", fingerprint) == fingerprint, f"{label}: different queries")
            require(
                inputs.setdefault((size, mix), attempt.truth) == attempt.truth, f"{label}: different stream or pool"
            )
        runs[label] = attempt
    return runs, excluded


def schedule(libs, runs):
    """Offer the first missing repetition of either workload. One failure stops the whole pair."""
    for size in SIZES:
        for lib in libs:
            groups = [labels(lib, size, mix) for mix in summary.NAMES]
            if any(runs[label].failure for group in groups for label in group if label in runs):
                continue
            for group in groups:
                first = next((label for label in group if label not in runs), None)
                if first:
                    yield first


def cell(values, digits):
    return f"{median(values):.{digits}f} ({min(values):.{digits}f} to {max(values):.{digits}f})"


def report(libs, runs, excluded, dataset):
    title = "Cohere (cosine)" if dataset == "cohere" else "SIFT (squared L2)"
    print(f"# {title}\n")
    print(f"{RATE} mixed operations/s per run. Each run has a two-CPU quota on performance cores {CPUS}.\n")
    print("Scheduled search p99 must be at most 100 ms in each run.\n")
    print("Three runs per workload. Each cell gives the median (minimum to maximum).\n")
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
        "Peak (MiB)",
        "End (MiB)",
        "Heat (%)",
    ]
    tables = {False: [], True: []}
    status = []
    for size in SIZES:
        for lib, spec in libs.items():
            groups = [labels(lib, size, mix) for mix in summary.NAMES]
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
                values = zip(*(runs[label].values for label in group))
                cells = [cell(v, d) for v, d in zip(values, (3, 3, 3, 4, 4, 4, 1, 1, 2))]
                tables["reference" in spec.flags].append([lib, size, summary.NAMES[mix], *cells])
    for reference, title in ((False, "Libraries"), (True, "Scan reference")):
        print(f"## {title}\n")
        print(summary.lines_of(headings, tables[reference]) if tables[reference] else "No qualifying runs.")
        print()
    print("## Incomplete pairs\n")
    print("\n".join(status) or "None.")
    print("\n## Excluded attempts\n")
    print("\n".join(f"- {label} ({reason})" for label, reason in excluded) or "None.")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("report", "next"))
    cli.add_argument("--dataset", choices=DATASETS, required=True)
    cli.add_argument("--settings", type=Path, required=True)
    cli.add_argument("folders", nargs="+", type=Path)
    args = cli.parse_args(argv)
    try:
        libs = settings(args.settings)
        runs, excluded = collect(dict.fromkeys(folder.resolve() for folder in args.folders), libs, args.dataset)
        if args.action == "next":
            print(
                f"{RATE} mixed operations/s per run. Two-CPU quota on performance cores {CPUS}. Labels are alternatives.",
                file=sys.stderr,
            )
            print(
                "One size at a time across both datasets and workloads. At most 12 runs at 100k or 8 at 1m.",
                file=sys.stderr,
            )
            print(
                "Use lower limits for measured contention, available RAM, or a lower controller cap.", file=sys.stderr
            )
            print("Never overlap attempts for one dataset, library, and size.", file=sys.stderr)
            for label in schedule(libs, runs):
                print(label)
        else:
            report(libs, runs, excluded, args.dataset)
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
