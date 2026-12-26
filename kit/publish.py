"""Copies the files of finished runs into a folder that can be published: paths of the machine are taken out, no figure is touched.

uv run --no-project python -I publish.py <results folder>... --into results
"""

import argparse
import json
import re
import sys
from pathlib import Path

FILES = ("result.jsonl", "env.txt", "load.tsv", "heat.tsv", "LINE", "RAN")
PATH = re.compile(
    r"(?<![\w.:/])/(?!proc/|sys/)[\w.@-]+/[\w.@/-]+"
)  # an absolute path of two or more parts; /proc and /sys say nothing about a machine


def cleaned(x):
    """The same JSON value with every absolute path cut to what the run made itself, or named as removed."""
    if isinstance(x, dict):
        return {cleaned(k): cleaned(v) for k, v in x.items()}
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


def main():
    p = argparse.ArgumentParser()
    p.add_argument("folders", nargs="+", type=Path)
    p.add_argument("--into", required=True, type=Path)
    a = p.parse_args()
    runs = sorted(x.parent for f in a.folders for x in f.glob("*/RAN"))
    names = [x.name for x in runs]
    if twice := sorted({x for x in names if names.count(x) > 1}):
        sys.exit(f"publish: in two folders: {' '.join(twice)}")
    for run in runs:
        copy(run, a.into / run.name)
    print(f"{len(runs)} runs")


if __name__ == "__main__":
    main()
