# Running the code

Everything runs from this folder, wherever it is. Paths are found relative to the project, so you can run commands from any directory. Folder names contain spaces, so keep the quotes.

## 1. One-time setup

```bash
./setup_data.sh
```

This downloads the real traces (CloudPhysics VM trace and Twitter cluster 52, about 70 MB) from the libCacheSim repository into `data/libCacheSim/`, and installs the one Python package needed (`zstandard`). It needs Python 3.9 or newer and git.

To use traces you already have, set `LIBCACHESIM_DATA` to the folder holding `cloudPhysicsIO.csv` and `twitter_cluster52_10m.csv.zst`.

## 2. Quick check (5–10 minutes)

```bash
./smoke_test.sh
```

It runs the crash test, both model checks, one simulator experiment, the language ports and one language workload, then prints how many steps passed. A fresh copy passed all 7 steps, and the reruns matched the original numbers exactly.

## 3. Reproducing results

New results go to `3 Results/reruns/`. The original results in `3 Results/` are never overwritten. Set `RESULTS_DIR` to send reruns somewhere else.

| What | Command | Time (Python) |
| --- | --- | --- |
| Round 1: synthetic tests | `python3 "2 Simulator code/run.py" isolation` (also `shift`, `pingpong`, `floors`) | minutes each |
| Round 1: crash test | `python3 "2 Simulator code/crash.py"` | seconds |
| Round 2: real traces, v2 | `python3 "2 Simulator code/real.py" cloudphysics` (also `twitter 10000000`, `synthetic`) | minutes to about 15 min |
| Model checks | `python3 "2 Simulator code/modelcheck.py"`, `python3 "2 Simulator code/modelcheck2.py"` | seconds to minutes |
| Round 3: fair baselines, v3.x | `python3 "2 Simulator code/exp3.py" main_real` (also `main_syn`, `ablation`, `sensitivity`, `sizes`, `regions`, `reboot`, `v31`, `v32`, `v32tw`) | 5–20 min each |
| All of round 3 | `"2 Simulator code/runall.sh"` | about 1 hour |
| Go/no-go and v4 | `python3 "2 Simulator code/exp3.py" gate`, `... v4` | 10–30 min |
| Headroom (hindsight bounds) | `python3 "2 Simulator code/headroom.py" langs`, `... spec:0` (VM), `spec:1` (Twitter, slow), `spec:2`–`spec:4` (synthetic) | minutes; Twitter about 30 min |
| Headroom split | `python3 "2 Simulator code/headroom_split.py"` | about 10 min |

Every experiment runs on 2 CPU cores where it can.

## 4. Language ports

```bash
"4 Language ports/build_ports.sh"            # builds C, Rust, Go, Java; skips any missing compiler; writes cp.bin
python3 "4 Language ports/bench.py" cp.bin   # runs every built port, checks they agree, times them
"4 Language ports/build_ports.sh" --twitter  # also writes tw.bin (10 M requests); then: bench.py cp.bin tw.bin
```

Compilers needed: a C compiler, Rust (cargo), Go, a JDK (javac) and Node.js. Each is optional; missing ones are skipped. The exact rules every port follows are in `4 Language ports/SPEC.md`.

## 5. Language workloads

The converted traces are included (`5 Language workloads/traces/*_nommap.pkl`), so the results can be reproduced exactly:

```bash
python3 "5 Language workloads/run_lang.py" _nommap            # all six workloads
python3 "5 Language workloads/run_lang.py" _nommap c_git      # just one
```

`record_workloads.sh` documents how the raw strace logs were recorded (Linux only). `convert.py` turns the logs (`.strace` or `.strace.gz`) into traces. Converting on another machine can give slightly different file sizes, because it looks up sizes on the machine where the files exist.

## Limits

All results come from simulation in Python, not real hardware.
