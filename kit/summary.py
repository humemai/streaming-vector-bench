"""Writes the result tables: uv run --no-project python -I summary.py <results folder> [<results folder> ...] [--settings settings.tsv] [--into FILE]...

One short table for each size, with both tests side by side and medians, and one full table for each size and test, where a cell is the median of the counted
runs with the lowest and highest. The tables give measured figures and no verdict. Every library is shown, and the notes say when one stopped early, crashed, or
returned a deleted row. Libraries that finished (short table: both tests) come first, then by the search p99 with waits (short table: of the worse test); a reference line is last. With --into,
the text between <!-- table:<size> --> (short) or <!-- full:<size>-<test> --> (full) and <!-- /table --> of that file is replaced. Several folders are read as one; a label with a counted run in two of them is an error. Below the tables:
which runs are still due (3 runs each, 5 when the first three fall on both sides of a line of the repeat rule, see `repeat_lines`).
"""

import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import mean, median

TESTS = [("100k", "write"), ("100k", "aging"), ("1m", "write"), ("1m", "aging")]
NAMES = {"write": "write-heavy", "aging": "sliding window"}
RUNS, MORE_RUNS = 3, 5
PHASES = ("load", "save", "stream", "end")  # not the effort sweep, which is the driver's own


def ms(kind, q):
    return lambda r: r[kind][f"sched_{q}_us"] / 1000 if r[kind]["n"] else None


def call(kind, q):
    """The call alone, without the wait behind the operation before it."""
    return lambda r: r[kind][f"{q}_us"] / 1000 if r[kind]["n"] else None


def idle(q):
    """Searches back to back: the median over the checkpoints."""
    return lambda r: median(c[f"idle_{q}_us"] for c in r["checkpoints"]) / 1000


def borrowed(stats):
    """Bytes of the vectors that a library leaves with the test program and still needs."""
    return (stats or {}).get("borrowed_bytes") or 0


def peak(*phases):
    """MiB of the library's own memory at its peak in these phases, with the vectors it leaves with the test program and still needs ("borrowed_bytes")."""

    def mib(r):
        load = borrowed(r.get("adapter_stats_load"))
        stream = max(
            load, borrowed(r.get("adapter_stats_end")), *(borrowed(c.get("adapter_stats")) for c in r["checkpoints"])
        )
        held = {p: load if p in ("load", "save") else stream for p in phases}
        return max(r["mem"][f"library_peak_{p}"]["total_kib"] / 1024 + held[p] / 1048576 for p in phases)

    return mib


def at_start(r):
    """MiB before the first write, after malloc_trim: what the library holds, without freed memory that the C allocator had kept."""
    held = borrowed(r.get("adapter_stats_load"))
    start = r["mem"].get("library_start_trimmed")
    return start["total_kib"] / 1024 + held / 1048576 if start else None


def at_end(r):
    """MiB at the end of the stream after malloc_trim: what the library holds, without freed memory that the C allocator had kept."""
    held = borrowed(r.get("adapter_stats_end"))
    end = r["mem"].get("library_end_trimmed")
    return end["total_kib"] / 1024 + held / 1048576 if end else None


def slowest(r):
    return max((r[k]["sched_max_us"] for k in ("search", "add", "update", "delete") if r[k]["n"]), default=0) / 1000


STREAM_P99 = ms("search", "p99")
FROM_DISK = 0.001  # a tenth of what decides a p99

# (title, figure of one run, digits, title in the short table, where each test has it, or None)
COLUMNS = [
    ("recall@10, mean", lambda r: mean(c["recall"] for c in r["checkpoints"]), 4, None),
    ("recall@10, lowest", lambda r: min(c["recall"] for c in r["checkpoints"]), 4, "lowest recall@10"),
    ("recall@10, last", lambda r: r["checkpoints"][-1]["recall"], 4, None),
    ("search p50 back to back (ms)", idle("p50"), 3, None),
    ("search p99 back to back (ms)", idle("p99"), 3, None),
    ("search p50 in the stream (ms)", call("search", "p50"), 3, None),
    ("search p99 in the stream (ms)", call("search", "p99"), 3, None),
    ("search p99 in the stream, waits included (ms)", STREAM_P99, 1, "search p99 with waits (ms)"),
    ("slowest operation (ms)", slowest, 1, "slowest operation (ms)"),
    ("load time (s)", lambda r: r["load_s"], 1, None),
    ("peak memory in use (MiB)", peak(*PHASES), 0, "peak memory (MiB)"),
    ("peak of the first load (MiB)", peak("load"), 0, None),
    ("peak during the stream, any rebuild included (MiB)", peak("stream", "end"), 0, None),
    ("memory at the end, freed memory returned (MiB)", at_end, 0, None),
    ("add p50 (ms)", ms("add", "p50"), 3, None),
    ("update p50 (ms)", ms("update", "p50"), 3, None),
    ("operations done (%)", lambda r: 100 * r["ops_done"] / r["ops"], 0, None),
    ("CPU s per 1,000 operations", lambda r: r["cpu_s_per_1000_ops"], 3, None),
    ("disk (MB)", lambda r: r["size_end"] / 1e6 if r["size_end"] else None, 1, None),
    ("new rows not found", lambda r: r["probe_not_found"], 0, None),
    ("deleted rows returned", lambda r: r["violations_deleted_returned"], 0, None),
]


