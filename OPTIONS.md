# Improvement options register

Last updated: 2026-12-14. Purpose: list every way this project could be improved, what was tried, what the evidence says, and what's left. Anyone picking this up shouldn't re-run dead ends. Details for each tried item are in `CHANGELOG.md`.

## The bottom line

**Is there room left?** Yes, but not where this design looks. A headroom test compared the best practical setup with hindsight references (designs that know the future) at the same cache sizes. Same cost model as the simulator, no queueing: RAM 0.5 µs, SSD 100 µs, HDD 6 ms random or 50 µs sequential.

| Workload | Best practical | Hindsight eviction only (Belady) | Hindsight file placement only (+ S3-FIFO) | Both | All on SSD, unlimited RAM |
| --- | --- | --- | --- | --- | --- |
| VM trace (CloudPhysics) | 143 µs | 201 | **105** | 147 | 6 |
| Synthetic isolation | 416 | 392 | 366 | **266** | 22 |
| Synthetic shift | 491 | 442 | 432 | **328** | 21 |
| Synthetic flat | 5,162 | **4,313** | 5,069 | 4,432 | 11 |
| C (git) | 99 | 94 | 40 | **39** | 62 |
| Rust (cargo build) | 95 | 91 | 53 | **53** | 11 |
| Go (go build) | 209 | 182 | 208 | **178** | 7 |
| Java (indexer) | 886 | 906 | 740 | **718** | 47 |
| JavaScript (tsc) | 1,173 | 1,093 | 1,010 | **928** | 65 |
| Python (pip) | 557 | 517 | 489 | **435** | 33 |
| Twitter window 1 | 1,112 | 951 (combined reference only) | – | – | 15 |

Notes:
- The hindsight references are strong, not proven optimal. On the VM trace, placement alone beat the combined reference, so take the best of the three as the reference. "All on SSD" isn't a lower bound when sequential HDD reads (50 µs) beat the SSD (100 µs), as with git.
- "Best practical" is the best of LRU, S3-FIFO + cutoff, v3.2, learned pins and v4 on that trace.
- Twitter was run with the combined reference only (no split), so its placement and eviction columns are blank.

**What this means:**
1. **About 15–60% of latency is left on most workloads at the same cache sizes**, and much more with more fast storage.
2. **Most of it comes from knowing which files will be needed (placement)**, not from smarter eviction or cache structure. Only Go and flat popularity gain more from hindsight eviction.
3. **The layered / inode-class structure isn't the missing piece.** Every layering variant (v1–v4) lands within a few percent of plain baselines. **Prediction** is the missing piece: knowing which files will be used before they're asked for.
4. **The cheapest real gain is hardware:** more RAM or more SSD moves everything toward the "all on SSD" column.

## A. Tried: dead ends (don't repeat)

| # | Idea | Result | Verdict |
| --- | --- | --- | --- |
| A1 | Fixed per-class sections in RAM/SSD cache (v1) | Normal files 15% slower; isolation matched by plain S3-FIFO | Dead end |
| A2 | Adaptive class shares via ghost lists (v2/v3) | No gain over S3-FIFO; metadata 14% vs 8% of RAM | Dead end |
| A3 | Top-k heat tiering (move hottest files each epoch) | 2.5–3.7× more disk work on real traces | Dead end |
| A4 | Cautious cost-benefit mover (v3.2) | Leaves SSD tier mostly empty; loses 27–65% to simple pinning | Dead end |
| A5 | Exclusive caching (block in only one cache) | Slightly worse | Dead end |
| A6 | Second-miss SSD admission for everything | −97% SSD writes on VM trace, but −16% speed on Twitter | Only per category (CacheSack already does this) |
| A7 | Cost-aware layered RAM (v4) | ±2–3%, i.e. noise | Dead end |
| A8 | Per-file classes for tiny objects | Lost to one global S3-FIFO | Use fallback |
| A9 | Interleaved cache/main/cache/main with inode classes (the original idea) | Every form above; never beats existing techniques combined | **Closed** |

## B. Tried: worked, but not new

