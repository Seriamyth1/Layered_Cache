# Changelog

Newest first. Each entry records what changed, what was found, and any decisions or corrections.

## 2026-12-14

### Published on GitHub (P4)
- Pushed with GitHub Desktop to https://github.com/Seriamyth1/Layered_Cache (repo folder `LayeredCach/`).
- **Made the repo self-contained:** the README and changelog no longer link to private Claude docs, and the case study's design-doc link points to this repository. The case study PDF and Word files were re-exported.
- The `.gitignore` (created one folder above the repo) was moved into the repo.
- **To do in GitHub Desktop:** commit and push these changes. Optionally stop tracking `.DS_Store`.
- **Visibility unconfirmed:** the repo page wasn't publicly reachable when checked right after the push. If it's private, change it on GitHub under Settings → General → Danger Zone → Change visibility.

### Diagram redrawn and code made portable (P2, P3)
- **P2:** the architecture diagram in the design doc was redrawn for v3.2: heat tracker, cache class (memory only), tier mover (cost-benefit, HDD shadow), the four layers with v3.2's rules, and the small-file fallback. Caption and lead sentence updated; `1 Design doc/Architecture diagram.png` replaced; doc re-exported.
- **P3:** all 13 hard-coded paths removed. New `2 Simulator code/paths.py` finds data and results relative to the project folder (overridable with `LIBCACHESIM_DATA` and `RESULTS_DIR`). Added:
  - `setup_data.sh`: downloads the traces, installs `zstandard`
  - `smoke_test.sh`: 7 checks
  - `requirements.txt`
  - `RUNNING.md`: the command for every experiment
  - `4 Language ports/build_ports.sh`: builds whatever compilers exist
  - `5 Language workloads/record_workloads.sh`: how the logs were recorded
  - the converted language traces (8 MB), so results reproduce exactly
- `bench.py` and `run_lang.py` now run from any directory, skip ports that aren't built, and write reruns to `3 Results/reruns/`.
- **Verified on a fresh copy** in a path with spaces, run from another directory: setup downloaded the traces; the smoke test passed 7 of 7; reruns matched the originals exactly (S3-FIFO 1,123.7 µs and v3.2 1,032.5 µs on the VM trace; git workload identical; all six ports agree).
- **Problem caught by the test:** the language-workload rerun first overwrote the shipped results file. It now writes to `3 Results/reruns/`.

### Case study written (P1)
- Case study: Word and PDF in `0 Case study/` (written as a Claude doc, exported). Sections: summary, the idea, how it was tested, results, mistakes caught, where the headroom is, lessons tied to course concepts, files and sources. It runs about 5 pages because of the tables.
- **Correction while writing:** two S3-FIFO cells in the results table first held v3.2's numbers. Fixed to the real values (1,747 µs and 1,473 µs, 5-seed means), which also showed v3.2 beat S3-FIFO on synthetic data.
- **Twitter headroom run finished (H1):** best practical 1,112 µs (v4) vs hindsight reference 951 µs, so about 15% room. Added to OPTIONS.md and `3 Results/out_headroom.json`.
- The case study is written as a portfolio piece. If used for coursework, it must be rewritten in the student's own words (course policy).

### Headroom test and options register
- **Question:** is the project done, or is there room to improve? Answered with a roofline-style bound (idea from course lecture 03): compare the best practical design with hindsight references at the same cache sizes. No queueing; RAM 0.5 µs, SSD 100 µs, HDD 6 ms random / 50 µs sequential.
- **Bug found and fixed:** the first bound was block-level Belady only. On the VM trace it came out worse than a real design, because real designs place whole files on SSD and so avoid HDD first-touches (a prefetch effect). Fixed by adding hindsight file placement and an all-on-SSD reference. The combined two-level reference is still not a proven optimum (placement alone beat it on the VM trace), so the best of three hindsight variants is used.
- **Result:** about 15–60% latency headroom on most workloads at the same cache sizes (VM trace 143 → 105 µs; git 99 → 39; cargo 95 → 53; Java 886 → 718; JS 1,173 → 928; Python 557 → 435; synthetic 416 → 266 and 491 → 328).
- **Split:** most of it comes from hindsight *placement* (knowing which files will be needed), not hindsight eviction. Go and flat popularity are the exceptions.
- **Conclusion:** the layered / inode-class structure isn't the missing piece; prediction is. The real leads are predictive placement/prefetch (crowded prior art: Windows Prefetch/SuperFetch, Linux preload, learned prefetchers) and repeat-workload pinning. Adding capacity gives the largest gain of all.
- **Added `OPTIONS.md`:** every improvement idea with evidence and verdict (A dead ends, B worked but not new, C capped by the headroom test, D where the room is, E confirmation only).
- Twitter headroom run still in progress (slow learned-pinning ranking over about 900,000 objects).

