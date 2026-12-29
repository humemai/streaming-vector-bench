"""Generate candidate settings and replay the per-size direct-scoring selection."""

import argparse
import hashlib
import json
from pathlib import Path

import paired
import precision
from paired import DATASETS, SIZES, STREAMS, Library, match, parse, require

# Apply only these representation changes to the paired study's frozen build settings.
# An absent width is unsupported by this index, not a failed recall check.
FORMS = {
    "hnswlib": {32: {}},
    "jvector": {32: {}},
    "usearch": {8: {"dtype": "i8"}, 16: {"dtype": "bf16"}, 32: {"dtype": "f32"}},
    "ngt": {8: {"object": "qsuint8"}, 16: {"object": "f16"}, 32: {"object": "f32"}},
    "scann": {b: {"reorder": "none", "code_bits": b} for b in (8, 16, 32)},
    "lucene": {8: {}, 32: {"format": "hnsw"}},
    "faiss": {8: {}, 32: {"index": "hnswflat"}},
    "qdrant": {8: {}, 32: {"quantization": "none"}},
    "rabitq": {8: {}},
    "vsag": {8: {}, 16: {"base": "fp16"}, 32: {"base": "fp32"}},
    "diskann3": {8: {"repr": "scalar", "bits": 8, "scalar_std": 2.0, "rerank": "none"}, 16: {}, 32: {"bits": 32}},
    "lance": {8: {"quantization": "sq8"}, 32: {}},
    "svs": {8: {"repr": "sq8"}, 16: {}, 32: {"repr": "full"}},
    "faiss-flat": {8: {}},
    "zvec": {8: {"quantize": "int8"}, 16: {}, 32: {"quantize": "none"}},
}


def candidates(dataset, base):
    require(set(base) == set(FORMS), "expected the complete original Cohere settings")
    for name, old in base.items():
        choices = {}
        for bits, changes in FORMS[name].items():
            if dataset == "sift" and name == "usearch" and bits == 8:
                continue
            params = parse(old.params) | changes
            flags = dict(old.flags)
            if name == "svs" and bits == 8:
                flags["so"] = "libbk_svs_plain.so"
            flags["form"] = f"{bits}-bit"
            choices[bits] = Library(name, old.adapter, json.dumps(params, separators=(",", ":")), flags)
        yield name, choices


def tsv(lib):
    flags = ",".join(f"{k}={v}" if v else k for k, v in lib.flags.items())
    return "\t".join((lib.name, lib.adapter, lib.params, flags))


def choose(name, dataset, size, choices, root):
    """Only the fixed growth load is used to select a form. No outcome fields are inspected."""
    files = [(b, parse(lib.params), root / dataset / size / name / f"{b}.jsonl") for b, lib in choices.items()]
    decision = precision.select(name, dataset, size, files)
    require(decision["status"] == "selected", f"{name}: no width reached the target, review {decision}")
    fingerprints = set()
    for entry in decision["checked"]:
        raw = Path(entry["path"]).read_bytes()
        row = parse(raw.decode())
        match(row, result_version=3, mix="growth", seed=3, threads=2, rep=1)
        ops, rows, _ = STREAMS[size, "write"]
        match(
            row["truth"],
            version=2,
            mix="growth",
            ops=ops,
            rows=rows,
            first_row=5_000_000,
            first_scored_query=3000,
            scored_queries=1000,
        )
        fingerprints.add((row["truth"]["pool"], row["truth"]["queries"]))
        entry["sha256"] = hashlib.sha256(raw).hexdigest()
    require(len(fingerprints) == 1, f"{name}: different calibration inputs")
    decision["pool"], decision["queries"] = fingerprints.pop()
    return choices[decision["width"]], decision


def validate_run(row, lib, dataset, selection, verified_failure=False):
    width = selection["width"]
    metric, dim = DATASETS[dataset]
    for phase in ("adapter_stats_load", "adapter_stats_end"):
        stats = row[phase]
        if (
            verified_failure
            and lib.adapter in ("lucene", "jvector")
            and (isinstance(stats, str) or (isinstance(stats, dict) and set(stats) == {"stats_error"}))
        ):
            continue
        precision.check_storage(lib.name, width, parse(lib.params), stats, metric, dim)
    match(row["truth"], queries=selection["queries"])
    if row["mix"] == "growth":
        match(row["truth"], pool=selection["pool"])
    precision.tuning(row, lib.name)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("candidates", "settings", "audit", "next", "report"))
    cli.add_argument("--dataset", choices=DATASETS, required=True)
    cli.add_argument("--size", choices=SIZES, required=True)
    cli.add_argument("--evidence", type=Path)
    cli.add_argument("--library", choices=FORMS)
    cli.add_argument("folders", nargs="*", type=Path)
    args = cli.parse_intermixed_args()
    try:
        base = paired.settings(Path(__file__).resolve().parents[1] / "docs/paired/cohere.tsv")
        specs = dict(candidates(args.dataset, base))
        if args.library:
            require(args.action in ("candidates", "audit", "settings"), "report or schedule the entire comparison")
            specs = {args.library: specs[args.library]}
        if args.action == "candidates":
            for choices in specs.values():
                for width, lib in choices.items():
                    print(width, tsv(lib), sep="\t")
            return
        require(args.evidence is not None, "provide --evidence")
        libs, decisions = {}, {}
        for name, choices in specs.items():
            libs[name], decisions[name] = choose(name, args.dataset, args.size, choices, args.evidence)
        require(len({(v["pool"], v["queries"]) for v in decisions.values()}) == 1, "different calibration inputs")
        if args.action == "audit":
            print(json.dumps(decisions, indent=2))
        elif args.action == "settings":
            metric = "l2" if args.dataset == "sift" else "cos"
            print(f"# direct {metric} {args.size}")
            for lib in libs.values():
                print(tsv(lib))
        else:
            require(args.folders, "supply the result directories for this size only")

            def verify(row, lib, verified_failure):
                validate_run(row, lib, args.dataset, decisions[lib.name], verified_failure)

            folders = dict.fromkeys(folder.resolve() for folder in args.folders)
            runs, excluded = paired.collect(folders, libs, args.dataset, size_only=args.size, verify=verify)
            if args.action == "report":
                paired.report(libs, runs, excluded, args.dataset, sizes=(args.size,))
            else:
                for label in paired.schedule(libs, runs, sizes=(args.size,)):
                    print(label)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
