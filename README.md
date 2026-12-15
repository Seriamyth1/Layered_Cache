# Inode-class layered caching project

Live version of the design doc: https://claude.ai/artifact/1d3uMdQFFgwrhanxaPhtth

## Running the code
`./setup_data.sh` once, then `./smoke_test.sh` to check everything works (5–10 minutes). `RUNNING.md` has the command for every experiment. Paths are relative to this folder, so it runs from wherever the folder is.

## 0 Case study (start here)
A short write-up of the whole project: `0 Case study/Case study.pdf` (also Word, and [online](https://claude.ai/artifact/GpzdKewsh1PLid3N9MKbAT)).

## Tracking
- `ROADMAP.md`: what's still open, broken into steps, with a recommended order and a "done when" for each.
- `TRACKER.md`: every task, done and open, with IDs, status and dependencies.
- `CHANGELOG.md`: everything that has happened so far, newest first, including corrections and bugs found.
- `OPTIONS.md`: every improvement idea, tried or not, with the evidence and a verdict. **Read this before trying a new idea.**

## 1 Design doc
- `Inode-class layered caching design.docx` / `.md`: the full design (current version: v3.2), prior art, the fixes, all simulation results, design rules and remaining limits. The .md export leaves out the diagram; it's included separately.
- `Architecture diagram.png`: the v3.2 architecture (cache class and storage tier decided separately).

## 2 Simulator code (Python 3)
| File | What it is |
| --- | --- |
| `cachesim.py`, `run.py` | Round 1: synthetic workloads, design v1 |
| `crash.py` | Round 1: crash test of migration orders |
| `extra2.py` | Round 1: anti-bounce (damped) classifier |
| `sim2.py`, `real.py` | Round 2: design v2, real traces |
| `modelcheck.py` | Round 2: write-during-migration model check |
| `sim3.py` | Round 3: fair baselines (LRU, Linux 2-list, S3-FIFO, bcache cutoff), writes, queues, wear, reboot; designs v2, v3, v3.1, v3.2 |
| `exp3.py`, `runall.sh` | Round 3: experiment runner (`python3 exp3.py main_real`, `main_syn`, `ablation`, `sensitivity`, `sizes`, `regions`, `reboot`, `v31`, `v32`, `v32tw`) |
| `modelcheck2.py` | Round 3: two writers, reader, delete and dirty flush during a move, crash at every point |
| `headroom.py`, `headroom_split.py` | Hindsight bounds: how much room any design could have |
| `paths.py` | Where data and results live (relative to the project; overridable) |

Requirements: Python 3.9+ and `zstandard` (installed by `setup_data.sh`, which also downloads the traces).

## 4 Language ports
The simulator core (`SPEC.md`) in Python, C, Rust, Go, Java and JavaScript. All six give identical results. `build_ports.sh` builds them (skipping missing compilers) and creates the binary trace; `bench.py` runs them all and checks they agree.

## 5 Language workloads
strace logs (gzip) of real programs in each language, the converted traces (`traces/`), `convert.py`, `run_lang.py` to run the designs on them, `record_workloads.sh` documenting how the logs were recorded, plus `trace_summaries.json` and `lang_results_nommap.json`.

## 3 Results
- `out_*.json`: round 1. `out2_*.json`: round 2. `out3_*.json`: round 3, with v3.2 in `out3_v32.json` and `out3_v32tw.json`.
- `modelcheck2_results.txt`: the naive protocol fails all four scenarios; the v3.2 protocol passes all four.
- `*.log`: console output of the round-3 runs.
- `reruns/`: created when you rerun experiments; originals are never overwritten.

All results are from simulation, not real hardware.