FINISHED = ("deleted row returned", "recall target not reached after the load")  # events of a run that went to its end


def events(r, *, distinguish_stops=True):
    """What happened in a run besides its figures."""
    out = []
    if r["aborted_at_op"] or r["ops_done"] < r["ops"]:
        out.append(
            "search p99 limit exceeded, stopped early"
            if distinguish_stops and r.get("p99_stopped")
            else "could not keep up, stopped early"
        )
    if r["violations_deleted_returned"]:
        out.append(FINISHED[0])
    if r["target_met"] is False:
        out.append(FINISHED[1])
    return out


def repeat_lines(r):
    """Only for the repeat rule, which was fixed before the runs: two more runs when the first three do not fall on the same side of these lines."""
    out = events(r, distinguish_stops=False)
    if r["recall_min"] < 0.95:
        out.append("recall below 0.95")
    if r["search"]["n"] and r["search"]["sched_p99_us"] > 100_000:
        out.append("search p99 with waits above 100 ms")
    if slowest(r) > 1000:
        out.append("an operation above 1 s")
    return out


def without_repeat(line):
    """A LINE without its seed, which differs between repeats. (The paired study also has other lengths per seed; paired.py reads it.)"""
    return re.sub(r" seed \d+\b", " seed -", line)


def one_schedule(lines):
    """The LINEs of the repeats without their seeds, when the seeds are one seed for all (the kit's older folders) or one for each repeat;
    else as they are, so that a mix of the two, which holds some operation sequence twice, is not comparable."""
    seeds = [m.group(1) if (m := re.search(r" seed (\d+)\b", line)) else None for line in lines]
    if len(set(seeds)) not in (1, len(seeds)):
        return set(lines)
    return {without_repeat(line) for line in lines}


def read(runs, lib, size, test):
    """(result lines, what happened in each counted run, its side of the repeat rule, run numbers that are counted, the lines they ran with)."""
    rows, happened, sides, done, ran_with = [], [], [], [], []
    for i in range(1, MORE_RUNS + 1):
        d = runs.get(f"{lib}-{size}-{test}-r{i}")
        if d is None:
            continue
        done.append(i)
        ran_with.append((d / "LINE").read_text() if (d / "LINE").is_file() else "")
        what = (d / "RAN").read_text().strip()
        lines = (d / "result.jsonl").read_text().splitlines() if (d / "result.jsonl").is_file() else []
        if lines:
            rows.append(json.loads(lines[-1]))
        # the deleted row is an event of the result line already
        end = [what] if what not in ("result", "a deleted row came back") else []
        happened.append((events(rows[-1]) if lines else []) + end)
        sides.append(frozenset((repeat_lines(rows[-1]) if lines else []) + end))
    return rows, happened, sides, done, one_schedule(ran_with)


def cell(values, digits, ends=True):
    v = [x for x in values if x is not None]
    if not v:
        return "none"
    f = f"{{:,.{digits}f}}".format
    lo, mid, hi = f(min(v)), f(median(v)), f(max(v))
    return mid if lo == hi or not ends else f"{mid} ({lo} to {hi})"


def at_memory_limit(env):
    """Whether the run reached its own memory limit, from its env.txt: what it then reads from the disk is its own doing."""
    return bool(re.search(r"memory\.events:.*\bmax [1-9]", env))


