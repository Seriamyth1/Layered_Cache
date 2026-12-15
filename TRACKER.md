# Task tracker

Last updated: 2026-12-14 · Status: Done / Open / In progress / Blocked / Decision needed
Details for open tasks are in `ROADMAP.md`. History is in `CHANGELOG.md`.

## Open

**Next decision (user):** stop and keep as a portfolio project, write up the negative result, or pivot (see ROADMAP, "After the gate"). v4 confirmed the layered part adds only ±2–3%.

| ID | Task | Area | Priority | Status | Depends on | Done when |
| --- | --- | --- | --- | --- | --- | --- |
| A0 | Go/no-go gate: v3.2 vs combined baseline (S3-FIFO + cutoff + CacheSack-style + pins) | Value check | Highest | **Done: NO-GO** | – | Baseline with pins from first 20% was 27–65% faster; see CHANGELOG |
| G1 | Redraw architecture diagram for v3.2 | Docs | High | **Done** (as P2) | – | – |
| C1 | Diagnose the hot-file isolation gap (14 vs 11 µs) | Isolation | High | On hold (gate failed) | – | Cause identified from logs |
| C2 | Try isolation fixes one at a time | Isolation | High | On hold (gate failed) | C1 | – |
| C3 | Rerun synthetic (5 seeds) + VM trace | Isolation | High | On hold (gate failed) | C2 | ≤ 11 µs, nothing else worse by more than 2% |
| D1 | Cap ghost lists by bytes | Memory | High | On hold (gate failed) | – | – |
| D2 | Ghost entries as 4-byte fingerprints / counting Bloom filter | Memory | Medium | On hold (gate failed) | D1 | – |
| D3 | Measure memory and hit rates | Memory | Medium | On hold (gate failed) | D2 | Metadata ≤ 10% of RAM cache, no hit-rate loss |
| A1 | (Optional now) Get a file-level trace (fs_usage on Mac, strace/eBPF on Linux, or SNIA) + converter | Real proof | High | Open | – | ≥ 1 day converted, simulated, logged |
| A2 | Faster simulator (C port or libCacheSim plugin) | Real proof | High | **Partly done** | – | Core (S3-FIFO + cutoff + learned pins) ported to C/Rust/Go/Java/JS, results identical; full v3.2/v4 policies not ported |
| B1 | Decide whether beating S3-FIFO on tiny objects is in scope | Tiny objects | Medium | On hold (gate failed) | – | Decision recorded in CHANGELOG |
| B2 | Group small files (by directory or creation time) | Tiny objects | Medium | On hold (gate failed) | B1 | – |
| B3 | S3-FIFO-style admission inside each class | Tiny objects | Medium | On hold (gate failed) | B1 | – |
| B4 | Test on Twitter windows, A1 small files, mail-server synthetic | Tiny objects | Medium | On hold (gate failed) | A1, B2, B3 | Ties or beats S3-FIFO in every window |
| A3 | FUSE prototype on Linux (SSD + HDD) | Real proof | High | On hold (gate failed) | A1 | Passes kill -9 and power-off crash tests |
| F1–F10 | Build and test the design rules (see ROADMAP F table) | Prototype | Medium | On hold (gate failed) | A3 | Each rule's test passes |
| A4 | Benchmarks vs ext4, bcache, lvmcache, bcachefs (fio, filebench, A1 replay) | Real proof | High | On hold (gate failed) | A3 | Full metric set recorded |
| A5 | Check simulator against hardware | Real proof | High | On hold (gate failed) | A4 | Within 20%, or gaps explained |
| E1 | SSD model: garbage collection, write amplification, wear | Sim realism | Low | On hold (gate failed) | A5 | – |
| E2 | HDD model: seek distance, rotation, readahead | Sim realism | Low | On hold (gate failed) | A5 | – |
| E3 | Multi-user workloads + quota abuse test | Sim realism | Low | On hold (gate failed) | – | – |
| E4 | fsync semantics | Sim realism | Low | On hold (gate failed) | – | – |
| L1 | (Optional) Record language workloads on the user's Mac with fs_usage, longer runs, repeated | Languages | Low | Open | – | Same table with Mac traces and 3+ runs each |
| H1 | Twitter headroom result | Value check | Low | **Done** | – | 1,112 vs 951 µs (about 15% room); in OPTIONS.md |
| D1 | (Optional) Prior-art check for predictive placement / prefetch (the one real lead) | New lead | Medium | Open | – | Decide if anything is new vs Windows Prefetch, Linux preload, learned prefetchers |
| D2 | (Optional) Repeat-workload pinning test (pin last run's files for builds/tests) | New lead | Low | Open | – | Simulated on the cargo/go/tsc traces run twice |
| P1 | Case study (portfolio), framed with course concepts | Portfolio | High | **Done** | – | Online + `0 Case study/` (Word, PDF); about 5 pages |
| P2 | Redraw architecture diagram for v3.2 | Portfolio | High | **Done** | – | Design doc + `1 Design doc/Architecture diagram.png` |
| P3 | Make code run from the folder | Portfolio | High | **Done** | – | Fresh copy: smoke test 7/7, reruns match originals exactly |
| P4 | Publish on GitHub | Portfolio | Medium | **Done** (push the link fixes; confirm repo is public) | P1–P3 | https://github.com/Seriamyth1/Layered_Cache |
| G2 | Update TRACKER + CHANGELOG every session; date-named results | Docs | Ongoing | Open | – | – |
| G3 | Re-export the online doc into `1 Design doc/` after changes | Docs | Ongoing | Open | – | – |

## Done (2026-12-14)

| ID | Task | Result |
| --- | --- | --- |
| R0 | Idea: interleaved cache/memory layers, inodes assign sections | Design v1 written up |
| R1 | Prior-art check | Closest is bcachefs (per-inode targets); new part is one class across every layer + floors/ceilings + learned classes |
| R2 | Synthetic simulation round 1 | Isolation, crash-safe migration order; found normal-file slowdown and class bouncing |
| R3 | Fixes round 1 | Looser ceilings; damped classifier cut migration 84% |
| R4 | Design v2 + real traces (CloudPhysics, Twitter) | Cost-benefit moves; decoupled cache class; version check alone shown unsafe |
| R5 | Gap review (9 big + ~20 small issues) | Listed in chat; all addressed in R6 or moved to this tracker |
| R6 | Simulator v3: fair baselines, writes, queues, wear, memory, reboot, SSD-only exposure | Isolation win shown to come from weak baseline |
| R7 | Extended model check (2 writers, reader, delete, dirty flush) | Naive fails all 4; v3.2 protocol passes all 4 |
| R8 | Design v3 → v3.1 → v3.2 | v3.2: VM −8% latency, −86% SSD writes; synthetic −27–29% HDD time; Twitter matches S3-FIFO |
| R9 | Robustness: 5 seeds, 4 Twitter windows, 3 cache sizes, 3 stand-in file sizes, ablation, sensitivity | v3.2 held up on all data not used for tuning |
| R10 | Design doc updated to v3.2 | Online doc + Word/Markdown copies |
| R11 | Saved everything to Desktop; moved to `Desktop/practice/` by user | – |
| R12 | Roadmap, tracker, changelog | This file |
| R13 | Reality check | Found missed prior art (Google CacheSack); added go/no-go gate A0 |
| R14 | Go/no-go gate run | NO-GO: combined baseline with early SSD pinning beats v3.2 by 27–65% |
| R15 | v4: learned pins + cost-aware layered RAM, vs fair baselines | Layered RAM effect ±2–3% (noise); learned pinning (known technique) is what wins; no-go confirmed |
| R16 | Fairness fix: delayed pins replace time-zero pins | Earlier "first 20%" baseline used knowledge of that 20% in advance |
| R17 | Simulator core ported to C, Rust, Go, Java, JavaScript | All 6 identical on both real traces; C/Rust 17–20× faster than Python |
| R23 | Published on GitHub; private Claude links replaced with repo paths | Repo self-contained |
| R22 | Diagram redrawn (P2); code portable with setup, smoke test and RUNNING.md (P3) | Verified from a fresh copy |
| R21 | Case study written | Online doc + Word/PDF; one table error caught and fixed |
| R20 | Headroom test (hindsight bounds) + options register | 15–60% headroom, mostly from placement prediction, not layering; OPTIONS.md lists every idea and verdict |
| R19 | Course folder reviewed for the case study | Memory model, Little's Law, roofline/model-validation framing adopted; final paper left untouched |
| R18 | Real program workloads in 6 languages (strace) | Language doesn't change the verdict; no design wins consistently; mmap dominates runtime I/O |