| # | Idea | Result | Note |
| --- | --- | --- | --- |
| B1 | Fill the SSD tier early with long-term hot files (learned pins, no heat decay) | Beat v3.2 everywhere | Ordinary tiering done well (bcachefs/Ziggurat-style) |
| B2 | HDD shadow copy on promotion | Data held only on SSD: 42 MB → 1.5 MB; free demotion | Known safety technique |
| B3 | Save heat across reboot | 910 µs vs 2,544 µs after restart (synthetic) | Known idea |
| B4 | Per-block lock + version check + deferred free for moves | Model-checked safe in all 4 scenarios | Standard concurrency practice |
| B5 | Rewrite core in C/Rust | 17–20× faster simulator | Speed only; same results |

## C. Not tried: covered by the headroom test

These change only eviction, admission or cache structure at the same sizes. The "hindsight eviction only" column caps their total gain. That's usually smaller than what placement prediction offers, and no online policy gets close to hindsight.

| # | Idea | Expected value | Verdict |
| --- | --- | --- | --- |
| C1 | ML-learned eviction (e.g. LRB, Glider-style) | At most the eviction column; known research area | Skip unless eviction headroom on your workload is >15% |
| C2 | Better admission (CacheSack-style knapsack) | Mostly SSD wear and cost, small latency | Use CacheSack itself |
| C3 | More class / partition variants | Covered by A1, A2, A7 | Skip |
| C4 | Cache-oblivious / blocked layouts (course lecture 03) | For compute kernels, not file caching | Skip |

## D. Not tried: where the remaining room actually is

| # | Idea | Why it might help | Prior art to check first | Cost | Verdict |
| --- | --- | --- | --- | --- | --- |
| D1 | **Predictive placement / prefetch**: learn which files a program or job will read (from earlier runs) and stage them on SSD or in RAM beforehand | Placement is where most of the hindsight gain is (git 99 → 40 µs, cargo 95 → 53 µs with hindsight) | Windows Prefetch/SuperFetch, Linux `preload`, macOS app-launch prefetch, learned prefetchers in research | Medium | **The one real lead**, but crowded; needs a prior-art check |
| D2 | Repeat-workload pinning: builds, test suites and backups read nearly the same files every run, so pin from the previous run | Like D1, but simple and deterministic | ccache, sccache, CI caches (different layer) | Low | Cheap test; likely known |
| D3 | Group small files into 1–4 MiB bundles for placement (course: blocking/tiling) | One seek moves many files; smaller heat table | Log-structured file systems, packfiles | Medium | Helps move cost, not latency bound |
| D4 | Compression in RAM/SSD cache | More effective capacity, moving toward the "all on SSD" column | zswap, ZFS ARC compression | Low (known) | Known; not new |
| D5 | More outstanding I/O (course: Little's Law) | Bursty traces queue for seconds; parallel I/O cuts waiting | io_uring, NCQ, readahead | Low (known) | Known; matters for real hardware |
| D6 | Just add capacity | Largest gain in every row | – | Money | The practical answer |
| D7 | Pivot: CXL / tiered-memory page placement | Newer tier where policies aren't settled | TPP (Meta), Memtis, HeMem: check first | High | Possible new project, not an improvement to this one |

## E. Not tried: only confirms, can't change the verdict

| # | Idea | Why it won't change the verdict |
| --- | --- | --- |
| E1 | File-level trace from the user's Mac (fs_usage) | Same structure as the Linux traces; worth it only to check the headroom on real desktop use |
| E2 | FUSE prototype and real-hardware benchmarks | Would measure a design already shown not to beat existing techniques |
| E3 | Better SSD/HDD models (GC, seek distance) | Shift absolute numbers; the gaps between designs are far larger than the model error |
| E4 | Port v3.2/v4 fully to C/Rust | Faster runs, same answers |

## How to use this register

- **Before trying a new cache policy:** run `headroom.py` / `headroom_split.py` on your workload. If the column your idea targets is within about 10–15% of "best practical", skip the idea.
- **If you want a real improvement,** start at D1/D2 (prediction) with a prior-art check, or D6 (hardware).
- **Record each new attempt** here and in `CHANGELOG.md`, with its result and verdict.
