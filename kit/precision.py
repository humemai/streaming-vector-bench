"""Select the first supported precision reaching the initial tuning target.

Run from the repository root with
    uv run --no-project python kit/precision.py LIBRARY DATASET SIZE candidates.json
The input is an ascending JSON array of [bits, expected adapter params, evidence file].
The operator supplies all supported widths. Only the files through the first hit are read.
"""

import argparse
import json
import math
import re
from pathlib import Path

from paired import DATASETS, GRID, SIZES, count, match, number, parse, require

TARGET = 0.97
GRIDS = {
    "ngt": "1.0,1.02,1.05,1.08,1.1,1.15,1.2,1.3,1.5,1.75,2.0,2.5,3.0,4.0,5.0,6.0,8.0,10.0,14.0,20.0",
    "scann": "1,2,4,8,12,16,24,32,48,64,96,128,192,256,384,512,768,1024,2048,5000",
}
ADAPTERS = {"qdrant": "qdrant-edge", "rabitq": "rabitqlib", "faiss-flat": "faiss"}


def check_storage(lib, width, params, stats, metric, dim):
    """Use loaded stats, since capability text describes all modes, including reranking."""
    if lib in ("lance", "lucene", "qdrant"):
        match(params, rescore=False)
        match(stats, rescore=False)
    if lib == "lucene":
        if width == 8:
            match(params, format="sq", encoding="UNSIGNED_BYTE")
            match(stats, format="sq", encoding="UNSIGNED_BYTE")
        else:
            require(width == 32, "unsupported Lucene width")
            match(params, format="hnsw")
            match(stats, format="hnsw", encoding="FLOAT32")
    elif lib in ("faiss", "faiss-flat"):
        if lib == "faiss-flat":
            require(width == 8, "expected 8-bit reference")
        index = "ivfsq" if lib == "faiss-flat" else {8: "hnswsq", 32: "hnswflat"}[width]
        match(params, index=index, rerank_k=0)
        match(stats, index=index, rerank_k=0, code_bytes_per_row=dim * width // 8)
        require(number(stats["bytes_rerank_store"], "bytes_rerank_store") == 0, "unexpected rerank storage")
    elif lib == "diskann3":
        match(params, bits=width, repr="scalar" if width == 8 else "full")
        if width == 8:
            match(params, rerank="none")
        match(stats, bits=width, repr=params["repr"], rerank_f16=False)
    else:
        match(stats, code_bits=width)
        if lib == "scann":
            match(params, reorder="none", code_bits=width)
            match(stats, reorder="none", reorder_candidates=0)
        elif lib == "vsag":
            match(params, rerank="none")
            match(stats, rerank="none", base=params["base"])
        elif lib == "jvector":
            match(params, repr="full")
            match(stats, repr="full")
        elif lib == "usearch":
            match(stats, dtype=params["dtype"])
            require({"i8": 8, "bf16": 16, "f16": 16, "f32": 32}[params["dtype"]] == width, "unexpected dtype")
            require(metric != "l2" or params["dtype"] != "i8", "usearch i8 requires cosine")
        elif lib == "ngt":
            match(stats, object=params["object"])
            require(params["object"] == {8: "qsuint8", 16: "f16", 32: "f32"}[width], "unexpected object")
        elif lib == "svs":
            match(stats, repr=params["repr"])
            require(params["repr"] == {8: "sq8", 16: "f16", 32: "full"}[width], "unexpected SVS form")
        elif lib == "qdrant":
            match(stats, quantization=params["quantization"])
            require({"tq8only": 8, "sq8": 8, "none": 32}[params["quantization"]] == width, "unexpected Qdrant form")
        elif lib == "rabitq":
            match(params, nbits=width)
        elif lib == "lance":
            require(params["quantization"] == {8: "sq8", 32: "none"}[width], "unexpected Lance form")
        elif lib == "zvec":
            require(params["quantize"] == {8: "int8", 16: "fp16", 32: "none"}[width], "unexpected zvec form")
        else:
            require(lib == "hnswlib" and width == 32, "unsupported library or form")
    for key, off in (
        ("rescore", False),
        ("rerank", "none"),
        ("rerank_f16", False),
        ("rerank_k", 0),
        ("reorder", "none"),
        ("reorder_candidates", 0),
    ):
        for fields in (params, stats):
            if key in fields:
                match(fields, **{key: off})


def tuning(row, lib):
    """Replay the driver's ascending grid and integer bisection, including near-best misses."""
    grid = list(map(float, GRIDS.get(lib, GRID).split(",")))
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
                best = max(best, recall)
                if recall >= need:
                    hi, chosen = mid, recall
                else:
                    lo = mid
    require(not list(trials), "unexpected extra trials")
    # target_met describes the grid alone. A later midpoint can improve the maximum.
    if "target_met" in row:
        match(row, target_met=met)
    if "setting" in row or "effort_tune_recall" in row:
        require(number(row["setting"], "setting") == hi, "inconsistent chosen setting")
        match(row, effort_tune_recall=chosen)
    return best


def evidence(lib, dataset, size, width, params, file):
    metric, dim = DATASETS[dataset]
    n = SIZES[size]
    row = parse(Path(file).read_text())
    match(row, metric=metric, n=n, target=TARGET, tune_queries=1000, tune_truth_from_file=True)
    actual = row["params"].copy()
    if "capacity_hint" in actual:
        capacity = count(actual.pop("capacity_hint"), "capacity_hint")
        require(capacity >= n, "capacity below load size")
        if "capacity_hint" in row:
            match(row, capacity_hint=capacity)
    require(json.dumps(actual, sort_keys=True) == json.dumps(params, sort_keys=True), "params differ")
    if "adapter" in row:
        name = "svs-plain" if lib == "svs" and width == 8 else ADAPTERS.get(lib, lib)
        match(row["adapter"], name=name)
        require(metric in row["adapter"]["metrics"], "unsupported adapter metric")
    if "truth" in row:
        truth = row["truth"]
        match(truth, n=n, metric=metric, dim=dim, k=10, first_tune_query=500, tune_queries=1000, seed=3)
        require(re.fullmatch("[0-9a-f]{16}", truth["queries"]), "invalid query fingerprint")
        require(
            truth["first_row"] == {"window": 0, "growth": 5_000_000, "write": 5_000_000}[truth["mix"]],
            "unexpected initial rows",
        )
    if "result_version" in row:
        match(row, result_version=3, rep=1, threads=2, seed=3)
        require(row["kind"] in ("core", "calibration"), "unexpected result kind")
        require("least effort with tune recall@10 >= target" in row["effort_rule"], "unexpected effort rule")
        for key in ("adapter", "truth", "target_met", "setting", "effort_tune_recall"):
            require(key in row, f"missing {key}")
        match(row["truth"], mix=row["mix"])
    check_storage(lib, width, params, row["adapter_stats_load"], metric, dim)
    return tuning(row, lib)


def select(library, dataset, size, candidates):
    require(dataset in DATASETS and size in SIZES, "unexpected dataset or size")
    require(isinstance(candidates, (tuple, list)) and candidates, "expected candidates")
    previous = 0
    for width, params, file in candidates:
        require(type(width) is int and width in (8, 16, 32) and width > previous, "expected ascending widths")
        require(isinstance(params, dict) and "capacity_hint" not in params, "expected adapter params")
        require(isinstance(file, (str, Path)) and str(file), "expected evidence path")
        previous = width
    checked = []
    for width, params, file in candidates:
        try:
            best = evidence(library, dataset, size, width, params, file)
        except (AttributeError, KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
            raise ValueError(f"{file}: invalid tuning evidence: {exc}") from exc
        checked.append(dict(width=width, best_recall=best, path=str(file)))
        if best >= TARGET:
            return dict(status="selected", width=width, params=params, checked=checked)
    best = max(checked, key=lambda item: item["best_recall"])
    return dict(status="unresolved", width=None, params=None, best_width=best["width"], checked=checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library")
    parser.add_argument("dataset", choices=DATASETS)
    parser.add_argument("size", choices=SIZES)
    parser.add_argument("candidates", type=Path)
    args = parser.parse_args()
    try:
        candidates = parse('{"candidates":' + args.candidates.read_text() + "}")["candidates"]
        print(json.dumps(select(args.library, args.dataset, args.size, candidates), sort_keys=True))
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