def read_from_disk(folder):
    """The share of the searches that took over 2 ms and had to read a page of a mapped file from the disk. The kernel throws such pages out when the
    machine is short of memory, which is the neighbors' doing. It is 0, so the run is counted, for what is the library's own: a run that reached its own
    memory limit (memory.events max), one that failed, and one that returned a deleted row."""
    f, env = folder / "result.jsonl", folder / "env.txt"
    lines = f.read_text().splitlines() if f.is_file() else []
    at_limit = env.is_file() and at_memory_limit(env.read_text())
    if not lines or at_limit or (folder / "RAN").read_text().strip() != "result":
        return 0
    r = json.loads(lines[-1])
    # a static-only run has no stream: its searches are those of the static test
    if r.get("kind") == "static":
        c = r["checkpoints"][0]
        return c["idle_over_2ms_with_major_fault"] / c["idle_timed_queries"]
    if r["violations_deleted_returned"]:
        return 0
    s = r["search"]
    return s.get("over_2ms_with_major_fault", 0) / s["n"] if s.get("n") else 0


def counted(folders):
    """{label: folder of its counted run} over several results folders. Not counted: a run with a KIT_ANY_ override (a trial outside the limits), and one
    in which more than FROM_DISK of the searches waited for the disk (it is due again)."""
    runs = {}
    metrics = set()
    for folder in folders:
        for ran in sorted(folder.glob("*/RAN")):
            d = ran.parent
            if (d / "env.txt").is_file() and "KIT_ANY_" in (d / "env.txt").read_text():
                continue
            if (share := read_from_disk(d)) > FROM_DISK:
                print(
                    f"- {d.name}: {share:.2%} of its searches waited for the disk: not counted. Move its folder away before it is run again",
                )
                continue
            if d.name in runs:
                sys.exit(f"{d.name} has a counted run in two folders: {runs[d.name]} and {d}")
            line = (d / "LINE").read_text().strip() if (d / "LINE").is_file() else ""
            metric = "l2" if line.removesuffix(" static").endswith(" metric l2") else "cosine"
            # A crash can leave only LINE. Older cosine runs have no metric in LINE.
            if (d / "result.jsonl").is_file() and (rows := (d / "result.jsonl").read_text().splitlines()):
                recorded = json.loads(rows[-1]).get("metric", metric)
                if line and recorded != metric:
                    sys.exit(f"{d.name}: LINE and result.jsonl disagree on the metric")
                metric = recorded
            metrics.add(metric)
            if len(metrics) > 1:
                sys.exit("summarize each metric separately")
            runs[d.name] = d
    return runs


def heat(runs, lib, size, test):
    """The highest share of the measured time that the processor was slowed by heat, over the runs, when it is above 1%."""
    shares = [0.0]
    for i in range(1, MORE_RUNS + 1):
        d = runs.get(f"{lib}-{size}-{test}-r{i}")
        if d and (d / "env.txt").is_file():
            shares += [
                float(x) for x in re.findall(r"^package throttled .*\(([0-9.]+)%\)", (d / "env.txt").read_text(), re.M)
            ]
    return f"{max(shares):.1f}%" if max(shares) > 1 else "none"


def lines_of(head, body):
    """A Markdown table. Spaces inside a cell do not break the line, except after a comma, colon, or semicolon and before "(1 of 3 runs)": a narrow page keeps
    "0.95 (0.94 to 0.96)" whole."""
    body = [[re.sub(r"(?<![,:;]) (?!\(\d+ (?:of|with) )", "\u00a0", c) for c in x] for x in body]
    return "\n".join("| " + " | ".join(x) + " |" for x in [head, ["---"] * len(head), *body])


def judged(runs, lib, size, test):
    """(result lines, number of runs as text, notes as text or "", median search p99 with waits, whether a run did not finish) of one library in one test."""
    rows, happened, _, done, ran_with = read(runs, lib, size, test)
    counts = Counter(x for v in happened for x in v)
    notes = [x if n == len(done) else f"{x} ({n} of {len(done)} runs)" for x, n in sorted(counts.items())]
    if len(ran_with) > 1:  # different settings or builds: no median over them
        rows, notes = [], ["not comparable: the runs differ in settings or build"]
    count = str(len(done)) if len(rows) == len(done) else f"{len(done)} ({len(rows)} with a result)"
    p99 = [x for x in map(STREAM_P99, rows) if x is not None]  # none: the stream ended before its first search
    return rows, count, ", ".join(notes), median(p99) if p99 else math.inf, bool(set(counts) - set(FINISHED))


