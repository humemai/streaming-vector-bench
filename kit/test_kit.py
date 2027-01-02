"""Tests of the kit's scripts on made-up data: uv run --no-project --with pytest pytest test_kit.py"""

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import heat
import order
import paired
import publish
import pytest
import sift
import summary

HERE = Path(__file__).parent
LIBS = "diskann3 faiss-flat faiss hnswlib jvector lance lucene ngt qdrant rabitq scann svs usearch vsag".split()
HEAVY = "lucene jvector svs scann".split()


def row(**over):
    mem = {f"library_peak_{p}": {"total_kib": 1024 * 100} for p in summary.PHASES}
    op = {"n": 10, "p50_us": 700, "p99_us": 1500, "sched_p50_us": 1000, "sched_p99_us": 2000, "sched_max_us": 3000}
    r = {
        "checkpoints": [{"recall": 0.98, "idle_p50_us": 500, "idle_p99_us": 900}],
        "search": op, "add": op, "update": op, "delete": op, "mem": mem, "cpu_s_per_1000_ops": 1.0, "load_s": 5.0,
        "size_end": 1e6, "probe_not_found": 0, "violations_deleted_returned": 0, "recall_min": 0.98,
        "aborted_at_op": 0, "ops_done": 10, "ops": 10, "target_met": True,
    }  # fmt: skip
    return r | over


def run(results, label, result=None, ran="result"):
    d = results / label
    d.mkdir()
    (d / "RAN").write_text(ran + "\n")
    if result:
        (d / "result.jsonl").write_text(json.dumps(result) + "\n")


def plain(text):
    return text.replace("\u00a0", " ")


def test_halves_split_the_heavy_libraries_and_keep_every_library():
    for groups in order.rounds(LIBS, HEAVY, "1m"):
        assert sorted(x for g in groups for x in g) == sorted(LIBS)
        assert [len(set(g) & set(HEAVY)) for g in groups] == [2, 2]
        assert abs(len(groups[0]) - len(groups[1])) <= 1
    assert all(len(g) == 1 and len(g[0]) == len(LIBS) for g in order.rounds(LIBS, HEAVY, "100k"))


def test_events_are_shown_and_low_recall_is_only_a_figure(tmp_path):
    run(tmp_path, "a-100k-write-r1", row(recall_min=0.9, ops_done=5))
    run(tmp_path, "b-100k-write-r1", ran="killed by the memory limit")
    text, due = summary.full_table(summary.counted([tmp_path]), ["a", "b", "c"], "100k", "write")
    text = plain(text)
    assert (
        "recall below" not in text
        and "| a | 1 | none | could not keep up, stopped early |" in text
        and "killed by the memory limit" in text
        and "| c | 0 | none | not run |" in text
    )
    assert "| b | 1 (0 with a result) | none | killed by the memory limit |" in text
    assert due[0] == "a-100k-write-r2 a-100k-write-r3"


def test_vectors_left_with_the_test_program_are_counted():
    marks = [{"recall": 1.0}, *({"recall": 1.0, "adapter_stats": {"borrowed_bytes": x << 20}} for x in (30, 50, 40))]
    r = row(
        checkpoints=marks,
        adapter_stats_load={"borrowed_bytes": 20 << 20},
        adapter_stats_end={"borrowed_bytes": 40 << 20},
    )
    r["mem"]["library_end_trimmed"] = {"total_kib": 1024 * 60}
    assert summary.at_end(r) == 100
    assert summary.peak("load")(r) == 120 and summary.peak(*summary.PHASES)(r) == 150
    assert summary.peak("load")(row()) == 100


def test_only_runs_on_both_sides_of_the_repeat_rule_ask_for_five(tmp_path):
    for i, (load, recall) in enumerate(((5.0, 0.98), (5.0, 0.98), (6.0, 0.94)), 1):
        run(tmp_path, f"a-1m-aging-r{i}", row(load_s=load))
        run(tmp_path, f"b-1m-aging-r{i}", row(recall_min=recall))
        run(tmp_path, f"c-1m-aging-r{i}", row(recall_min=0.9))
    full, due = summary.full_table(summary.counted([tmp_path]), ["b", "c", "a"], "1m", "aging")
    assert due == ["b-1m-aging-r4 b-1m-aging-r5"]
    assert all(f"| {x} | 3 | none | none |" in plain(full) for x in "abc")


def test_the_short_table_has_both_tests_and_a_library_that_finished_both_comes_first(tmp_path):
    for i in (1, 2, 3):
        for lib, write, aging in (("a", 5, 10), ("b", 10, 10), ("c", 10, None)):
            run(tmp_path, f"{lib}-1m-write-r{i}", row(ops_done=write))
            if aging:
                run(tmp_path, f"{lib}-1m-aging-r{i}", row(ops_done=aging))
    lines = plain(summary.short_table(summary.counted([tmp_path]), ["a", "b", "c"], "1m")).splitlines()
    assert lines[0].count("write-heavy: ") == lines[0].count("sliding window: ") == 4
    assert [x.split(" | ")[0] for x in lines[2:]] == ["| b", "| a", "| c"]
    assert lines[2].startswith("| b |") and lines[2].endswith("| 3 + 3 | none |")
    assert lines[3].startswith("| a |") and lines[3].endswith(
        "| 3 + 3 | write-heavy: could not keep up, stopped early |"
    )
    assert lines[4].startswith("| c |") and lines[4].endswith("| 3 + 0 | sliding window: not run |")


def test_a_note_about_a_finished_run_does_not_move_it_behind_one_that_stopped(tmp_path):
    for i in (1, 2, 3):
        for test in ("write", "aging"):
            run(tmp_path, f"a-1m-{test}-r{i}", row(ops_done=5))
            run(tmp_path, f"b-1m-{test}-r{i}", row(target_met=False))
    runs = summary.counted([tmp_path])
    short = plain(summary.short_table(runs, ["a", "b"], "1m"))
    full = plain(summary.full_table(runs, ["a", "b"], "1m", "write")[0])
    assert "recall target not reached" in short and "recall target not reached" in full
    assert short.index("| b |") < short.index("| a |") and full.index("| b |") < full.index("| a |")


def test_a_finished_run_that_returned_a_deleted_row_is_one_event_and_not_unfinished(tmp_path):
    for i in (1, 2, 3):
        run(tmp_path, f"a-1m-write-r{i}", row(ops_done=5))
        run(tmp_path, f"b-1m-write-r{i}", row(violations_deleted_returned=1))
        (tmp_path / f"b-1m-write-r{i}" / "RAN").write_text("a deleted row came back\n")
    full = plain(summary.full_table(summary.counted([tmp_path]), ["a", "b"], "1m", "write")[0])
    assert full.index("| b |") < full.index("| a |")
    assert "| deleted row returned |" in full and "came back" not in full


def test_a_stream_that_ended_before_its_first_search_is_shown_after_the_others(tmp_path):
    none = {"n": 0}
    for i in (1, 2, 3):
        run(tmp_path, f"a-1m-write-r{i}", row(search=none, add=none, update=none, delete=none, ops_done=0))
        run(tmp_path, f"b-1m-write-r{i}", row(recall_min=0.9))
    full, _ = summary.full_table(summary.counted([tmp_path]), ["a", "b"], "1m", "write")
    assert "could not keep up, stopped early" in plain(full)
    assert full.index("| b |") < full.index("| a |")


