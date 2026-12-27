"""Copies the files of finished runs into a folder that can be published: paths of the machine are taken out, no figure is touched.

uv run --no-project python publish.py <results folder>... --into results
"""

import argparse
import json
import re
import sys
from pathlib import Path

import summary

FILES = ("result.jsonl", "env.txt", "load.tsv", "heat.tsv", "LINE", "RAN")
PATH = re.compile(
    r"(?<![\w.:/])/(?!proc/|sys/|dev/cpu_dma_latency)[\w.@-]+/[\w.@/-]+"
)  # an absolute path of two or more parts; /proc, /sys, and this device are the same on every machine


def cleaned(x):
    """The same JSON value with every absolute path cut to what the run made itself, or named as removed. A path with a space in it is not recognized."""
    if isinstance(x, dict):
        out = {cleaned(k): "(path removed)" if k == "path" else cleaned(v) for k, v in x.items()}
        if len(out) < len(x):
            sys.exit(f"publish: two of these names are the same without their paths: {', '.join(x)}")
        return out
    if isinstance(x, list):
        return [cleaned(v) for v in x]
    if isinstance(x, str):
        return PATH.sub(lambda m: m[0].split(".live/", 1)[1] if ".live/" in m[0] else "(path removed)", x)
    return x


def copy(run, out):
    out.mkdir(parents=True)
    for name in FILES:
        if not (run / name).exists():
            continue
        text = (run / name).read_text()
        if name == "result.jsonl":
            text = "".join(json.dumps(cleaned(json.loads(x)), ensure_ascii=False) + "\n" for x in text.splitlines())
        if found := PATH.search(text):
            sys.exit(f"publish: {run / name} has a path: {found[0]}")
        (out / name).write_text(text)


def machine(folders, chosen):
    """The machine file to publish: the one that was named, or the only one the folders have."""
    files = [chosen] if chosen else [x for f in folders if (x := f / "build" / "machine.json").is_file()]
    facts = [cleaned(json.loads(x.read_text())) for x in files]
    if not facts:
        sys.exit("publish: no build/machine.json: name one with --machine")
    if any(x != facts[0] for x in facts):
        sys.exit("publish: the folders have different build/machine.json files: name one with --machine")
    return facts[0]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folders", nargs="+", type=Path)
    p.add_argument("--into", required=True, type=Path)
    p.add_argument("--machine", type=Path, help="the machine.json to publish, when the folders have different ones")
    a = p.parse_args()
    facts = machine(a.folders, a.machine)
    runs = summary.counted(a.folders)
    if any(a.into.glob("*/RAN")):
        sys.exit(f"publish: {a.into} has runs already: move them away first, or old and new runs would mix")
    for name, run in sorted(runs.items()):
        copy(run, a.into / name)
    (a.into / "build").mkdir(parents=True, exist_ok=True)
    (a.into / "build" / "machine.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(runs)} runs")


if __name__ == "__main__":
    main()