def short_table(runs, libs, size, reference=(), forms={}):  # noqa: B006, read only
    """Both tests of one size side by side. The load time is that of the write-heavy test: the sliding window loads on the slower cores."""
    tests = [t for s, t in TESTS if s == size]
    out = []
    for lib in libs:
        by_test = {t: judged(runs, lib, size, t) for t in tests}
        notes = "; ".join(
            f"{NAMES[t]}: {text or 'not run'}" for t, (rows, _, text, *_) in by_test.items() if text or not rows
        )
        cells = [
            cell(map(get, by_test[t][0]), digits, False) if by_test[t][0] else "no result"
            for t in tests
            for _, get, digits, s in COLUMNS
            if s
        ]
        loads = [r["load_s"] for r in by_test["write"][0]]
        rank = (
            lib in reference,
            any(not x[0] for x in by_test.values()),
            any(x[4] for x in by_test.values()),
            max(x[3] for x in by_test.values()),
            lib,
        )
        name = f"{lib} (reference)" if lib in reference else lib
        counts = " + ".join(x[1] for x in by_test.values())
        out.append(
            (
                rank,
                [
                    name,
                    forms.get(lib, "not given"),
                    *cells,
                    cell(loads, 1, False) if loads else "no result",
                    counts,
                    notes or "none",
                ],
            )
        )
    titles = [f"{NAMES[t]}: {s}" for t in tests for *_, s in COLUMNS if s]
    head = ["library", "vector form", *titles, "load time (s)", "runs", "notes"]
    return lines_of(head, [x for _, x in sorted(out)])


def full_table(runs, libs, size, test, reference=()):
    """(the full table of one test, the runs that are due)."""
    full, due = [], []
    for lib in libs:
        _, _, sides, done, ran_with = read(runs, lib, size, test)
        rows, count, text, p99, unfinished = judged(runs, lib, size, test)
        name = f"{lib} (reference)" if lib in reference else lib
        notes = text or ("none" if rows else "not run")
        rank = (lib in reference, not rows, unfinished, p99, lib)
        cells = [cell(map(get, rows), digits) if rows else "no result" for _, get, digits, _ in COLUMNS]
        full.append((rank, [name, count, heat(runs, lib, size, test), notes, *cells]))
        want = MORE_RUNS if len(set(sides)) > 1 else RUNS
        free = [f"{lib}-{size}-{test}-r{i}" for i in range(1, MORE_RUNS + 1) if i not in done]
        todo = free[: max(0, want - len(done))]  # a run that does not count may have been replaced under a later label
        if len(ran_with) > 1:
            due.append(
                f"{lib}-{size}-{test}: the runs differ in settings or build ("
                + ", ".join(f"r{i}" for i in done)
                + "): run the older ones again"
            )
        elif todo:
            due.append(" ".join(todo))
    head = ["library", "runs", "slowed by heat", "notes", *[c[0] for c in COLUMNS]]
    return lines_of(head, [x for _, x in sorted(full)]), due


def main(argv):
    into = []
    while "--into" in argv:
        i = argv.index("--into")
        into.append(Path(argv[i + 1]))
        argv = argv[:i] + argv[i + 2 :]
    settings = Path(__file__).parent / "settings.tsv"
    if "--settings" in argv:
        i = argv.index("--settings")
        settings, argv = Path(argv[i + 1]), argv[:i] + argv[i + 2 :]
    if not argv:
        sys.exit("no results folder")
    runs = counted(dict.fromkeys(Path(x).resolve() for x in argv))
    lines = [x.split("\t") for x in settings.read_text().splitlines() if x and not x.startswith("#")]
    libs = [x[0] for x in lines]
    reference = {x[0] for x in lines if len(x) > 3 and "reference" in x[3].split(",")}
    flags = {x[0]: x[3].split(",") for x in lines if len(x) > 3}
    forms = {lib: f.removeprefix("form=") for lib, given in flags.items() for f in given if f.startswith("form=")}
    out, due = (
        {f"table:{s}": short_table(runs, libs, s, reference, forms) for s in dict.fromkeys(s for s, _ in TESTS)},
        [],
    )
    for size, test in TESTS:
        out[f"full:{size}-{test}"], more = full_table(runs, libs, size, test, reference)
        due += more
    for page in into:
        text = page.read_text(encoding="utf-8")
        kinds = tuple(k for k in ("table", "full") if f"<!-- {k}:" in text) or ("table",)
        for name, body in out.items():
            if not name.startswith(kinds):
                continue
            text, n = re.subn(
                rf"(<!-- {name} -->\n).*?(<!-- /table -->)", lambda m, b=body: f"{m[1]}{b}\n{m[2]}", text, flags=re.S
            )
            if n != 1:
                sys.exit(f"{page}: needs one place for {name}, has {n}")
        page.write_text(text, encoding="utf-8")
    for name, body in out.items():
        print(f"## {name}\n\n{body}\n")
    print("## Runs still due\n\n" + ("\n".join(f"- {x}" for x in due) if due else "None."))


if __name__ == "__main__":
    main(sys.argv[1:])