def test_several_folders_are_read_as_one_and_a_label_counted_twice_is_an_error(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    run(old, "a-100k-write-r1", row())
    run(new, "b-100k-write-r1", row())
    (new / "a-100k-write-r1").mkdir()  # there, but without a counted run
    runs = summary.counted([old, new])
    assert runs["a-100k-write-r1"].parent == old and runs["b-100k-write-r1"].parent == new
    (new / "a-100k-write-r1" / "RAN").write_text("result\n")
    with pytest.raises(SystemExit, match="two folders"):
        summary.counted([old, new])


def test_tables_go_between_their_markers(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    run(results, "a-100k-write-r1", row())
    pages = {"table": tmp_path / "README.md", "full": tmp_path / "results.md"}
    names = {"table": ["100k", "1m"], "full": [f"{s}-{t}" for s, t in summary.TESTS]}
    for kind, page in pages.items():
        page.write_text("".join(f"<!-- {kind}:{x} -->\nold\n<!-- /table -->\n" for x in names[kind]))
    (tmp_path / "s.tsv").write_text("a\ta\t{}\treference,form=8-bit\n")
    summary.main(
        [str(results), "--settings", str(tmp_path / "s.tsv"), *[x for p in pages.values() for x in ("--into", str(p))]]
    )
    text, full = (plain(p.read_text()) for p in pages.values())
    assert "old" not in text + full
    assert (
        "| a (reference) | 8-bit | 0.9800 |" in plain(text) and "| a (reference) | 1 | none | none | 0.9800 |" in full
    )
    twice = pages["full"].read_text().replace("full:1m-aging", "full:1m-write")  # one table twice, another one missing
    for wrong in ("no place", twice):
        pages["full"].write_text(wrong)
        with pytest.raises(SystemExit, match="needs one place"):
            summary.main([str(results), "--settings", str(tmp_path / "s.tsv"), "--into", str(pages["full"])])


def test_scored_and_effort_queries_must_not_overlap(tmp_path):
    for name, rows in (("pool", 20), ("queries", 20)):
        (tmp_path / name).write_bytes(struct.pack("<II", rows, 4) + bytes(rows * 16))
    base = [sys.executable, "-I", str(HERE / "data.py"), "--pool", str(tmp_path / "pool"), "--queries", str(tmp_path / "queries"),
            "--start", "0", "--rows", "20"]  # fmt: skip
    assert subprocess.run([*base, "--scored", "0:10", "--effort", "10:10"]).returncode == 0
    assert subprocess.run([*base, "--scored", "0:10", "--effort", "5:10"]).returncode != 0


def test_sift_checks_the_prefix_and_queries_before_exposing_any_output(tmp_path, monkeypatch):
    base, queries = tmp_path / "base", tmp_path / "queries"
    out = tmp_path / "out"
    data = bytes(range(256))
    base.write_bytes(struct.pack("<II", 1_000_000_000, 128) + data)
    queries.write_bytes(struct.pack("<II", 1, 128) + data[:128])
    monkeypatch.setattr(sift, "BASE", (1_000_000_000, 2, hashlib.sha256(base.read_bytes()).hexdigest()))
    monkeypatch.setattr(sift, "QUERIES", (1, 1, hashlib.sha256(queries.read_bytes()).hexdigest()))
    monkeypatch.setattr(sys, "argv", ["sift.py", str(base), str(queries), str(out)])
    original = base.read_bytes()
    for bad in (original[:-1], original + b"x", struct.pack("<II", 2, 128) + data, original[:-1] + b"x"):
        base.write_bytes(bad)
        with pytest.raises(SystemExit):
            sift.main()
        assert not list(out.iterdir())
    base.write_bytes(original)
    sift.main()
    assert (out / "sift_base_prefix10M.bin").read_bytes() == struct.pack("<II256f", 2, 128, *data)
    assert (out / "sift_query.bin").read_bytes() == struct.pack("<II128f", 1, 128, *data[:128])
    with pytest.raises(SystemExit, match="already exists"):
        sift.main()


@pytest.mark.parametrize("failure", ["collision", "edited", "unsupported", "interrupt"])
def test_sift_resumes_an_interrupted_install_without_deleting_outputs(tmp_path, monkeypatch, failure):
    out = tmp_path / "out"
    pool = out / "sift_base_prefix10M.bin"
    queries = out / "sift_query.bin"
    monkeypatch.setattr(sys, "argv", ["sift.py", "base", "queries", str(out)])
    monkeypatch.setattr(sift, "convert", lambda src, dest, spec: dest.write_bytes(b"verified"))
    link = Path.hardlink_to

    def fail(dest, src):
        if dest == pool:
            if failure == "unsupported":
                raise OSError("hard links unsupported")
            if failure == "interrupt":
                raise KeyboardInterrupt
            pool.write_bytes(b"other")
            if failure == "edited":
                queries.write_bytes(b"other")
        link(dest, src)

    monkeypatch.setattr(Path, "hardlink_to", fail)
    if failure == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            sift.main()
    else:
        with pytest.raises(SystemExit, match="hard links" if failure == "unsupported" else "already exists"):
            sift.main()
    assert queries.read_bytes() == (b"other" if failure == "edited" else b"verified")
    if failure in ("collision", "edited"):
        assert pool.read_bytes() == b"other"
        return
    assert not pool.exists()
    inode = queries.stat().st_ino
    monkeypatch.setattr(Path, "hardlink_to", link)
    sift.main()
    assert queries.stat().st_ino == inode
    assert pool.read_bytes() == b"verified"


@pytest.mark.parametrize("existing", [b"verifie", b"verifieD", b"verified!", None])
def test_sift_refuses_an_unverified_query_file(tmp_path, monkeypatch, existing):
    queries = tmp_path / "sift_query.bin"
    if existing is None:
        target = tmp_path / "other"
        target.write_bytes(b"verified")
        queries.symlink_to(target)
    else:
        queries.write_bytes(existing)
    monkeypatch.setattr(sys, "argv", ["sift.py", "base", "queries", str(tmp_path)])
    monkeypatch.setattr(sift, "convert", lambda src, dest, spec: dest.write_bytes(b"verified"))
    with pytest.raises(SystemExit, match="differs|regular file"):
        sift.main()
    assert not (tmp_path / "sift_base_prefix10M.bin").exists()
    assert queries.is_symlink() if existing is None else queries.read_bytes() == existing


def test_metric_reaches_truth_and_smoke_and_keeps_caches_separate(monkeypatch):
    # The kit requires WORK on disk, while pytest's normal temporary directory can be on tmpfs.
    filesystem = subprocess.check_output(["stat", "-f", "-c", "%T", HERE], text=True).strip()
    if filesystem in ("tmpfs", "ramfs"):
        pytest.skip(f"the kit requires disk-backed WORK, but the checkout is on {filesystem}")
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        check_metric(Path(tmp), monkeypatch)


def check_metric(tmp_path, monkeypatch):
    kit = tmp_path / "kit"
    kit.mkdir()
    for name in [
        "run_ab.sh",
        "SHA256SUMS",
        *(line.split()[1] for line in (HERE / "SHA256SUMS").read_text().splitlines()),
    ]:
        shutil.copy(HERE / name, kit)
    work = tmp_path / "work"
    build = work / "build-local"
    driver = build / "target/streaming-bench/release/streaming-bench"
    driver.parent.mkdir(parents=True)
    driver.write_text("""#!/usr/bin/env bash
set -eu
all="$*"
case "$all" in "run --static-only 2") [ -n "${FAKE_OLD:-}" ] || echo "FAILED: --static-only expects 0 or 1"; exit 2 ;; esac
action=$1
shift
mix=aging
ops=0
settle=-
while (($#)); do
    case "$1" in
        --out) out=$2 ;;
        --metric) metric=$2 ;;
        --mix) mix=$2 ;;
        --ops) ops=$2 ;;
        --settle-ops) settle=$2 ;;
    esac
    shift
done
echo "$action $mix $ops $settle" >> "$KIT_WORK/calls"
echo "$all" >> "$KIT_WORK/args"
case "$action" in
    gen) echo "$metric" >> "$KIT_WORK/gen"; echo '{"rows":1}' > "$out"; echo tune > "$out.tune" ;;
    aging-pool) printf '\\001\\000\\000\\000\\001\\000\\000\\000\\000\\000\\000\\000' > "$out" ;;
    run)
        echo "$metric" >> "$KIT_WORK/run.log"
        mix="${FAKE_MIX:-$mix}"
        kind=core
        case "$all" in *"--static-only 1"*) kind=static ;; esac
        echo "{\\"kind\\":\\"$kind\\",\\"result_version\\":4,\\"mix\\":\\"$mix\\",\\"ops\\":$ops,\\"truth\\":{\\"mix\\":\\"$mix\\",\\"ops\\":$ops}}" >> "$out" ;;
esac
""")
    driver.chmod(0o755)
    (build / "truth-key").write_text("test")
    (build / "passed").mkdir()
    (build / "fake").mkdir()
    so = build / "fake/libbk_fake.so"
    so.write_bytes(b"fake")
    (build / "passed/fake").write_text(hashlib.sha256(so.read_bytes()).hexdigest() + "  -\n")
    (kit / "fake.tsv").write_text("fake\tfake\t{}\n")
    monkeypatch.setenv("KIT_SETTINGS", str(kit / "fake.tsv"))
    subprocess.run(["bash", "-n", driver], check=True)
    monkeypatch.setenv("KIT_WORK", str(work))
    monkeypatch.setenv("KIT_SRC", str(tmp_path))
    monkeypatch.setenv("KIT_POOL_SOURCE", str(tmp_path / "pool"))
    monkeypatch.setenv("KIT_QUERIES_SOURCE", str(tmp_path / "queries"))
    monkeypatch.delenv("KIT_METRIC", raising=False)
    monkeypatch.delenv("KIT_MATCHED", raising=False)
    for metric, suffix in (("cos", ""), ("l2", "-l2")):
        if suffix:
            monkeypatch.setenv("KIT_METRIC", metric)
        for label in ("truth-100k", "smoke"):
            monkeypatch.setenv("OUT", label)
            subprocess.run(["bash", "run_ab.sh"], cwd=kit, check=True)
            assert (kit / f"results{suffix}" / label).is_dir()
        assert len(list((work / f"truth-test{suffix}").glob("*.bin"))) == 9  # repeats 1 to 3, each its own
        assert (work / f"run{suffix}").is_dir()
    assert (work / "gen").read_text().splitlines() == ["cos"] * 8 + ["l2"] * 8
    assert (work / "run.log").read_text().splitlines() == ["cos"] * 2 + ["l2"] * 2
    calls = work / "calls"
    truth_calls = ["write", "aging", "aging"] * 3
    smoke_calls = ["write", "aging", "aging", "write", "aging"]
    assert [line.split()[1] for line in calls.read_text().splitlines()] == (truth_calls + smoke_calls) * 2
    calls.write_text("")
    monkeypatch.setenv("KIT_MATCHED", "1")
    for label in ("truth-100k", "smoke", "fake-100k-write-r1"):
        monkeypatch.setenv("OUT", label)
        assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 4
    assert not calls.read_text()
    digest = hashlib.sha256(driver.read_bytes()).hexdigest()
    config = kit / "config.env"
    config.write_text(config.read_text() + f"\nP99_DRIVER_SHA256={digest}\n")
    shutil.copy(HERE / "sums.sh", kit)
    subprocess.run(["bash", "sums.sh"], cwd=kit, check=True)
    monkeypatch.setenv("KIT_NEW_START", "0")
    # a timed run samples the rows it will read: a pool of one row, and queries that hold both ranges
    monkeypatch.setenv("KIT_NEW_ROWS", "1")
    (tmp_path / "pool").write_bytes(struct.pack("<IIf", 1, 1, 0))
    (tmp_path / "queries").write_bytes(struct.pack("<II", 4000, 1) + bytes(16000))
    for flag in ("MEM", "CPUS", "HEAT"):
        monkeypatch.setenv(f"KIT_ANY_{flag}", "1")
    for label in ("truth-100k", "truth-1m", "smoke", "fake-100k-write-r1", "fake-100k-aging-r1"):
        monkeypatch.setenv("OUT", label)
        subprocess.run(["bash", "run_ab.sh"], cwd=kit, check=True)
    expected = []
    for size in ("100k", "1m"):
        for rep in (1, 2, 3):
            write = paired.STREAMS[size, "write"][rep - 1][0]
            ops, settle = paired.STREAMS[size, "aging"][rep - 1][0], paired.SETTLE[size][rep - 1]
            expected += [f"gen growth {write} -", f"aging-pool window {ops} {settle}", f"gen window {ops} {settle}"]
    assert calls.read_text().splitlines() == [
        *expected,
        "gen growth 9900 -",
        "aging-pool window 33230 2385",
        "gen window 33230 2385",
        "run growth 9900 -",
        "run window 33230 -",
        "run growth 100110 -",
        "run window 332910 -",
    ]
    calls.write_text("")
    # a growth static run keeps both its own option and the offset of the new rows
    monkeypatch.setenv("OUT", "fake-100k-write-s2")
    subprocess.run(["bash", "run_ab.sh"], cwd=kit, check=True)
    assert calls.read_text().splitlines() == [f"run growth {paired.STREAMS['100k', 'write'][1][0]} -"]
    line = (kit / "results-l2/fake-100k-write-s2/LINE").read_text()
    assert f" seed {paired.SEEDS[2]} " in line and line.endswith(" metric l2 static\n")
    sent = (work / "args").read_text().splitlines()[-1]
    assert "--static-only 1" in sent and "--first-row 0" in sent and "--rep 2" in sent
    # a driver that does not know --static-only would run the stream: refused before it starts
    calls.write_text("")
    monkeypatch.setenv("FAKE_OLD", "1")
    monkeypatch.setenv("OUT", "fake-100k-write-s3")
    assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 4
    assert not (kit / "results-l2/fake-100k-write-s3/RAN").exists()
    assert not calls.read_text()
    monkeypatch.delenv("FAKE_OLD")
    for mix, name in paired.MIX.items():
        folder = kit / "results-l2" / f"fake-100k-{mix}-r1"
        assert (folder / "LINE").read_text().endswith(f" mix {name} metric l2\n")
    digest = hashlib.sha256(driver.read_bytes()).hexdigest()
    assert len(list((work / f"truth-test-l2-matched-{digest}").glob("*.bin"))) == 18
    monkeypatch.setenv("FAKE_MIX", "aging")
    monkeypatch.setenv("OUT", "fake-100k-aging-r2")
    assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 4
    assert not (kit / "results-l2/fake-100k-aging-r2/RAN").exists()
    monkeypatch.setenv("OUT", "smoke")
    assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 3
    monkeypatch.setenv("KIT_MATCHED", "invalid")
    assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 2
    monkeypatch.setenv("KIT_METRIC", "invalid")
    assert subprocess.run(["bash", "run_ab.sh"], cwd=kit).returncode == 2


@pytest.mark.parametrize(
    ("lines", "same"),
    [
        (("a n 1 ops default seed 3 x", "a n 1 ops default seed 4 x"), True),
        (("a ops 10 seed 3 x mix growth", "a ops 11 seed 4 x mix growth"), False),
        (("a ops 10 seed 3 x", "a ops 11 seed 4 x"), False),
        (("a ops default seed 3 x", "a ops default seed 4 y"), False),
    ],
)
def test_the_seed_of_a_repeat_does_not_make_runs_incomparable(lines, same):
    assert (summary.without_repeat(lines[0]) == summary.without_repeat(lines[1])) is same


def test_repeats_that_mix_one_seed_with_a_seed_each_are_not_comparable():
    lines = [f"a ops default seed {seed} x" for seed in (3, 3, 5)]
    assert len(summary.one_schedule(lines)) > 1
    assert len(summary.one_schedule([lines[0]] * 3)) == 1
    assert len(summary.one_schedule([f"a ops default seed {seed} x" for seed in (3, 4, 5)])) == 1


def test_summary_reads_the_metric_of_a_static_run_that_only_left_its_line(tmp_path):
    for label, line in (("a-1m-write-s1", "a metric l2 static\n"), ("a-1m-write-r1", "a metric l2\n")):
        (tmp_path / label).mkdir()
        (tmp_path / label / "LINE").write_text(line)
        (tmp_path / label / "RAN").write_text("program failed\n")
    assert set(summary.counted([tmp_path])) == {"a-1m-write-s1", "a-1m-write-r1"}


def test_summary_rejects_mixed_metrics_even_if_one_run_crashed(tmp_path):
    run(tmp_path, "a-1m-write-r1", row(metric="cosine"))
    run(tmp_path, "b-1m-write-r1", ran="program failed")
    (tmp_path / "b-1m-write-r1/LINE").write_text("b metric l2\n")
    with pytest.raises(SystemExit, match="each metric separately"):
        summary.counted([tmp_path])


def test_heat_up_to_five_percent_counts_and_is_shown_above_one(tmp_path):
    result = tmp_path / "result.jsonl"
    result.write_text(json.dumps({"stream_start_unix_s": 0}) + "\n")
    for throttled_ms, code in ((4000, 0), (6000, 1)):
        (tmp_path / "heat.tsv").write_text(f"0\t0\n100\t{throttled_ms}\n")
        assert heat.main([str(tmp_path / "heat.tsv"), str(result)]) == code
    first = {"idle_s": 2.0, "idle_throttled_ms": 101}  # over 5% of the static test, whatever the samples say
    result.write_text(json.dumps({"kind": "static", "checkpoints": [first]}) + "\n")
    assert heat.main([str(tmp_path / "heat.tsv"), str(result)]) == 1
    run(tmp_path, "a-100k-write-r1", row())
    (tmp_path / "a-100k-write-r1" / "env.txt").write_text(
        "package throttled in the measured time: 2.0 s of 80.0 s (2.50%)\n"
    )
    assert summary.heat(summary.counted([tmp_path]), "a", "100k", "write") == "2.5%"


def test_runs_of_different_lines_are_not_mixed_and_trials_are_left_out(tmp_path):
    for i, line in ((1, "a x"), (2, "a y")):
        run(tmp_path, f"a-100k-write-r{i}", row())
        (tmp_path / f"a-100k-write-r{i}" / "LINE").write_text(line)
    text, due = summary.full_table(summary.counted([tmp_path]), ["a"], "100k", "write")
    assert "not comparable" in plain(text) and len(due) == 1 and "(r1, r2): run the older ones again" in due[0]
    (tmp_path / "a-100k-write-r2" / "env.txt").write_text("KIT overrides: KIT_ANY_MEM \n")
    text, due = summary.full_table(summary.counted([tmp_path]), ["a"], "100k", "write")
    assert "not comparable" not in text and due == ["a-100k-write-r2 a-100k-write-r3"]


def test_a_run_replaced_under_a_later_label_is_not_due(tmp_path):
    for i in (1, 2, 4):
        run(tmp_path, f"a-100k-write-r{i}", row())
    assert summary.full_table(summary.counted([tmp_path]), ["a"], "100k", "write")[1] == []
    slow = row()["search"] | {"sched_max_us": 5_000_000}
    run(tmp_path, "b-100k-write-r1", row())
    run(tmp_path, "b-100k-write-r2", row())
    run(tmp_path, "b-100k-write-r3", row())
    run(tmp_path, "b-100k-write-r4", row(search=slow))  # it ran before r3
    assert summary.full_table(summary.counted([tmp_path]), ["b"], "100k", "write")[1] == ["b-100k-write-r5"]


def test_a_run_whose_searches_waited_for_the_disk_is_due_again(tmp_path):
    for i, waited in ((1, 1), (2, 2), (3, 0)):
        run(
            tmp_path,
            f"a-100k-write-r{i}",
            row(search=row()["search"] | {"n": 1000, "over_2ms_with_major_fault": waited}),
        )
    _, due = summary.full_table(summary.counted([tmp_path]), ["a"], "100k", "write")
    assert due == ["a-100k-write-r2"]
    d = tmp_path / "a-100k-write-r2"
    (d / "RAN").write_text("a deleted row came back\n")  # the library's own failure is counted all the same
    assert d.name in summary.counted([tmp_path])
    (d / "RAN").write_text("result\n")
    assert d.name not in summary.counted([tmp_path])
    (d / "env.txt").write_text("driver exit 0; memory.events: low 0 high 0 max 0 oom 0 \n")
    assert d.name not in summary.counted([tmp_path])
    (d / "env.txt").write_text(
        "driver exit 0; memory.events: low 0 high 0 max 7 oom 0 \n"
    )  # it was at its own memory limit
    assert d.name in summary.counted([tmp_path])


def test_p99_requires_the_pinned_driver_before_launch(tmp_path):
    text = (HERE / "run_ab.sh").read_text()
    start = text.index("p99_driver_matches() {")
    function = text[start : text.index("\n}\n", start) + 3]
    driver = tmp_path / "driver"
    driver.write_bytes(b"paired build")
    digest = hashlib.sha256(driver.read_bytes()).hexdigest()
    script = "D=$1; P99_DRIVER_SHA256=$2\n" + function + "p99_driver_matches"
    subprocess.run(["bash", "-n", "-c", script], check=True)

    def matches(pin):
        return subprocess.run(["bash", "-c", script, "test", driver, pin]).returncode == 0

    assert not matches("")
    assert matches(digest)
    driver.write_bytes(b"legacy build")
    assert not matches(digest)


def test_a_library_passes_only_with_the_very_file_that_was_checked(tmp_path):
    text = (HERE / "run_ab.sh").read_text()
    start = text.index("passed() {")
    function = text[start : text.index("\n}\n", start) + 3]
    script = f'declare -A ADAPTER=([x]=x); BUILD={tmp_path}; so_of() {{ echo "{tmp_path}/x.so"; }}\n{function}passed x'

    def passed():
        return subprocess.run(["bash", "-c", script]).returncode == 0

    assert not passed()  # the build failed: neither file is there
    (tmp_path / "x.so").write_text("library")
    assert not passed()
    (tmp_path / "passed").mkdir()
    done = subprocess.run(["sha256sum"], input=b"library", capture_output=True, check=True).stdout.decode()
    (tmp_path / "passed" / "x").write_text(done)
    assert passed()
    (tmp_path / "x.so").write_text("another build")
    assert not passed()


def test_publish_takes_out_paths_and_changes_no_figure(tmp_path):
    run_dir = tmp_path / "in" / "a-1m-write-r1"
    run_dir.mkdir(parents=True)
    line = {
        "p99": 1.25,
        "files": {"/x/y/a.live/seg/1": 3},
        "group": "/user.slice/job.service",
        "note": "from /proc/self/io, 5 ops/s",
    }
    (run_dir / "result.jsonl").write_text(json.dumps(line) + "\n")
    (run_dir / "RAN").write_text("result\n")
    publish.copy(run_dir, tmp_path / "out")
    assert json.loads((tmp_path / "out" / "result.jsonl").read_text()) == {
        "p99": 1.25,
        "files": {"seg/1": 3},
        "group": "(path removed)",
        "note": "from /proc/self/io, 5 ops/s",
    }
    (run_dir / "env.txt").write_text("data in /x/y/z\n")
    with pytest.raises(SystemExit, match="has a path"):
        publish.copy(run_dir, tmp_path / "again")
    assert publish.cleaned({"path": "/bench.scope"}) == {"path": "(path removed)"}
    with pytest.raises(SystemExit, match="the same without their paths"):
        publish.cleaned({"/x/a": 3, "/x/b": 5})


def test_publish_takes_counted_runs_and_the_machine(tmp_path, monkeypatch):
    held = "sleep: not held by the kit (/dev/cpu_dma_latency is not writable)\n"
    for folder, env in (("a", held + "KIT_ANY_CPUS=1\n"), ("b", held)):
        d = tmp_path / folder / "x-1m-write-r1"
        d.mkdir(parents=True)
        (d / "RAN").write_text("result\n")
        (d / "env.txt").write_text(env)
        (tmp_path / folder / "build").mkdir()
        (tmp_path / folder / "build" / "machine.json").write_text(json.dumps({"build": folder}))
    call = ["publish.py", str(tmp_path / "a"), str(tmp_path / "b"), "--into", str(tmp_path / "out")]
    monkeypatch.setattr("sys.argv", call)
    with pytest.raises(SystemExit, match="different build/machine.json"):
        publish.main()
    monkeypatch.setattr("sys.argv", [*call, "--machine", str(tmp_path / "b" / "build" / "machine.json")])
    publish.main()
    assert (tmp_path / "out" / "x-1m-write-r1" / "env.txt").read_text() == held
    assert json.loads((tmp_path / "out" / "build" / "machine.json").read_text()) == {"build": "b"}
    with pytest.raises(SystemExit, match="has runs already"):
        publish.main()


@pytest.fixture
def study(tmp_path):
    settings = tmp_path / "study.tsv"
    settings.write_text("a\ta\t{}\tform=32-bit\nscan\ta\t{}\treference,form=8-bit\n")
    return paired.settings(settings)


def paired_run(root, lib, mix, rep, /, *, marker="result", dataset="cohere", heat_ms=0, static=False, **changes):
    """Write a small fixture in the timed kit's format, with one full record, a static-only one, or an empty failed run."""
    name = f"{lib.name}-100k-{mix}-{'s' if static else 'r'}{rep}"
    seeded = min(rep, 3)  # repeats 4 and up are not part of the study
    folder = root / name
    folder.mkdir()
    metric, dim = paired.DATASETS[dataset]
    ops, rows, searches = paired.STREAMS["100k", mix][seeded - 1]
    settle = paired.SETTLE["100k"][seeded - 1]
    done = changes.get("ops_done", ops)
    burst = 10_000 if mix == "aging" and done > ops // 2 else 0
    n = min(searches, done // 5) if done < ops else searches
    search = {
        "n": n,
        "p99_us": rep * 2000,
        "sched_p99_us": rep * 4000,
        "sched_max_us": rep * 5000,
        "over_100ms": 0,
        "over_2ms_with_major_fault": 0,
    }
    search.update(changes.pop("search", {}))
    count = 11 if mix == "write" else 13
    adds, updates, deletes = paired.WRITES["100k", mix][seeded - 1]
    if done < ops:
        updates = deletes = done // 5
        adds = done - updates - deletes - search["n"]
    line = lib.line("100k", mix, metric, "local", seeded, static)
    env = f"label {name} commit local cpus 0-7\nline {line}\n" + "".join(f"{h * 64}  -\n" for h in "12")
    env += "core assignments: write=p aging=p\n"
    env += "cpu.max 200000 100000, memory.max 8589934592\nrows in memory at the end: yes (fixture)\n"
    env += "source vectors: " + "c" * 64 + "\n"
    (folder / "LINE").write_text(line + "\n")
    (folder / "RAN").write_text(marker + "\n")
    if marker in ("program failed", "killed by the memory limit"):
        (folder / "env.txt").write_text(env)
        return folder
    positions = [i * ops // 10 for i in range(11)]
    if mix == "aging":
        positions += [ops // 2 + 10_000, ops // 2 + 10_000 + settle]
    checks = [
        {"ckpt": i, "op": op, "recall": 0.9 if i else 0.99, "idle_p99_us": rep * 1000}
        for i, op in enumerate(sorted(positions))
    ]
    checks[0] |= {"idle_timed_queries": 3000, "idle_p50_us": rep * 500, "idle_over_2ms_with_major_fault": 0}
    # a static-only run's heat is that of its static test, here over the same 100 s as the stream's of a full run
    checks[0] |= {"idle_s": 100.0, "idle_throttled_ms": heat_ms if static else 0, "idle_memory_max_events": 0}
    truth = {
        "metric": metric, "dim": dim, "k": 10, "version": 2, "seed": paired.SEEDS[seeded], "mix": paired.MIX[mix], "n": 100000, "ops": ops,
        "rows": rows, "first_row": 5000000 if mix == "write" else 0, "first_scored_query": 3000,
        "scored_queries": 1000, "first_tune_query": 500, "tune_queries": 1000,
        "settle_ops": None if mix == "write" else settle, "checkpoints": count, "pool": "a" * 16, "queries": "b" * 16,
    }  # fmt: skip
    record = row(
        arm=name, kind="core", rep=rep, result_version=4, metric=metric, n=100000, ops=ops, ops_done=ops, mix=paired.MIX[mix],
        cpus_allowed="0-7", cpus_requested="0-7",
        seed=paired.SEEDS[seeded], rate=500.0, threads=2, target=0.955, tune_queries=1000, tune_truth_from_file=True, effort_tune_recall=0.955,
        adapter={"name": lib.adapter, "metrics": [metric]}, params={"capacity_hint": 123}, capacity_hint=123,
        effort_grid=list(map(float, lib.grid().split(","))),
        effort_rule="least effort with tune recall@10 >= target, else within 0.002 of the best, at least 0.95 when the best is",
        checkpoints=checks, recall_min=0.9, target_met=rep != 3, truth=truth, stream_start_unix_s=100,
        live_end=100000 + adds - deletes,
        vectors_borrowed=True, vectors_caller_must_keep_bytes_after_load=1 << 20, vectors_caller_must_keep_bytes_end=1 << 20,
        adapter_stats_load={"borrowed_bytes": 1 << 20}, adapter_stats_end={"borrowed_bytes": 1 << 20},
        search_p99_limit_us=100000, planned_searches=searches, p99_stopped=False, max_lag_s=None,
        search=search, add={"n": adds, "sched_max_us": 1000},
        update={"n": updates, "sched_max_us": 0}, delete={"n": deletes - burst, "sched_max_us": 0},
    )  # fmt: skip
    if mix == "aging":
        record["aging"] = {"burst": {"deletes": burst}}
    record["mem"]["library_start_trimmed"] = {"total_kib": 20 * 1024}
    record["mem"]["library_end_trimmed"] = {"total_kib": 50 * 1024}
    if static:
        dropped = ("ops_done", "search", "add", "update", "delete", "aging", "recall_min", "stream_start_unix_s", "live_end",
                   "search_p99_limit_us", "planned_searches", "p99_stopped", "max_lag_s", "aborted_at_op", "adapter_stats_end")  # fmt: skip
        record = {k: v for k, v in record.items() if k not in dropped}
        record |= {"kind": "static", "checkpoints": checks[:1]}
    (folder / "result.jsonl").write_text(json.dumps(record | changes) + "\n")
    (folder / "heat.tsv").write_text(f"100\t0\n200\t{heat_ms}\n")
    env += f"package throttled in the measured time: {heat_ms / 1000:.1f} s of 100.0 s ({heat_ms / 1000:.2f}%)\n"
    (folder / "env.txt").write_text(env)
    return folder


def test_paired_rejects_a_run_over_other_source_vectors(tmp_path, study):
    paired_run(tmp_path, study["a"], "write", 1)
    env = paired_run(tmp_path, study["a"], "write", 2) / "env.txt"
    env.write_text(env.read_text().replace("c" * 64, "d" * 64))
    with pytest.raises(ValueError, match="different source vectors"):
        paired.collect([tmp_path], study, "cohere")


@pytest.mark.parametrize("field", ["core", "assignments", "env", "cpus_allowed", "cpus_requested"])
def test_paired_rejects_mixed_core_placement(tmp_path, study, field):
    folder = paired_run(tmp_path, study["a"], "aging", 1)
    if field == "core":
        for name in ("LINE", "env.txt"):
            file = folder / name
            file.write_text(file.read_text().replace("core p", "core e"))
    elif field == "assignments":
        file = folder / "env.txt"
        file.write_text(file.read_text().replace("aging=p", "aging=e"))
    elif field == "env":
        file = folder / "env.txt"
        file.write_text(file.read_text().replace("cpus 0-7", "cpus 8-19"))
    else:
        file = folder / "result.jsonl"
        row = json.loads(file.read_text())
        row[field] = "8-19"
        file.write_text(json.dumps(row))
    with pytest.raises(ValueError, match=folder.name):
        paired.collect([tmp_path], study, "cohere")


@pytest.mark.parametrize("matched,expected", [("0", [8, 8, 20, 22]), ("1", [8, 8, 22, 22])])
def test_memory_caps_by_protocol(matched, expected, monkeypatch):
    monkeypatch.setenv("KIT_MATCHED", matched)
    script = 'source config.env && echo "$MEM_100k_write $MEM_100k_aging $MEM_1m_write $MEM_1m_aging"'
    caps = subprocess.check_output(["bash", "-c", script], cwd=HERE, text=True)
    assert list(map(int, caps.split())) == expected
    if matched == "1":
        assert [paired.MEMORY[size] for size in ("100k", "1m") for _ in range(2)] == expected


@pytest.mark.parametrize("old_count", [None, 200])
def test_paired_requires_full_initial_timing_pass(tmp_path, study, old_count):
    folder = paired_run(tmp_path, study["a"], "aging", 1)
    file = folder / "result.jsonl"
    row = json.loads(file.read_text())
    initial = row["checkpoints"][0]
    if old_count is None:
        del initial["idle_timed_queries"]
    else:
        initial["idle_timed_queries"] = old_count
    file.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="initial search timings"):
        paired.collect([tmp_path], study, "cohere")


def test_paired_needs_six_completions_and_keeps_scan_separate(tmp_path, study, capsys):
    for lib in study.values():
        for rep in (1, 2, 3):
            paired_run(tmp_path, lib, "write", rep)
        for rep in (1, 2):
            paired_run(tmp_path, lib, "aging", rep)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded
    assert list(paired.schedule(study, runs))[:2] == ["a-100k-aging-r3", "scan-100k-aging-r3"]
    paired.report(study, runs, excluded, "cohere")
    partial = capsys.readouterr().out
    assert "Pending: a-100k-aging-r3" in partial and "Initial p99" not in partial
    for lib in study.values():
        paired_run(tmp_path, lib, "aging", 3)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert all("-1m-" in label for label in paired.schedule(study, runs))
    paired.report(study, runs, excluded, "cohere")
    libraries, scan = plain(capsys.readouterr().out).split("## Scan reference")
    scan, static = scan.split("## Static test")
    assert "| a | 100k | write-heavy | 3 |" in static and "| scan | 100k | write-heavy | 3 |" in static
    assert "| a | 100k | write-heavy |" in libraries and "| scan |" not in libraries
    assert "| scan | 100k | sliding window |" in scan and "| a |" not in scan
    assert "2.000 (1.000 to 3.000) | 4.000 (2.000 to 6.000) | 8.000 (4.000 to 12.000)" in libraries
    assert "0.9900 (0.9900 to 0.9900) | 0.9082" in libraries
    assert "21.0 (21.0 to 21.0) | 101.0 (101.0 to 101.0) | 51.0 (51.0 to 51.0)" in libraries


@pytest.mark.parametrize(
    "marker,changes,reason",
    [
        (
            "result",
            {"search": {"over_100ms": 664, "sched_max_us": 100001, "sched_p99_us": 100001}},
            "search p99 over 100 ms",
        ),
        ("result", {"violations_deleted_returned": 1}, "deleted ID returned"),
        ("a deleted row came back", {"violations_deleted_returned": 1}, "deleted ID returned"),
        ("program failed", {}, "program failed"),
        ("killed by the memory limit", {}, "killed by the memory limit"),
    ],
)
def test_paired_failure_stops_both_workloads_for_one_size(tmp_path, study, capsys, marker, changes, reason):
    for rep in (1, 2, 3):
        paired_run(tmp_path, study["a"], "write", rep)
    paired_run(tmp_path, study["a"], "aging", 1, marker=marker, **changes)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    labels = list(paired.schedule(study, runs))
    assert not any(x.startswith("a-100k-") and "-r" in x for x in labels)
    assert "a-1m-write-r1" in labels and "scan-100k-aging-r1" in labels
    paired.report(study, runs, excluded, "cohere")
    text = capsys.readouterr().out
    assert f"Failed: a-100k-aging-r1 ({reason})" in text
    assert "Skipped: a-100k-aging-r2, a-100k-aging-r3" in text
    assert "Initial p99" not in text
    # no further timed run of the size, but static-only runs for the readings that are missing: a failed run with a result has its own
    crashed = marker in ("program failed", "killed by the memory limit")
    assert [x for x in labels if x.startswith("a-100k-")] == [f"a-100k-aging-s{1 if crashed else 2}"]


def test_the_kit_and_the_report_hold_the_same_length_for_every_seed(monkeypatch):
    monkeypatch.setenv("KIT_MATCHED", "1")
    for size in ("100k", "1m"):
        script = f'source config.env && echo "$SEEDS|$WRITE_OPS_{size}|$AGING_OPS_{size}|$SETTLE_{size}"'
        seeds, write, aging, settle = (
            [int(x) for x in part.split()]
            for part in subprocess.check_output(["bash", "-c", script], cwd=HERE, text=True).split("|")
        )
        assert seeds[:3] == [paired.SEEDS[rep] for rep in paired.REPS]
        assert write == [x[0] for x in paired.STREAMS[size, "write"]]
        assert aging == [x[0] for x in paired.STREAMS[size, "aging"]]
        assert settle == list(paired.SETTLE[size])


def test_a_failed_library_gets_three_static_readings_from_static_only_runs(tmp_path, study, capsys):
    paired_run(tmp_path, study["a"], "write", 1, marker="program failed")

    def due():
        runs, excluded = paired.collect([tmp_path], study, "cohere")
        assert not excluded
        return runs, [x for x in paired.schedule(study, runs) if x.startswith("a-100k-")]

    for write, aging in (1, 1), (2, 2), (3, 3):
        assert due()[1] == [f"a-100k-write-s{write}", f"a-100k-aging-s{aging}"]
        paired_run(tmp_path, study["a"], "write", write, static=True)
        paired_run(tmp_path, study["a"], "aging", aging, static=True)
    runs, labels = due()
    assert not labels
    paired.report(study, runs, [], "cohere")
    text = plain(capsys.readouterr().out)
    static = text.split("## Static test")[1].split("## Incomplete pairs")[0]
    assert "| a | 100k | write-heavy | 3 | 1.000 (0.500 to 1.500) | 2.000 (1.000 to 3.000) | 0.9900" in static
    assert "| a | 100k | sliding window | 3 |" in static and "21.0 (21.0 to 21.0)" in static


def test_a_static_only_run_that_failed_is_not_followed_by_another(tmp_path, study, capsys):
    paired_run(tmp_path, study["a"], "write", 1, marker="program failed")
    paired_run(tmp_path, study["a"], "write", 1, static=True, marker="killed by the memory limit")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    paired.report(study, runs, excluded, "cohere")
    assert "Static test failed: a-100k-write-s1 (killed by the memory limit)" in capsys.readouterr().out
    runs, _ = paired.collect([tmp_path], study, "cohere")
    assert [x for x in paired.schedule(study, runs) if x.startswith("a-100k-")] == ["a-100k-aging-s1"]


def test_a_static_only_run_that_read_from_the_disk_is_not_counted(tmp_path, study):
    folder = paired_run(tmp_path, study["a"], "write", 1, static=True)
    assert summary.read_from_disk(folder) == 0
    record = json.loads((folder / "result.jsonl").read_text())
    record["checkpoints"][0]["idle_over_2ms_with_major_fault"] = 4  # of 3,000
    (folder / "result.jsonl").write_text(json.dumps(record) + "\n")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs and excluded == [("a-100k-write-s1", "disk waits")]
    # the limit reached while loading excuses the run as a whole, not a reading whose own test stayed below it: the run is offered again
    with (folder / "env.txt").open("a") as out:
        out.write("driver exit 0; memory.events: low 0 high 0 max 2 oom 0\n")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs and excluded == [("a-100k-write-s1", "static reading rejected")]


def test_the_static_reading_of_a_full_run_is_held_to_the_same_rules(tmp_path, study, capsys):
    folder = paired_run(tmp_path, study["a"], "write", 1)
    record = json.loads((folder / "result.jsonl").read_text())
    first = record["checkpoints"][0]
    clean = paired.static_reading(record, False)
    assert clean
    first["idle_over_2ms_with_major_fault"] = 4  # of 3,000: the stream counts, this reading does not
    assert paired.static_reading(record, False) == ()
    first["idle_memory_max_events"] = 2  # the static test itself was at the limit: the disk reads are its own
    assert paired.static_reading(record, False) == clean
    first["idle_memory_max_events"] = 0
    (folder / "result.jsonl").write_text(json.dumps(record) + "\n")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert "a-100k-write-r1" in runs and not excluded and not runs["a-100k-write-r1"].static
    # once the three timed runs are there, the missing reading comes from a static-only run, and both tables use it
    for rep in (2, 3):
        paired_run(tmp_path, study["a"], "write", rep)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert "a-100k-write-s1" in list(paired.schedule(study, runs))
    paired_run(tmp_path, study["a"], "write", 1, static=True)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert "a-100k-write-s1" not in list(paired.schedule(study, runs))
    assert [reading[1] for reading in paired.static_readings(runs, "a", "100k", "write")] == [1.0, 2.0, 3.0]
    # a table that has all its timed runs but not all three static readings says how many its p99 holds
    for rep in (1, 2, 3):
        paired_run(tmp_path, study["a"], "aging", rep)
    (tmp_path / "a-100k-write-s1" / "RAN").unlink()
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    capsys.readouterr()
    paired.report(study, runs, excluded, "cohere")
    assert "2 of 3 readings" in plain(capsys.readouterr().out)
    (tmp_path / "a-100k-write-s1" / "RAN").write_text("result\n")
    first["idle_over_2ms_with_major_fault"] = 0
    first["idle_throttled_ms"] = 5001  # of 100 s: over the heat rule, and again only this reading
    assert paired.static_reading(record, False) == ()
    first |= {"idle_s": 4.1, "idle_throttled_ms": 205}  # exactly 5%: counted, as the launcher counts it
    assert paired.static_reading(record, False) == clean
    assert not any(heat.too_hot(a, b) for a, b in ((0.205, 4.1), (0.035, 0.7), (5.0, 100.0)))
    assert heat.too_hot(0.036, 0.7)
    # a share on the edge of a rounding step: one function writes the line and reads it back
    assert heat.message(0.003, 0.8).endswith("(0.37%)")
    first["idle_throttled_ms"] = None  # the driver could not read the counter
    assert paired.static_reading(record, False) == ()
    first["idle_throttled_ms"] = 0
    first["idle_p50_us"] = first["idle_p99_us"] + 1
    (folder / "result.jsonl").write_text(json.dumps(record) + "\n")
    with pytest.raises(ValueError, match="a-100k-write-r1"):
        paired.collect([tmp_path], study, "cohere")


def test_a_failed_java_run_without_statistics_can_still_be_reported():
    row = {
        "vectors_borrowed": False,
        "adapter_stats_load": "not JSON",
        "mem": {"library_start_trimmed": {"total_kib": 2048}},
    }
    row["checkpoints"] = [
        {
            "idle_p50_us": 1000,
            "idle_p99_us": 2000,
            "recall": 0.9,
            "idle_timed_queries": 3000,
            "idle_over_2ms_with_major_fault": 0,
            "idle_s": 1.0,
            "idle_throttled_ms": 0,
            "idle_memory_max_events": None,
        }
    ]
    assert paired.static_reading(row, True) == (1.0, 2.0, 0.9, 2.0)
    assert paired.static_reading(row | {"vectors_borrowed": True}, True) == ()
    with pytest.raises(ValueError, match="invalid borrowed bytes"):
        paired.static_reading(row | {"adapter_stats_load": {"borrowed_bytes": -1}}, True)


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "core"},
        {"seed": 4},
        {"rep": 2},
        {"thread_mode": "two"},
        {"mix": "window"},
        {"checkpoints": []},
        {
            "checkpoints": [
                {
                    "ckpt": 0,
                    "op": 0,
                    "idle_p50_us": 2,
                    "idle_p99_us": 1,
                    "recall": 0.9,
                    "idle_timed_queries": 3000,
                    "idle_over_2ms_with_major_fault": 0,
                }
            ]
        },
        {
            "checkpoints": [
                {
                    "ckpt": 0,
                    "op": 0,
                    "idle_p50_us": 1,
                    "idle_p99_us": 2,
                    "recall": 0.9,
                    "idle_timed_queries": 3000,
                    "idle_over_2ms_with_major_fault": -1,
                }
            ]
        },
        {
            "checkpoints": [
                {"ckpt": 0, "op": 0, "idle_p50_us": 1, "idle_p99_us": 2, "recall": 1.2, "idle_timed_queries": 3000}
            ]
        },
    ],
)
def test_paired_rejects_another_static_run(tmp_path, study, change):
    folder = paired_run(tmp_path, study["a"], "write", 1, static=True, **change)
    with pytest.raises(ValueError, match=folder.name):
        paired.collect([tmp_path], study, "cohere")


@pytest.mark.parametrize(
    "size,mix,limit",
    [
        ("100k", "write", 201),
        ("1m", "write", 1991),
        ("100k", "aging", 664),
        ("1m", "aging", 6664),
    ],
)
def test_paired_uses_the_full_stream_rank(size, mix, limit):
    assert paired.slow_limit(paired.STREAMS[size, mix][0][2]) == limit


def test_paired_full_trace_can_miss_the_limit_on_the_last_search(tmp_path, study):
    search = {"sched_p99_us": 100001, "sched_max_us": 100001, "over_100ms": 201}
    folder = paired_run(tmp_path, study["a"], "write", 1, search=search)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded and runs[folder.name].failure == "search p99 over 100 ms"
    assert summary.events(row(aborted_at_op=10, p99_stopped=True)) == ["search p99 limit exceeded, stopped early"]


def test_stop_reason_does_not_change_the_standalone_repeat_rule():
    lag = row(aborted_at_op=10)
    p99 = dict(lag, p99_stopped=True)
    assert summary.events(lag) != summary.events(p99)
    assert summary.repeat_lines(lag) == summary.repeat_lines(p99)


def test_one_search_over_thirty_seconds_is_not_a_latency_failure(tmp_path, study):
    folder = paired_run(tmp_path, study["a"], "write", 1, search={"over_100ms": 1, "sched_max_us": 30_000_001})
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded and not runs[folder.name].failure


def test_paired_accepts_the_inclusive_p99_limit(tmp_path, study):
    search = {"sched_p99_us": 100000, "sched_max_us": 100001, "over_100ms": 200}
    folder = paired_run(tmp_path, study["a"], "write", 1, search=search)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded and not runs[folder.name].failure


@pytest.mark.parametrize("heat_ms,waits,reason", [(0, 0, ""), (5001, 0, "heat above 5%"), (0, 2, "disk waits")])
def test_paired_stops_both_workloads_only_for_a_counted_p99_failure(tmp_path, study, heat_ms, waits, reason):
    search = {
        "n": 1000,
        "sched_p99_us": 100001,
        "sched_max_us": 100001,
        "over_100ms": 201,
        "over_2ms_with_major_fault": waits,
    }
    folder = paired_run(
        tmp_path,
        study["a"],
        "write",
        1,
        heat_ms=heat_ms,
        search=search,
        ops_done=10000,
        aborted_at_op=10000,
        p99_stopped=True,
    )
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    due = [label for label in paired.schedule(study, runs) if label.startswith("a-100k-")]
    if reason:
        assert excluded == [(folder.name, reason)]
        assert due == [folder.name, "a-100k-aging-r1"]
    else:
        assert not excluded and due == ["a-100k-write-s2", "a-100k-aging-s1"]
        assert runs[folder.name].failure == "search p99 over 100 ms"


@pytest.mark.parametrize(
    "change",
    [
        {"search_p99_limit_us": 0},
        {"planned_searches": 19986},
        {"mix": "write"},
        {"mix": "window"},
        {"p99_stopped": True},
        {"max_lag_s": 30.0},
        {"search": {"n": 19986}},
        {"search": {"over_100ms": 202, "sched_p99_us": 100001, "sched_max_us": 100001}},
        {"search": {"sched_p99_us": 100001, "sched_max_us": 100001}},
        {"search": {"sched_max_us": 100001}},
        {"ops_done": 1000},
        {"aborted_at_op": 1000},
    ],
)
def test_paired_rejects_inconsistent_p99_evidence(tmp_path, study, change):
    paired_run(tmp_path, study["a"], "write", 1, **change)
    with pytest.raises(ValueError, match="a-100k-write-r1"):
        paired.collect([tmp_path], study, "cohere")


def test_only_p99_stops_even_when_the_last_search_is_over_thirty_seconds(tmp_path, study):
    folder = paired_run(
        tmp_path,
        study["a"],
        "write",
        1,
        ops_done=10000,
        aborted_at_op=10000,
        p99_stopped=True,
        search={"over_100ms": 201, "sched_p99_us": 100001, "sched_max_us": 30_000_001},
    )
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded and runs[folder.name].failure == "search p99 over 100 ms"


@pytest.mark.parametrize("field", [" max_lag_s none", " mix growth"])
def test_paired_rejects_older_launch_even_after_a_crash(tmp_path, study, field):
    folder = paired_run(tmp_path, study["a"], "write", 1, marker="program failed")
    for name in ("LINE", "env.txt"):
        file = folder / name
        file.write_text(file.read_text().replace(field, ""))
    with pytest.raises(ValueError, match="LINE"):
        paired.collect([tmp_path], study, "cohere")


def test_paired_excludes_infrastructure_faults_and_keeps_the_same_label_due(tmp_path, study, capsys):
    bad = paired_run(tmp_path, study["a"], "write", 1, heat_ms=5001)
    assert "(5.00%)" in (bad / "env.txt").read_text()
    disk = {"over_2ms_with_major_fault": 67}
    paired_run(tmp_path, study["a"], "aging", 1, search=disk)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs
    assert dict(excluded) == {"a-100k-write-r1": "heat above 5%", "a-100k-aging-r1": "disk waits"}
    assert list(paired.schedule(study, runs))[:2] == ["a-100k-write-r1", "a-100k-aging-r1"]
    assert not capsys.readouterr().out


def test_paired_counts_the_threshold_and_memory_limit_exception(tmp_path, study):
    paired_run(tmp_path, study["a"], "write", 1, heat_ms=5000)
    disk = {"over_2ms_with_major_fault": 67}
    d = paired_run(tmp_path, study["a"], "aging", 1, search=disk)
    with (d / "env.txt").open("a") as out:
        out.write("driver exit 0; memory.events: low 0 high 0 max 2 oom 0\n")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert len(runs) == 2 and not excluded


@pytest.mark.parametrize(
    "change",
    [
        "metric",
        "dim",
        "rate",
        "grid",
        "params",
        "queries",
        "build",
        "line",
        "heat",
        "truth mix",
        "counts",
        "checkpoint",
        "live_end",
    ],
)
def test_paired_refuses_inconsistent_runs(tmp_path, study, change):
    paired_run(tmp_path, study["a"], "aging", 1)
    folder = paired_run(tmp_path, study["a"], "write", 1)
    file = folder / "result.jsonl"
    record = json.loads(file.read_text())
    if change == "checkpoint":
        record["checkpoints"][1]["op"] += 1
    elif change == "live_end":
        record["live_end"] -= 1
    elif change == "truth mix":
        record["truth"]["mix"] = "write"
    elif change == "counts":
        record["add"]["n"] += 1
        record["delete"]["n"] -= 1
    elif change == "metric":
        record["metric"] = "l2"
    elif change == "dim":
        record["truth"]["dim"] = 128
    elif change == "rate":
        record["rate"] = 300.0
    elif change == "grid":
        record["effort_grid"] = [10]
    elif change == "params":
        record["params"]["M"] = 1
    elif change == "queries":
        record["truth"]["queries"] = "f" * 16
    elif change == "build":
        env = folder / "env.txt"
        env.write_text(env.read_text().replace("1" * 64, "3" * 64))
    elif change == "line":
        line = folder / "LINE"
        line.write_text(line.read_text().replace("rate 500", "rate 300"))
    elif change == "heat":
        (folder / "heat.tsv").write_text("100\t0\n200\t50\n")
    file.write_text(json.dumps(record) + "\n")
    with pytest.raises(ValueError, match=folder.name):
        paired.collect([tmp_path], study, "cohere")


@pytest.mark.parametrize("text", ["", "{}\n{}", "{", "null", '{"a":NaN}', '{"x":1,"x":2}', '{"x":1e999}'])
def test_paired_rejects_bad_json_before_scheduling(tmp_path, study, text):
    folder = paired_run(tmp_path, study["a"], "aging", 1)
    (folder / "result.jsonl").write_text(text)
    with pytest.raises(ValueError, match=folder.name):
        paired.collect([tmp_path], study, "cohere")


def test_paired_accepts_sift_only_under_its_own_metric_and_refuses_extra_labels(tmp_path, study):
    paired_run(tmp_path, study["a"], "write", 1, dataset="sift")
    runs, _ = paired.collect([tmp_path], study, "sift")
    assert list(paired.schedule(study, runs))[:2] == ["a-100k-write-r2", "a-100k-aging-r1"]
    with pytest.raises(ValueError, match="LINE"):
        paired.collect([tmp_path], study, "cohere")
    paired_run(tmp_path, study["a"], "write", 4, dataset="sift")
    with pytest.raises(ValueError, match="unexpected label"):
        paired.collect([tmp_path], study, "sift")


def test_paired_uses_only_counted_markers_and_writes_only_labels_to_stdout(tmp_path, study, capsys, monkeypatch):
    trial = paired_run(tmp_path, study["a"], "write", 1, marker="program failed")
    with (trial / "env.txt").open("a") as out:
        out.write("KIT overrides: KIT_ANY_HEAT\n")
    partial = tmp_path / "a-100k-aging-r1"
    partial.mkdir()
    (partial / "result.jsonl").write_text("")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs and excluded == [(trial.name, "trial override")]
    monkeypatch.setattr(paired, "SETTINGS", tmp_path / "study.tsv")
    paired.main(["next", "--dataset", "cohere", str(tmp_path)])
    output = capsys.readouterr()
    assert output.out.splitlines()[:2] == ["a-100k-write-r1", "a-100k-aging-r1"]
    assert "500 mixed operations/s" in output.err
    assert "Finish 100K before starting 1M" in output.err
    assert "At most four concurrent jobs" in output.err
    assert "solo and four-job controls" in output.err
    assert "Never overlap" in output.err


def test_paired_requires_one_driver_across_libraries(tmp_path, study):
    paired_run(tmp_path, study["a"], "write", 1)
    folder = paired_run(tmp_path, study["scan"], "aging", 1, marker="program failed")
    env = folder / "env.txt"
    env.write_text(env.read_text().replace("1" * 64, "3" * 64))
    with pytest.raises(ValueError, match="driver changed"):
        paired.collect([tmp_path], study, "cohere")


def test_paired_refuses_duplicate_counted_labels(tmp_path, study):
    other = tmp_path / "other"
    other.mkdir()
    for folder in (tmp_path, other):
        paired_run(folder, study["a"], "write", 1)
    with pytest.raises(SystemExit, match="two folders"):
        paired.collect([tmp_path, other], study, "cohere")


@pytest.mark.parametrize(
    "heap",
    [
        "-Xmx2g",
        "-Xmx1g",
        "-Xmx2g -Xms2g",
        "-Xmx2g -XX:MaxHeapSize=4g",
        "-Xmx2g -XX:+UseParallelGC",
        "-Xmx2g -XX:ActiveProcessorCount=1",
    ],
)
def test_paired_checks_the_common_java_heap(tmp_path, heap):
    settings = tmp_path / "study.tsv"
    settings.write_text("lucene\tlucene\t{}\tform=8-bit\n")
    study = paired.settings(settings)
    flags = "--add-modules=jdk.incubator.vector --enable-native-access=ALL-UNNAMED -Xrs -XX:-UsePerfData -XX:UseAVX=2"
    stats = {"jvm_args": f"{flags} {heap} -XX:ActiveProcessorCount=2 -XX:+UseG1GC", "borrowed_bytes": 1 << 20}
    paired_run(tmp_path, study["lucene"], "write", 1, adapter_stats_end=stats)
    if heap == "-Xmx2g":
        runs, _ = paired.collect([tmp_path], study, "cohere")
        assert "lucene-100k-write-r1" in runs
    else:
        with pytest.raises(ValueError, match="JVM heap"):
            paired.collect([tmp_path], study, "cohere")


def test_paired_refuses_legacy_heap_settings(tmp_path):
    settings = tmp_path / "study.tsv"
    settings.write_text('lucene\tlucene\t{"heap_mb":1024}\tform=8-bit\n')
    with pytest.raises(ValueError, match="Java heaps"):
        paired.settings(settings)


@pytest.mark.parametrize("marker", ["program failed", "killed by the memory limit"])
def test_failed_attempt_can_leave_partial_json(tmp_path, study, marker):
    folder = paired_run(tmp_path, study["a"], "write", 1, marker=marker)
    (folder / "result.jsonl").write_bytes(b'{"aborted_at_op":0,')
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert runs[folder.name].failure == marker and not excluded
    assert not any(label.startswith("a-100k-") and "-r" in label for label in paired.schedule(study, runs))


def test_trial_label_does_not_block_study(tmp_path, study):
    folder = paired_run(tmp_path, study["a"], "write", 4)
    (folder / "env.txt").write_text("KIT overrides: KIT_ANY_MEM")
    (folder / "result.jsonl").write_text("bad")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs and excluded == [(folder.name, "trial override")]


@pytest.mark.parametrize("adapter", ["lucene", "jvector"])
@pytest.mark.parametrize("marker", ["program failed", "killed by the memory limit"])
def test_failed_java_attempt_requires_launch_evidence(tmp_path, adapter, marker):
    lib = paired.Library(adapter, adapter, "{}", {})
    folder = paired_run(tmp_path, lib, "write", 1, marker=marker)
    env = folder / "env.txt"
    original = env.read_text()
    for opts in (
        None,
        b"-Xmx12g -XX:ActiveProcessorCount=2 -XX:+UseG1GC",
        b"-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC",
    ):
        if opts is not None:
            env.write_text(original + f"JVM options SHA256 {hashlib.sha256(opts).hexdigest()}\n")
        if opts and opts.startswith(b"-Xmx2g "):
            runs, excluded = paired.collect([tmp_path], {adapter: lib}, "cohere")
            assert not excluded and runs[folder.name].failure == marker
        else:
            with pytest.raises(ValueError, match="unverified Java launch"):
                paired.collect([tmp_path], {adapter: lib}, "cohere")


def test_final_heat_check_without_ran_is_reported_beside_replacement(tmp_path, study):
    archive = tmp_path / "archive"
    archive.mkdir()
    hot = paired_run(archive, study["a"], "write", 1, heat_ms=5001)
    (hot / "RAN").unlink()
    cold = paired_run(tmp_path, study["a"], "write", 1)
    live = paired_run(tmp_path, study["a"], "aging", 1)
    (live / "RAN").unlink()
    (live / "env.txt").write_text("running")
    (live / "result.jsonl").write_text("{")
    runs, excluded = paired.collect([tmp_path, archive], study, "cohere")
    assert list(runs) == [cold.name]
    assert excluded == [(hot.name, "heat above 5%")]


def test_disk_interference_is_checked_before_counting_early_stop(tmp_path, study):
    disk = {"over_2ms_with_major_fault": 60}
    disk.update(over_100ms=201, sched_p99_us=100001, sched_max_us=100001)
    d = paired_run(tmp_path, study["a"], "write", 1, search=disk, aborted_at_op=90000, ops_done=90000, p99_stopped=True)
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not runs and excluded == [(d.name, "disk waits")]
    assert d.name in paired.schedule(study, runs)
    with (d / "env.txt").open("a") as out:
        out.write("driver exit 0; memory.events: low 0 high 0 max 2 oom 0\n")
    runs, excluded = paired.collect([tmp_path], study, "cohere")
    assert not excluded and runs[d.name].failure == "search p99 over 100 ms"


def test_completed_java_run_with_unparseable_diagnostics(tmp_path):
    lib = paired.Library("lucene", "lucene", "{}", {})
    opts = "-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC"
    error = '{"stats_error":"first line\nsecond line"}'
    folder = paired_run(
        tmp_path,
        lib,
        "write",
        1,
        adapter_stats_load=error,
        adapter_stats_end=error,
        vectors_borrowed=False,
        vectors_caller_must_keep_bytes_after_load=0,
        vectors_caller_must_keep_bytes_end=0,
    )
    file = folder / "result.jsonl"
    record = json.loads(file.read_text())
    record["checkpoints"][1]["adapter_stats"] = error
    file.write_text(json.dumps(record))
    with (folder / "env.txt").open("a") as out:
        out.write(f"JVM options SHA256 {hashlib.sha256(opts.encode()).hexdigest()}\n")
    runs, excluded = paired.collect([tmp_path], {"lucene": lib}, "cohere")
    assert not excluded and runs[folder.name].values[7:9] == (100, 50)


def test_paired_rejects_bad_checkpoint_stats_for_borrowed_vectors(tmp_path, study):
    folder = paired_run(tmp_path, study["a"], "write", 1)
    file = folder / "result.jsonl"
    record = json.loads(file.read_text())
    record["checkpoints"][1]["adapter_stats"] = "invalid"
    file.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="invalid statistics for borrowed vectors"):
        paired.collect([tmp_path], study, "cohere")