### Course folder review (CSCI 4110 HPC) for the case study
- Reviewed: syllabus, lectures 02 (memory hierarchies), 03 (roofline), 05/06a (sources of parallelism), chapter 7 summary, HPC review guide, lab READMEs, GitHub notes, final paper assignment.
- **Useful for the case study:**
  - Lecture 02's two-level memory model (time = f·t_f + m·t_m, computational intensity q), used to explain the simulator's latency math.
  - Little's Law (lecture 02), which explains the queueing blow-ups on bursty traces.
  - "Order of magnitude between layers" (lecture 02), which matches the finding that a layer only helps if it's about 10× faster than the next.
  - Performance-model validation and simplifying assumptions (lectures 02/03), as the structure for the limitations section.
  - Compulsory/capacity/conflict miss types (review guide).
  - "Tune the efficient serial version before parallelizing" (review guide), which parallels "tune the simple baseline first".
  - Discrete-event simulation (lecture 06a), which is what the simulator is.
  - The Git workflow and .gitignore advice (GitHub notes, review guide) for publishing.
- **Not used:** the final paper (separate topic, UPC++; it must be the student's own work, so it was read only to check for overlap); chapter 7 (hardware evolution, GPUs); the intro deck (300 MB, not opened).

### Different programming languages (2026-12-14)

**A. Simulator core ported to 5 languages.** `4 Language ports/SPEC.md` defines an exact integer core: S3-FIFO RAM and SSD caches, bcache's 4 MiB cutoff, write-back of dirty blocks, and learned SSD pinning. The Python reference was ported to C, Rust, Go, Java and JavaScript (Node).
- **Correctness:** all six gave identical output on the CloudPhysics VM trace (1.14 M accesses) and the full Twitter trace (10 M requests).
- **Speed and memory** (median of 3 runs; Python 1 run on Twitter):

| Language | VM trace | Twitter 10 M | Speed-up vs Python (Twitter) | Peak memory (Twitter) | Lines of code |
| --- | --- | --- | --- | --- | --- |
| C | 0.18 s | 2.3 s | 20× | 167 MB | 163 (own hash map and queues) |
| Rust | 0.25 s | 2.7 s | 17× | 145 MB | 131 |
| Java | 0.77 s | 6.2 s | 7.5× | 2,861 MB (heap allowed to grow to 5 GB) | 125 |
| Go | 0.39 s | 7.5 s | 6.2× | 310 MB | 294 (gofmt style) |
| JavaScript | 1.04 s | 7.7 s | 6.0× | 342 MB | 119 |
| Python | 3.05 s | 46.7 s | 1× | 246 MB | 132 |

- **Caveats:** these are straightforward ports, not tuned; Go and Java allocate an object per cache entry.
- **Tracker A2 (faster simulator) is partly done:** the core runs 100 M accesses in about 25–30 s in C or Rust. The full v3.2/v4 policies are not ported.

**B. Workloads from real programs in each language.** File I/O was recorded with strace in the Linux workspace:
- C: git log/grep/status/gc on the libCacheSim repo
- Rust: cargo build of a crate with regex/serde/serde_json
- Go: go build of a net/http program with a fresh build cache
- Java: javac plus a Java file indexer (SHA-256 of about 2,100 files, two passes)
- JavaScript: tsc compiling 300 generated TypeScript files, plus node reading the output
- Python: pip install of requests/rich/pyyaml from wheels, compileall, and CSV→JSON processing

The logs were converted to block traces (`5 Language workloads/convert.py`).
- **Finding: memory-mapped reads dominate** 46–99.5% of block accesses, mostly runtimes loading their own libraries (Rust 99.5%, Python 88%, git 79%, Java 78%, Go 67%, Node 46%). strace can't see which mapped pages are actually touched, so the main comparison uses explicit read/write calls only.
- **The workloads are mostly read-once:** reuse 1.0–3.2 accesses per block, 3–21 s long. Write share differs a lot by tool: Rust build 84%, Python pip 41%, Go build 40%, git 36%, Node 8%, Java 0.3%. Small-file share (accesses to files under 64 KiB): Python 52%, Java 40%, JS 34%, Go 17%, Rust 8%, git 5%.
- **Design results (mean latency):** no design wins consistently.

| Workload | LRU | S3-FIFO + cutoff | v3.2 | Learned pins | v4 (layered RAM) |
| --- | --- | --- | --- | --- | --- |
| C (git) | 28,968 µs | 28,913 | 28,913 | 28,940 | 28,925 |
| Rust (cargo) | 773 | 725 | 730 | **718** | 720 |
| Go (go build) | 645 | **632** | 634 | 641 | 682 |
| Java | 5,185 | **4,702** | **4,702** | 5,091 | 5,198 |
| JavaScript | 20,287 | 20,261 | 20,261 | **18,784** | **18,784** |
| Python | 5,222 | 7,035 | 7,038 | 6,817 | **5,197** |

  - The layered v4 is best on 2 workloads and worst on 2.
  - Results are dominated by first-time misses and queueing in short bursts, so differences mostly reflect the workload's shape, not the language.
- **Conclusion:** the programming language matters for how fast the simulator runs (C/Rust about 20× faster than Python), not for whether the design works. Language runtimes do shape I/O (mmap-heavy loading, write-heavy builds, many small files in Python/Java/JS), but none of the designs gains a consistent edge from that. The no-go stands.
- **Limits:** traces recorded in the Linux workspace, not on the user's Mac; one short run per tool; workloads chosen by me; the OS page cache is ignored; mmap'd data is excluded from the main comparison.

### Attempt to beat existing techniques (v4): the layered part adds nothing meaningful
- **Question:** does the layered idea (one class steering every layer) add value on top of the best existing setup?
- **Fair baselines built:**
  - *Learned pins:* the combined baseline (S3-FIFO + bcache cutoff + CacheSack-style admission), learning online which files to pin to the SSD. No hindsight, real move costs, HDD shadow copies.
  - *Delayed pins:* pins chosen from the first 20% of the trace but applied only after that point, with the move cost charged. This replaces the earlier "pins from first 20%" run, which applied them at time zero and so used knowledge of the first 20% in advance.
- **Layered piece tested (v4):** learned pins + a RAM cache split by what a miss would cost (next copy on SSD ≈ 100 µs vs only on HDD ≈ 6 ms), with the split adapting to cost-weighted ghost hits.
- **Bug found and fixed:** learned pinning first used a heat score that halved every epoch, so it chased short-term heat (1,076 µs on the VM trace). With a no-decay pin score it reached 919 µs (sweep: decay 0.8 → 1,076; 0.95 → 1,076; 0.99 → 985; 1.0 → 919).
- **Results (mean latency, one seed or window each):**

| Workload | v3.2 | Delayed pins | Learned pins | v4 (learned + layered RAM) | Layered RAM effect |
| --- | --- | --- | --- | --- | --- |
| VM trace | 1,033 µs | 844 µs | 919 µs | 898 µs | −2.3% |
| Twitter window 1 | 2,194 µs | 2,020 µs | 1,867 µs | 1,829 µs | −2.1% |
| Synthetic isolation | 1,310 µs | 1,128 µs | 1,030 µs | 1,048 µs | +1.7% |
| Synthetic shift | 1,037 µs | 1,020 µs | 902 µs | 928 µs | +2.9% |
| Synthetic flat | 5,223 µs | 5,279 µs | 5,174 µs | 5,171 µs | 0% |

- **Conclusions:**
  - The cross-layer (layered) part changes results by about ±2–3%: slightly better on the two real traces, slightly worse on synthetic. That's within noise for single runs, and not meaningful.
  - Everything that beats the existing combination comes from ordinary tiering done well: fill the SSD tier, remember long-term heat, keep shadow copies. That's known (Ziggurat/bcachefs-style), not new.
  - Every fair baseline beats v3.2.
- **Decision:** confirms the no-go. The layered interleaving idea doesn't outperform existing techniques. Recommend stopping, writing it up as a negative result, or pivoting.

### Go/no-go gate (A0): result is NO-GO
- **Test:** v3.2 vs the strongest combination of existing techniques, in three versions. All use S3-FIFO caches, bcache's 4 MiB cutoff, and a simplified CacheSack-style admission controller (categories = file size × read/write; each category picks never / second miss / miss / on write from measured reuse). They differ in SSD pinning (bcachefs-style per-inode targets): (a) none, (b) pin what was hot in the first 20% of the trace, (c) hindsight pins from the whole trace (upper bound only).
- **Traces:** CloudPhysics VM, 4 Twitter windows, synthetic isolation/shift/flat × 5 seeds. No real file-level trace yet (A1), but the margin is too large for that to change the answer.

| Workload | v3.2 mean latency | Combined + pins from first 20% | Difference |
| --- | --- | --- | --- |
| VM trace | 1,033 µs | 752 µs | baseline 27% faster |
| Twitter (4 windows) | 2,194 µs | 1,410 µs | baseline 36% faster |
| Synthetic isolation | 1,310 µs | 453 µs | baseline 65% faster |
| Synthetic shift (hot set changes after the pinning window) | 1,037 µs | 499 µs | baseline 52% faster |
| Synthetic flat | 5,223 µs | 5,112 µs | baseline 2% faster |

- **Fairness check:** the simulator placed pinned files for free. The one-time cost of moving them is 3.9 s of HDD time (VM), 91 s (Twitter window 1), 4–6 s (synthetic), against savings of 200–1,000+ s. The result holds.
- **Without pinning,** the combined baseline is about equal to S3-FIFO and v3.2 is better than both. So v3.2 beats the caching techniques, but not the simple step of filling the SSD tier with yesterday's hot files.
- **Why v3.2 loses:** its cost-benefit mover is too cautious (3× margin, 4-epoch minimum stay, 10% HDD-time budget), so the SSD tier stays mostly empty. Filling an empty fast tier early costs almost nothing and pays off immediately.
- **Where v3.2 is still better:** data held only on the SSD (12 MB vs 111 MB on the VM trace, thanks to shadow copies). Shadow copies are not new and could be added to the baseline.
- **Decision:** stop the current design. Nothing new in it beats the existing techniques combined. Prototype work (A3–A5, F) is on hold. Options recorded in ROADMAP: stop and keep as a portfolio project, or pivot (e.g. CXL memory tiering).

### Reality check and missed prior art
- **Missed prior art found:** Google's CacheSack (USENIX ATC 2022; ACM Transactions on Storage 2023), the admission algorithm for Colossus Flash Cache, in production. It splits cache traffic into categories and picks an admission policy per category (admit on write, on miss, on second miss, or never) by solving a cost-minimizing knapsack over disk I/O and flash footprint. That covers the "per-class SSD cache with cost- and wear-aware admission" part of this design, already deployed at scale.
- **Assessment:** most of v3.2's measured gains come from known techniques (second-miss admission, stream bypass, scan-resistant eviction, cost-based tiering). The only untested part is one inode class coordinating the RAM page cache with the storage tiers, and its measured benefit alone is small.
- **Decision:** add a go/no-go gate (A0) before building anything. The design must beat a combined baseline (S3-FIFO + bcache cutoff + CacheSack-style per-category admission + bcachefs-style per-inode targets) by 10% or more on a real file-level trace, or the project stops or pivots.

### Project tracking set up
- Added `ROADMAP.md` (breakdown of the open items), `TRACKER.md` (all tasks with IDs and status) and this changelog.
- Project folder moved by the user to `~/Desktop/practice/Inode-class caching project/`.

### Saved to Desktop
- Design doc exported as Word and Markdown, plus the architecture diagram; all simulator code; all result files and logs; README.

### Design v3.2 (current)
- **v3.1:** S3-FIFO eviction inside each class; files under 64 KiB never moved between tiers; migration limited to 10% of HDD time; heat table capped at 2% of RAM cache; two epochs of evidence before a move; heat decay 0.75, margin 3× (from the sensitivity sweep).
- **v3.2:** inclusive caches by default; hot files admitted to the SSD cache on first miss; small-file fallback to plain S3-FIFO when over 80% of files are under 64 KiB, decided at startup from file sizes.
- **Results vs S3-FIFO + bcache cutoff:**
  - VM trace: 1,033 vs 1,124 µs mean; 0.57 vs 4.22 GB written to SSD.
  - Synthetic: normal files −45%; new hot set 32 vs 156 µs; HDD time −27–29%.
  - Twitter: identical (fallback).
  - Isolation: 14 vs 11 µs (slightly worse).
- **Decision:** keep the fallback for tiny-object workloads for now. Whether to try to beat S3-FIFO there is open (tracker B1).

### Simulator v3 and fair baselines
- Added a Linux-style active/inactive page cache, bcache's 4 MiB sequential cutoff, and S3-FIFO as baselines.
- Added write-back caching (30 s dirty expiry), device queues (HDD seek vs sequential, SSD 8 channels), migration that takes real device time and aborts on a write, SSD bytes written, memory overhead, reboot, and data held only on the SSD.
- **Correction:** the earlier "583 → 3.8 µs" isolation win came from a weak LRU baseline. Against S3-FIFO + cutoff, isolation is about equal.
- **Simulator issues found and fixed:**
  - The CloudPhysics timestamps are whole seconds and one burst holds 25% of the accesses. Requests are now spread evenly within each second, and load is set so the baseline's busiest 1% runs the HDD at 80%.
  - The first patch to the load calibration had a quoting error and didn't apply. It was redone by hand.
  - The first small-file fallback swapped in empty caches mid-run. It now decides at startup.
- **Ablation:** exclusive caching made things slightly worse (removed). Second-miss admission saved 97% of SSD writes on the VM trace but cost 16% on Twitter (kept only for normal-class files).

### Extended model check
- Covers two writers, a reader, a delete, and a dirty cache flush, each during a move, with a crash at every point.
- The naive protocol fails all four. The fix: per-block lock with version and deletion check; free the old copy only after in-flight readers finish; flushes take the same lock. It passes all four.
- **Model bug found and fixed:** the first delete model never freed blocks, so it passed too easily.

### Gap review
- Listed 9 major gaps (weak baseline, writes, SSD failure, wear, queueing, memory, file-system edge cases, permissions, reboot) and about 20 smaller issues. All were either addressed in simulator v3 / design v3.2 or moved to the tracker.

### Design v2 and real traces
- Real traces from the libCacheSim repo: CloudPhysics (VM block I/O, 1.14 M accesses) and Twitter cache cluster 52 (10 M requests). The SNIA and Google trace sites were not reachable from the workspace.
- v2: adaptive shares through ghost lists; cost-benefit tier moves; cache class separate from tier; stream detection.
- **Finding:** plain heat tiering moved about 2.8 M blocks on real traces and multiplied disk work 2.5–3.7×. v2 avoided that.
- **Finding:** a version number alone doesn't stop lost writes (62 of 251 paths failed). With a per-block lock, all 401 states were safe.
- **Bug found and fixed:** the first v2 had no protected class for hot files the caches already served, so isolation dropped from 12.6 to 91 µs. Fixed by separating cache class from tier.

### Simulation round 1 (synthetic)
- Isolation looked strong against LRU, which was later corrected.
- Crash test: copy → journal → swap → free is safe at every crash point; the two simpler orders each lose data at one point.
- **Problems found:** 60% ceilings slowed normal files 15% (raised to 90–95%). Learned classes bounced files between tiers (+38% disk work); damping cut migration 84%.
- **Bug found and fixed:** migration accounting compared tiers after updating them, so no moves were counted at first.
- **Bug found and fixed:** the damped classifier's residency timer started at 99, so it never ran at first.

### Idea and prior art
- **Idea:** interleaved cache/memory layers, with inodes assigning each file's section.
- **Prior art:** bcachefs (per-inode targets), Intel's Differentiated Storage Services, Ziggurat, Strata, Mux, Orthus, ZFS allocation classes, Linux memory cgroups.
- **New part:** one class controlling every layer including the RAM cache, guaranteed floors and ceilings per class, and classes learned automatically.
