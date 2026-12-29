# Results

One folder for each counted run: `result.jsonl` (all figures), `env.txt` (settings, memory, neighbors, heat of the run), `load.tsv` (what else ran), `heat.tsv`, `LINE` (the settings line), and `RAN` (how it ended). `build/machine.json` has the machine and the versions. In a label, `write` is the write-heavy test and `aging` the sliding window.

The files are written by the kit and copied here by script, which takes out paths of the machine and changes no figure:

```sh
uv run --no-project python kit/publish.py kit/results --into results  # several folders may be given, with --machine to choose the machine.json
```

VSAG ran under the name `vsag-marks`, to tell it from a second way of using it that was tried first. Its folders have the name `vsag`; inside the files the first name can still appear.

The tables and the machine page are made from these files:

```sh
uv run --no-project python -I kit/summary.py results --into docs/summary.md --into docs/results.md
uv run --no-project python -I kit/machine.py render results/build/machine.json --into docs/machine.md
```
