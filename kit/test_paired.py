"""The settings every library gets, and the checks a counted run of them must pass."""

from pathlib import Path

import paired
import pytest

LIBS = paired.settings(Path(__file__).with_name("settings.tsv"))


def test_every_library_gets_the_same_settings():
    assert sorted(LIBS) == sorted(
        "diskann3 faiss faiss-flat hnswlib jvector lance lucene ngt qdrant scann svs usearch vsag zvec".split()
    )
    params = {name: paired.parse(lib.sized("100k")) for name, lib in LIBS.items()}
    # libraries that double M on the bottom layer get 16, the others at most 32 links
    for name, key in (("hnswlib", "M"), ("usearch", "connectivity"), ("faiss", "M"), ("qdrant", "m")):
        assert params[name][key] == 16
    for name, key in (("lucene", "M"), ("lance", "m"), ("zvec", "M"), ("ngt", "edges")):
        assert params[name][key] == 16
    for name, key in (("jvector", "M"), ("vsag", "max_degree"), ("diskann3", "max_degree"), ("svs", "R")):
        assert params[name][key] == 32
    build = "ef_construction expansion_add ef_construct beam_width L_build".split()
    for name, p in params.items():
        assert all(p[key] == 100 for key in build if key in p), name
    assert params["scann"]["leaves"] == 316
    assert paired.parse(LIBS["scann"].sized("1m"))["leaves"] == 1000
    assert '"leaves":316}' in LIBS["scann"].line("100k", "write", "l2", "local", 1)
    config = Path(__file__).with_name("config.env").read_text()
    assert f"\nTARGET={paired.TARGET}\n" in config


def record(name="hnswlib", recalls=(0.955,), **changes):
    """A run as far as check() reads it: the stored form and the tuning sweep."""
    lib = LIBS[name]
    p = paired.parse(lib.sized("100k"))
    grid = list(map(float, lib.grid().split(",")))
    stats = dict(p, code_bits=32)
    row = dict(
        kind="core",
        n=100000,
        metric="l2",
        truth=dict(dim=128),
        adapter_stats_load=stats,
        adapter_stats_end=stats,
        effort_grid=grid,
        sweep=[dict(setting=grid[i], tune_recall=r, bisect=False) for i, r in enumerate(recalls)],
        target_met=recalls[-1] >= paired.TARGET,
        setting=grid[len(recalls) - 1],
        effort_tune_recall=recalls[-1],
    )
    return row | changes, lib


def test_check_accepts_the_first_effort_at_the_target():
    paired.check(*record())


@pytest.mark.parametrize(
    "stats",
    [
        {"code_bits": 16, "M": 16, "ef_construction": 100},
        {"code_bits": 32, "M": 32, "ef_construction": 100},
        {"code_bits": 32, "M": 16, "ef_construction": 200},
        {"code_bits": 32, "M": 16, "ef_construction": 100, "rescore": True},
    ],
)
def test_check_refuses_another_form_or_build_value(stats):
    row, lib = record(adapter_stats_end=stats)
    with pytest.raises(ValueError):
        paired.check(row, lib)


def test_check_refuses_rescoring_and_another_tree():
    row, lib = record("scann")
    good = dict(code_bits=32, reorder="none", reorder_candidates=0, partitions=316)
    row["adapter_stats_load"] = row["adapter_stats_end"] = good
    paired.check(row, lib)
    for change in (dict(reorder_candidates=317), dict(partitions=500)):
        with pytest.raises(ValueError):
            paired.check(row | {"adapter_stats_end": good | change}, lib)


def test_tuning_bisects_between_grid_values():
    row, lib = record()
    sweep = [(10, 0.9, False), (16, 0.99, False), (13, 0.96, True), (11, 0.94, True), (12, 0.955, True)]
    row["sweep"] = [dict(setting=e, tune_recall=r, bisect=b) for e, r, b in sweep]
    row |= dict(target_met=True, setting=12, effort_tune_recall=0.955)
    paired.tuning(row, lib)
    for change in (dict(sweep=row["sweep"][:-1]), dict(setting=13), dict(effort_tune_recall=0.99)):
        with pytest.raises(ValueError):
            paired.tuning(row | change, lib)


def test_a_build_that_misses_takes_the_least_effort_near_its_best():
    row, lib = record()
    n = len(row["effort_grid"])
    sweep = [dict(setting=e, tune_recall=0.93 if e >= 64 else 0.9, bisect=False) for e in row["effort_grid"]]
    sweep += [dict(setting=e, tune_recall=0.9, bisect=True) for e in (56, 60, 62, 63)]
    row |= dict(sweep=sweep, target_met=False, setting=64, effort_tune_recall=0.93)
    assert len(sweep) == n + 4
    paired.tuning(row, lib)


def test_check_holds_the_bottom_layer_to_32_links():
    row, lib = record("lance")
    good = dict(row["adapter_stats_load"], m0=32, rescore=False)
    row["adapter_stats_load"] = row["adapter_stats_end"] = good
    paired.check(row, lib)
    with pytest.raises(ValueError):
        paired.check(row | {"adapter_stats_end": good | {"m0": 64}}, lib)


def test_storage_checks_follow_the_adapter_not_the_label():
    row, lib = record("vsag")
    row["adapter_stats_load"] = row["adapter_stats_end"] = dict(row["adapter_stats_load"], rerank="none")
    paired.check(row, paired.Library("vsag-marks", lib.adapter, lib.params, lib.flags))


def test_the_scan_reference_must_be_exhaustive():
    row, lib = record("faiss")
    row["adapter_stats_load"] = row["adapter_stats_end"] = dict(
        row["adapter_stats_load"], code_bytes_per_row=512, bytes_rerank_store=0
    )
    paired.check(row, lib)
    with pytest.raises(ValueError):
        paired.check(row, paired.Library("scan", lib.adapter, lib.params, {"reference": ""}))


def test_check_reads_back_partitions_and_alpha():
    for name, key, good, bad in (("lance", "partitions", 1, 8), ("diskann3", "alpha", 1.2000000476837158, 2.0)):
        row, lib = record(name)
        stats = dict(row["adapter_stats_load"], m0=32, rescore=False, rerank_f16=False) | {key: good}
        row["adapter_stats_load"] = row["adapter_stats_end"] = stats
        paired.check(row, lib)
        with pytest.raises(ValueError):
            paired.check(row | {"adapter_stats_end": stats | {key: bad}}, lib)


def test_check_refuses_a_record_without_the_reported_build_values():
    for name, keys in paired.REPORTS.items():
        for key in keys:
            row, lib = record(name)
            stats = dict(
                row["adapter_stats_load"], m0=32, rescore=False, rerank_f16=False, format="hnsw", encoding="FLOAT32"
            )
            del stats[key]
            row["adapter_stats_load"] = row["adapter_stats_end"] = stats
            with pytest.raises(ValueError):
                paired.check(row, lib)