def test_java_stats_failure_uses_launch_evidence(tmp_path):
    lib = paired.Library("jvector", "jvector", "{}", {})
    opts = "-Xmx2g -XX:ActiveProcessorCount=2 -XX:+UseG1GC"
    error = {"stats_error": "statistics unavailable"}
    folder = paired_run(
        tmp_path,
        lib,
        "write",
        1,
        adapter_stats_load=error,
        adapter_stats_end=error,
        ops_done=10000,
        aborted_at_op=10000,
        p99_stopped=True,
        search={"over_100ms": 201, "sched_p99_us": 100001, "sched_max_us": 100001},
    )
    with pytest.raises(ValueError, match="unverified Java launch"):
        paired.collect([tmp_path], {"jvector": lib}, "cohere")
    with (folder / "env.txt").open("a") as out:
        out.write(f"JVM options SHA256 {hashlib.sha256(opts.encode()).hexdigest()}\n")
    runs, excluded = paired.collect([tmp_path], {"jvector": lib}, "cohere")
    assert not excluded and runs[folder.name].failure == "search p99 over 100 ms"
    file = folder / "result.jsonl"
    record = json.loads(file.read_text())
    record["adapter_stats_load"] = {"jvm_args": "-Xmx1g"}
    file.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="JVM heap"):
        paired.collect([tmp_path], {"jvector": lib}, "cohere")


def test_direct_checks_only_counted_results(tmp_path, study):
    disk = paired_run(tmp_path, study["a"], "write", 1, search={"over_2ms_with_major_fault": 60})
    cold = paired_run(tmp_path, study["a"], "aging", 1)
    verified = []
    runs, excluded = paired.collect(
        [tmp_path], study, "cohere", verify=lambda row, lib, failed: verified.append(row["arm"])
    )
    assert verified == list(runs) == [cold.name]
    assert excluded == [(disk.name, "disk waits")]
