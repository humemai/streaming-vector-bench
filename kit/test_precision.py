"""Tune-only records and checks for reusing a complete driver result."""

import json

import pytest
from precision import GRID, select


def candidate(tmp_path, width=8, recall=0.97, **changes):
    params = {"base": {8: "sq8", 16: "fp16", 32: "fp32"}[width], "rerank": "none"}
    grid = list(map(float, GRID.split(",")))
    row = {
        "n": 100000,
        "metric": "l2",
        "params": params,
        "adapter_stats_load": dict(params, code_bits=width),
        "effort_grid": grid,
        "sweep": [
            dict(setting=effort, tune_recall=recall, bisect=False) for effort in (grid[:1] if recall >= 0.97 else grid)
        ],
        "target": 0.97,
        "tune_queries": 1000,
        "tune_truth_from_file": True,
    }
    row.update(changes)
    file = tmp_path / f"{width}.jsonl"
    file.write_text(json.dumps(row))
    return width, params, file


def test_first_hit(tmp_path):
    a = candidate(tmp_path, recall=0.9699)
    b = candidate(tmp_path, 16)
    result = select("vsag", "sift", "100k", [a, b, (32, {}, tmp_path / "unused")])
    assert (result["status"], result["width"], result["params"]) == ("selected", 16, b[1])
    assert [trial["best_recall"] for trial in result["checked"]] == [0.9699, 0.97]


def test_miss_and_missing(tmp_path):
    a = candidate(tmp_path, recall=0.96)
    b = candidate(tmp_path, 16, 0.95)
    result = select("vsag", "sift", "100k", [a, b])
    assert (result["status"], result["width"], result["best_width"]) == ("unresolved", None, 8)
    with pytest.raises(ValueError):
        select("vsag", "sift", "100k", [a, (16, {}, tmp_path / "missing")])
    with pytest.raises(ValueError):
        select("vsag", "sift", "100k", [b, a])


@pytest.mark.parametrize(
    "changes",
    [
        {"n": 1000000},
        {"metric": "cosine"},
        {"target": 0.95},
        {"tune_truth_from_file": False},
        {"tune_queries": 999},
        {"target_met": False},
        {"effort_grid": [10]},
        {"sweep": []},
        {"sweep": [{"setting": 10, "tune_recall": 0.96, "bisect": False}]},
        {"sweep": [{"setting": 10, "tune_recall": 0.97001, "bisect": False}]},
        {"sweep": [{"setting": 10, "tune_recall": float("nan"), "bisect": False}]},
        {"params": {"base": "fp32", "rerank": "none"}},
        {"adapter_stats_load": {"code_bits": 16, "rerank": "none", "base": "sq8"}},
        {"adapter_stats_load": {"code_bits": 8, "rerank": "fp32", "base": "sq8"}},
        {"adapter_stats_load": {"code_bits": 8, "base": "sq8"}},
    ],
)
def test_reject_invalid(tmp_path, changes):
    with pytest.raises(ValueError):
        select("vsag", "sift", "100k", [candidate(tmp_path, **changes)])


def test_driver_bisection_and_score_independence(tmp_path):
    sweep = [
        dict(setting=e, tune_recall=r, bisect=i >= 2)
        for i, (e, r) in enumerate([(10, 0.9), (16, 0.99), (13, 0.97), (11, 0.94), (12, 0.96)])
    ]
    row = candidate(
        tmp_path,
        sweep=sweep,
        setting=13,
        effort_tune_recall=0.97,
        target_met=True,
        recall_min=0.0,
        checkpoints=[{"recall": 0.0}],
        meets_limits=False,
    )
    assert select("vsag", "sift", "100k", [row])["width"] == 8
    for changes in (dict(sweep=sweep[:-1]), dict(setting=16), dict(effort_tune_recall=0.99)):
        data = json.loads(row[2].read_text())
        data.update(changes)
        row[2].write_text(json.dumps(data))
        with pytest.raises(ValueError):
            select("vsag", "sift", "100k", [row])


@pytest.mark.parametrize(
    "library,params,stats",
    [
        (
            "diskann3",
            {"bits": 8, "repr": "scalar", "rerank": "none"},
            {"bits": 8, "repr": "scalar", "rerank_f16": True},
        ),
        (
            "faiss",
            {"index": "hnswsq", "rerank_k": 0},
            {"index": "hnswsq", "rerank_k": 0, "code_bytes_per_row": 128, "bytes_rerank_store": 1},
        ),
        (
            "qdrant",
            {"quantization": "tq8only", "rescore": False},
            {"code_bits": 8, "quantization": "tq8only", "rescore": True},
        ),
        ("scann", {"reorder": "none", "code_bits": 8}, {"code_bits": 8, "reorder": "none", "reorder_candidates": 317}),
    ],
)
def test_reject_rescoring(tmp_path, library, params, stats):
    _, _, file = candidate(tmp_path, params=params, adapter_stats_load=stats)
    with pytest.raises(ValueError):
        select(library, "sift", "100k", [(8, params, file)])


def test_midpoint_reaches_target_after_grid_miss(tmp_path):
    grid = list(map(float, GRID.split(",")))
    sweep = [dict(setting=e, tune_recall=0.968 if e >= 64 else 0.96, bisect=False) for e in grid]
    sweep.extend(
        dict(setting=e, tune_recall=r, bisect=True) for e, r in [(56, 0.97), (52, 0.96), (54, 0.96), (55, 0.96)]
    )
    item = candidate(tmp_path, sweep=sweep, setting=56, effort_tune_recall=0.97, target_met=False)
    assert select("vsag", "sift", "100k", [item])["width"] == 8
