"""Regression cases for independent growth-based selection and stream verification."""

import json
from pathlib import Path

import direct
import paired
import pytest


def forms(dataset="sift"):
    return dict(
        direct.candidates(dataset, paired.settings(Path(__file__).resolve().parents[1] / "docs/paired/cohere.tsv"))
    )


def record(root, size, width, hit=True):
    lib = forms()["vsag"][width]
    p = paired.parse(lib.params)
    n = paired.SIZES[size]
    ops, rows, _ = paired.STREAMS[size, "write"]
    grid = list(map(float, lib.grid().split(",")))
    stats = dict(p, code_bits=width)
    recall = 0.97 if hit else 0.9699
    row = dict(
        kind="calibration",
        result_version=3,
        rep=1,
        seed=3,
        threads=2,
        mix="growth",
        n=n,
        metric="l2",
        target=0.97,
        params=p,
        adapter=dict(name="vsag", metrics=["l2"]),
        adapter_stats_load=stats,
        adapter_stats_end=stats,
        truth=dict(
            version=2,
            mix="growth",
            ops=ops,
            rows=rows,
            n=n,
            metric="l2",
            dim=128,
            k=10,
            seed=3,
            first_row=5000000,
            first_scored_query=3000,
            scored_queries=1000,
            first_tune_query=500,
            tune_queries=1000,
            pool="a" * 16,
            queries="b" * 16,
        ),
        tune_queries=1000,
        tune_truth_from_file=True,
        target_met=hit,
        setting=grid[0],
        effort_tune_recall=recall,
        effort_rule="least effort with tune recall@10 >= target",
        effort_grid=grid,
        sweep=[dict(setting=x, bisect=False, tune_recall=recall) for x in (grid[:1] if hit else grid)],
    )
    f = root / "sift" / size / "vsag" / f"{width}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(row))
    return f, row


def choose(root, size="100k"):
    return direct.choose("vsag", "sift", size, forms()["vsag"], root)


def test_select_each_size(tmp_path):
    record(tmp_path, "100k", 8)
    record(tmp_path, "1m", 16)
    assert choose(tmp_path)[1]["width"] == 8
    with pytest.raises(ValueError):
        choose(tmp_path, "1m")
    record(tmp_path, "1m", 8, False)
    assert choose(tmp_path, "1m")[1]["width"] == 16


def test_scoring_stats_and_inputs(tmp_path):
    f, row = record(tmp_path, "100k", 8)
    lib, s = choose(tmp_path)
    row["mix"] = "window"
    row["truth"]["pool"] = "c" * 16
    direct.validate_run(row, lib, "sift", s)
    row["adapter_stats_end"] = dict(row["adapter_stats_load"], rerank="fp32")
    with pytest.raises(ValueError):
        direct.validate_run(row, lib, "sift", s)
    f.write_text(json.dumps(row))
    with pytest.raises(ValueError):
        choose(tmp_path)


def test_direct_forms_and_roundtrip(tmp_path):
    sift = forms()
    assert list(sift["usearch"]) == [16, 32]
    assert list(forms("cohere")["usearch"]) == [8, 16, 32]
    assert list(sift["jvector"]) == [32]
    assert paired.parse(sift["diskann3"][8].params)["rerank"] == "none"
    assert all(paired.parse(lib.params)["reorder"] == "none" for lib in sift["scann"].values())
    assert sift["svs"][8].flags["so"] == "libbk_svs_plain.so"
    settings = tmp_path / "settings.tsv"
    selected = {k: next(iter(v.values())) for k, v in sift.items()}
    settings.write_text("# direct l2 100k\n" + "\n".join(map(direct.tsv, selected.values())))
    assert paired.settings(settings) == selected


def test_java_failure_still_counts(tmp_path):
    _, row = record(tmp_path, "100k", 8)
    lib = forms()["jvector"][32]
    row["adapter_stats_load"] = {"repr": "full", "code_bits": 32}
    row["adapter_stats_end"] = {"stats_error": "unavailable"}
    selection = dict(width=32, queries="b" * 16, pool="a" * 16)
    direct.validate_run(row, lib, "sift", selection, True)
    with pytest.raises(KeyError):
        direct.validate_run(row, lib, "sift", selection)
    row["adapter_stats_end"]["rerank"] = "fp32"
    with pytest.raises(KeyError):
        direct.validate_run(row, lib, "sift", selection, True)


def test_miss_leaves_other_libraries_schedulable(tmp_path):
    for bits in (8, 16, 32):
        record(tmp_path, "100k", bits, hit=False)
    lib, decision = choose(tmp_path)
    assert lib is None and decision["status"] == "unresolved"
    assert len(decision["checked"]) == 3 and decision["queries"] == "b" * 16


def test_unresolved_archive_is_listed_without_blocking_others(tmp_path):
    folder = tmp_path / "rabitq-1m-write-r1"
    folder.mkdir()
    (folder / "RAN").write_text("result")
    (folder / "env.txt").write_text("")
    libs = {"vsag": forms()["vsag"][8]}
    runs, excluded = paired.collect([tmp_path], libs, "sift", size_only="1m", unresolved=["rabitq"])
    assert not runs and excluded == [(folder.name, "unresolved precision")]
    assert list(paired.schedule(libs, runs, sizes=("1m",))) == ["vsag-1m-write-r1", "vsag-1m-aging-r1"]
    with pytest.raises(ValueError, match="wrong size"):
        paired.collect([tmp_path], libs, "sift", size_only="100k", unresolved=["rabitq"])
