# Inode-class layered caching

Dec 14, 2026 · @Heriberto Chavez-Pullman

## Summary

Every file's inode carries a small **class ID**, and that one class controls where the file's data lives at every layer: its share of the RAM page cache, its section of an SSD cache, and which storage tier holds its home copy. Today the RAM cache and the disk tiers are managed separately and know nothing about each other; this design puts them under one policy.

Current version: **design v3.2**. Against the strongest baseline tested (S3-FIFO caches with bcache's 4 MiB sequential cutoff), it was 8% faster on a real VM trace with 86% fewer SSD writes, and on synthetic tests it used 27–29% less HDD time. For workloads made almost entirely of tiny files, per-file classes don't help, so v3.2 falls back to plain S3-FIFO and matches the baseline. It does not beat it.

**Go/no-go result (2026-12-14): no-go.** The final test compared v3.2 with the best combination of existing techniques: S3-FIFO caches, bcache's sequential cutoff, admission per traffic category in the style of Google's CacheSack, and pinning onto the SSD the files that were hot early in the trace. That combination was 27–65% faster on every workload. The one-time cost of moving the pinned files was negligible. v3.2's cautious mover leaves the SSD tier mostly empty, which is what loses. Development of this design has stopped; see the section "Go/no-go test" below.

## Go/no-go test

| Workload | Design v3.2 | Existing techniques combined (pins from first 20%) |
| --- | --- | --- |
| CloudPhysics VM trace | 1,033 µs | 752 µs |
| Twitter cache (4 windows) | 2,194 µs | 1,410 µs |
| Synthetic: hot files during streaming | 1,310 µs | 453 µs |
| Synthetic: hot set shifts | 1,037 µs | 499 µs |
| Synthetic: flat popularity | 5,223 µs | 5,112 µs |

Without SSD pinning, the combined baseline is about equal to S3-FIFO alone, and v3.2 beats both. The gap comes entirely from filling the fast tier early. v3.2 still keeps far less data with only one copy on the SSD (12 MB vs 111 MB on the VM trace), but that comes from shadow copies, which could be added to any system. The CacheSack-style controller here is a simplified version with fixed thresholds; the real one optimizes cost and would likely be stronger.

**Follow-up: does the layered part add anything? (v4)** The layered idea was tested on its own: a RAM cache that keeps more of the blocks whose next copy is only on the HDD (about 6 ms to re-read) and fewer of those also on the SSD (about 100 µs). It was added on top of a fair, learned version of the best existing setup. That setup pins files to the SSD online, with no hindsight, and pays for every move.

| Workload | v3.2 | Pins chosen from first 20%, applied after it | Learned pins | Learned pins + layered RAM (v4) |
| --- | --- | --- | --- | --- |
| VM trace | 1,033 µs | 844 µs | 919 µs | 898 µs |
| Twitter window 1 | 2,194 µs | 2,020 µs | 1,867 µs | 1,829 µs |
| Synthetic isolation | 1,310 µs | 1,128 µs | 1,030 µs | 1,048 µs |
| Synthetic shift | 1,037 µs | 1,020 µs | 902 µs | 928 µs |
| Synthetic flat | 5,223 µs | 5,279 µs | 5,174 µs | 5,171 µs |

The layered RAM changed results by −2% to +3%: a little better on the real traces, a little worse on synthetic. That is noise, not a gain. What beats the existing combination is ordinary tiering done well: fill the SSD tier, remember long-term heat, and keep shadow copies. That is already known. The no-go stands.

## Different programming languages

The programming language changes how fast the simulator runs, not whether the design works.

**Simulator core in six languages.** An exact integer core was written once in Python and ported to C, Rust, Go, Java and JavaScript (Node). It covers S3-FIFO RAM and SSD caches, bcache's sequential cutoff, write-back, and learned SSD pinning. All six gave identical results on the VM trace and the full 10-million-request Twitter trace.

| Language | Twitter 10 M run time | Speed-up vs Python | Peak memory |
| --- | --- | --- | --- |
| C | 2.3 s | 20× | 167 MB |
| Rust | 2.7 s | 17× | 145 MB |
| Java | 6.2 s | 7.5× | 2.9 GB (heap allowed to 5 GB) |
| Go | 7.5 s | 6.2× | 310 MB |
| JavaScript | 7.7 s | 6.0× | 342 MB |
| Python | 46.7 s | 1× | 246 MB |

**Real programs in each language.** File I/O was recorded with strace for: git (C), cargo build (Rust), go build (Go), javac plus a file indexer (Java), tsc plus node (JavaScript), and pip install plus scripts (Python).

- Memory-mapped reads were 46–99.5% of all block accesses, mostly runtimes loading their own libraries. strace can't show which mapped pages are touched, so the comparison uses explicit reads and writes only.
- The workloads were mostly read-once: 1.0–3.2 accesses per block.

| Workload | S3-FIFO + cutoff | v3.2 | Learned pins | v4 (layered RAM) |
| --- | --- | --- | --- | --- |
| C (git) | 28,913 µs | 28,913 | 28,940 | 28,925 |
| Rust (cargo) | 725 | 730 | 718 | 720 |
| Go (go build) | 632 | 634 | 641 | 682 |
| Java | 4,702 | 4,702 | 5,091 | 5,198 |
| JavaScript | 20,261 | 20,261 | 18,784 | 18,784 |
| Python | 7,035 | 7,038 | 6,817 | 5,197 |

No design wins consistently; the layered v4 is best on two workloads and worst on two. These are short, single runs recorded in a Linux workspace, not on a real desktop.

## How much room is left (headroom test)

There is room to improve, but not where this design looks: most of the remaining latency comes from not knowing which files will be needed next.

The test borrows the roofline idea of comparing against an upper bound. It compares the best practical design with designs that know the future, at the same cache sizes and with the same cost model (no queueing). There are two kinds of hindsight: evicting the block needed furthest in the future (Belady), and placing on the SSD the files that will be used most.

| Workload | Best practical | Hindsight eviction only | Hindsight placement only | Both |
| --- | --- | --- | --- | --- |
| VM trace | 143 µs | 201 | 105 | 147 |
| Synthetic isolation | 416 | 392 | 366 | 266 |
| Synthetic shift | 491 | 442 | 432 | 328 |
| Synthetic flat | 5,162 | 4,313 | 5,069 | 4,432 |
| git (C) | 99 | 94 | 40 | 39 |
| cargo build (Rust) | 95 | 91 | 53 | 53 |
| go build | 209 | 182 | 208 | 178 |
| Java indexer | 886 | 906 | 740 | 718 |
| tsc (JavaScript) | 1,173 | 1,093 | 1,010 | 928 |
| pip (Python) | 557 | 517 | 489 | 435 |

The hindsight references are strong but not proven optimal: on the VM trace, placement alone beat the combined version. Most workloads have 15–60% headroom, and on most of them placement accounts for nearly all of it. Every layering variant tried here stayed within a few percent of plain baselines. The real lever is predicting which files a program will read, which existing tools such as Windows Prefetch and Linux preload already aim at, or simply adding fast storage. The project folder's OPTIONS.md lists every improvement idea with its evidence and verdict.

## Prior art and what is new

No system found does the whole design, but each piece exists somewhere. One important system was missed at first: Google's CacheSack (listed in Sources) already chooses a flash-cache admission policy per traffic category to cut disk I/O and flash wear, in production. The closest is bcachefs, which already stores tier targets per inode.

| System | What it already does | What it lacks vs. this design |
| --- | --- | --- |
| [bcachefs](https://bcachefs-docs.readthedocs.io/en/latest/options.html) | Per-inode metadata, foreground, background and promote targets, inherited from directories; a rebalance thread moves data when they change | No RAM page-cache share per class; no floor/ceiling per class in a cache device; targets are set by hand, not learned |
| [Differentiated Storage Services](https://unpaywall.org/10.1145%2F2043556.2043563) (Intel, SOSP 2011) | Tags each I/O with a class and applies a per-class caching policy in the storage system | Block-level SSD cache only; does not reach the OS page cache or multiple tiers |
| [Ziggurat](https://www.usenix.org/conference/fast19/presentation/zheng) (FAST 2019) | Estimates per-file temperature and migrates cold file data from NVM to disk in the background | Automatic only; no user classes or per-class quotas; two tiers |
| [Strata](https://homes.cs.washington.edu/~tom/pubs/sosp17-final207.pdf) (SOSP 2017) | One file system across NVM, SSD and HDD with a fast log and background digest | No per-file class policy or partitioning |
| [Mux](https://digitalcommons.uri.edu/ele_facpubs/1795) (HotOS 2025) | Tiers files across existing per-device file systems and tracks which one holds each block | Policy layer only; no cache partitioning |
| [Orthus / non-hierarchical caching](https://usenix.org/conference/fast21/presentation/wu-kan) (FAST 2021) | Sends excess load to the lower device when it helps | Not per-file; a load-balancing idea worth borrowing |
| [ZFS allocation classes](https://forum.level1techs.com/t/zfs-metadata-special-device-z/159954) | Metadata and small blocks go to a special device, set per dataset; spills to normal class when full | Per dataset, not per inode; placement only |
| [Linux memory cgroups](https://kernel.org/doc/html/v6.6/admin-guide/cgroup-v1/memory.html) | Charges page cache to cgroups, each with its own LRU | Grouped by process, not by file; RAM only |

**New in this design:**

1. One inode class drives placement in **every** layer, RAM page cache included.
2. Each class has a **guaranteed floor and a ceiling** in each cache layer, with idle space lent out.
3. Classes can be **learned from heat** and changed automatically, not only set by hand.

## Architecture

Four layers sit under two separate decisions: a cache class that sets each file's section in the two cache layers (RAM, SSD cache), and a tier mover that decides which storage tier (SSD or HDD) holds the file's home copy.

*Diagram: v3.2 decides cache class and storage tier separately (v3.2 architecture · 4 layers, cache class and tier decided separately)*

Each file has two separate settings. Its **cache class** follows heat, lives only in memory, and moves no data. Its **tier** (SSD or HDD home) changes only when a cost-benefit test says the move pays off, and only that location is written to the inode. A miss falls down one layer. Each class's section adjusts its own size between a floor and a ceiling, and uses S3-FIFO eviction inside it.

| Class | RAM floor to ceiling | SSD cache floor to ceiling | SSD cache admission |
| --- | --- | --- | --- |
| Hot | 30% to 90% | 15% to 90% | first miss |
| Normal | 10% to 90% | 10% to 95% | second miss |
| Stream (detected from sequential reads) | 0% to 10% | none (bypass) | never |

Floors must add up to 100% or less, and the policy is rejected if they don't. Files already homed on the SSD skip the SSD cache.

## Solving the hard parts

Each problem has a known fix; the design combines them.

| Problem | Fix in v3.2 | Borrowed from |
| --- | --- | --- |
| Fixed sections waste space | Floor and ceiling per class; targets move with ghost-list hits; idle space is lent; floors over 100% are rejected | cgroup memory.low / memory.high; ARC ghost lists |
| Scans flush the cache | Stream class from sequential detection; S3-FIFO eviction inside each class | bcache sequential cutoff; S3-FIFO |
| Heat tracking costs memory and writes | Heat lives in RAM, capped at 2% of the RAM cache; cache class is never written to disk; only tier location is persisted | Ziggurat; noatime |
| Millions of tiny files | Files under 64 KiB are never moved between tiers; if over 80% of files are that small, the caches run as one plain S3-FIFO | — |
| Files bounce between tiers | Move only if saved HDD time (measured, queue-aware) beats move time plus SSD wear by 3×; two epochs of evidence; 4-epoch minimum stay; moves use at most 10% of HDD time | Orthus; Ziggurat |
| Moving data safely | Copy, journal, then under a per-block lock: check version and not deleted, swap pointer; free the old copy only after in-flight readers finish; cache flushes take the same lock | Strata; RCU-style deferred free |
| SSD failure loses data | Promotion copies instead of moves: the HDD copy stays and is refreshed each epoch, so only recent writes are single-copy | ZFS special-vdev redundancy advice |
| Reboot forgets heat | Top 20,000 heat entries are saved every 10 epochs and reloaded | — |

## Read, write and migration paths

All three paths look up the file's class once, at open, and cache its policy in the open-file handle.

**Read**

1. Look up the block in the RAM page cache (indexed by inode and offset, as Linux already does).
2. On a miss, check the SSD cache section for the file's class.
3. On a miss, read from the home tier. If the fast layer is overloaded and a clean copy exists below, read from below instead.
4. Bump the in-memory heat counter. If the class policy says "promote on read", copy the block up, within the class's ceiling.

**Write**

1. Write into the RAM page cache, charged to the file's class.
2. Write back to the class's foreground layer (for example SSD).
3. Later, the background mover sends it to the class's home tier (for example HDD), if the class has one.
4. `fsync` flushes every volatile layer the data passed through, in order, before it returns.

**Migration (background)**

1. Every epoch, update cache classes from heat (in memory only, no data moves).
2. For files of 64 KiB or more, compare the HDD time a move would save (using measured, queued HDD latency) with its device time plus SSD wear; move only if the saving is 3× larger, the file missed the caches in at least 2 epochs, and it has stayed put for 4 epochs.
3. Run moves in the background, using at most 10% of the epoch's HDD time. Promotion copies the file and keeps the HDD copy.
4. Each move: copy, journal, then under the per-block lock check the version and that the file isn't deleted, and swap the pointer. Free the old copy after in-flight readers finish, then write the new location to the inode.

## Prototype plan and evaluation

The cheapest way to test the idea is a user-space FUSE file system over an SSD directory and an HDD directory, with its own RAM cache.

1. **FUSE layer.** Pass-through file system; class ID stored as an xattr (`user.cacheclass`), inherited from the parent directory at create.
2. **RAM cache.** A user-space block cache split by class, with floor and ceiling per class and borrowing of idle space. Mount with `direct_io` so the kernel page cache does not hide the effect.
3. **Tiers.** Each file's blocks live on the SSD or HDD directory as chosen by its class; a map records where each block is.
4. **Heat tracker and mover.** In-memory counters; a background thread that reclassifies and migrates with copy, journal, swap, free.
5. **Faster path (later).** Rebuild on bcachefs per-inode targets plus cgroup page-cache limits, adding only the class layer and heat tracker.

**What to measure, against plain LRU and against bcachefs alone:**

- Small-file read latency while a large file streams (the isolation claim).
- Hit rate per layer and total bytes moved between layers.
- Extra writes from saving heat to inodes.
- Data loss after a forced power cut during migration (should be none).

Good test loads: a mail-server mix of many small files, a database plus a backup job running at the same time, and a media library with a few hot files.

## Simulation results

A trace-driven simulation shows that per-class sections give strong isolation and that the migration protocol is crash-safe. Two problems showed up, and both have fixes: tight ceilings slow down normal files, and learned classes make files bounce between tiers when popularity is flat.

Setup: 2,000-block RAM cache, 8,000-block SSD cache; 300 small hot files, 2,000 normal files, 4 large streaming files; 300,000 accesses per phase, averaged over 3 random seeds. Fixed latencies: RAM 0.5 µs, SSD cache 80 µs, SSD 100 µs, HDD 6,000 µs.

| Test | Shared LRU (bcache-style) | Per-inode tiers (bcachefs-style) | Inode-class design |
| --- | --- | --- | --- |
| Hot-file mean latency while a big file streams | 583 µs | 22 µs | 3.8 µs |
| Normal-file mean latency, calm phase, first ceilings (60%) | 2,834 µs | 2,821 µs | 3,238 µs (+15%) |
| Same, ceilings raised to 90–95% | 2,834 µs | 2,821 µs | 2,850 µs (+1%), isolation kept (3.9 µs) |
| New hot set after a shift, static classes | 166 µs | 31 µs | 39 µs |
| New hot set after a shift, learned classes | — | — | 28 µs |
| Floors set to 150% of the cache by mistake | — | — | hot files 5.3 µs (vs 4.6), no collapse |

**Class bouncing.** With 1,000 equally popular files, learned classes with simple hysteresis made 3,030 class changes and moved 48,500 blocks. That added 291 s of disk time on top of 765 s of foreground work (+38%). Adding a heat margin (1.5× the median), a 5-epoch minimum stay, and a 512-block migration budget per epoch cut moves to 7,680 blocks (46 s). Total disk time fell 12%, and the shifted-hot-set result stayed the same (28 µs).

**Crash safety.** Every crash point was tested exhaustively:

| Migration protocol | Crash points | Data lost |
| --- | --- | --- |
| Copy, journal, swap pointer, free (proposed) | 6 | 0 |
| Swap pointer, then copy | 4 | 1 |
| Copy, free, swap, no journal | 4 | 1 |

A user write that lands between the copy and the pointer swap is lost unless the mover checks a per-block generation number and retries. The design needs this check.

**Limits of the model:** fixed latencies with no queueing, LRU in every section, synthetic workloads, and migration that does not compete with foreground I/O for bandwidth.

## Design v2 and real-trace tests

On two real production traces, design v2 had the lowest latency on the VM trace for the same disk work. On the Twitter trace it cut latency 10% for 11% more disk work. Simple heat tiering cut latency too, but more than doubled total disk work because it moved data constantly.

**Fixes in v2**

1. **Adaptive shares.** Each cache section keeps a "ghost" list of blocks it recently evicted. A miss on a ghost entry grows that class's share and takes space from the class furthest above its floor, so ceilings no longer need hand tuning.
2. **Cost-benefit moves.** A file moves to the SSD tier only if the HDD time it would save over 8 epochs beats the cost of moving it by 1.5×. The estimate counts only accesses the caches missed. Moves also need a 4-epoch minimum stay and fit a budget of 2% of the SSD tier per epoch.
3. **Cache class separate from tier.** Cache class follows heat directly and moves no data. Only tier placement uses the cost-benefit rule. Without this split, small hot files that the caches served never got the protected class, and isolation worsened from 12.6 µs to 91 µs.
4. **Stream detection.** Large files read mostly in sequence are put in the stream class automatically, with no size rule.
5. **Per-block lock for migration.** An exhaustive model check of a write running during a move, with a crash at every point, found that a generation number alone still loses writes (62 failing paths of 251). Adding a short per-block lock that covers the write and the pointer swap made all 401 states correct.

**Real traces** (from the libCacheSim repository; caches set to 1% RAM, 4% SSD cache, 10% SSD tier of each trace's footprint):

| Trace | Policy | Mean latency | Total disk time | Blocks moved |
| --- | --- | --- | --- | --- |
| CloudPhysics VM block trace (1.14 M block accesses, 256 KiB regions as files) | Shared LRU | 5,333 µs | 6,090 s | 0 |
|  | Heat tiering only | 5,009 µs | 22,531 s | 2,756,096 |
|  | Design v1 | 4,995 µs | 22,515 s | 2,756,096 |
|  | Design v2 | 4,751 µs | 6,050 s | 102,400 |
| Twitter cache cluster 52 (10 M requests, 898 K objects as files) | Shared LRU | 1,022 µs | 10,223 s | 0 |
|  | Heat tiering only | 865 µs | 25,668 s | 2,789,076 |
|  | Design v1 | 866 µs | 25,673 s | 2,789,076 |
|  | Design v2 | 917 µs | 11,370 s | 359,150 |

Synthetic re-check of v2: hot files during streaming 12.0 µs (v1 12.5); new hot set after a shift 23 µs (v1 16); flat popularity 7 s of migration (v1 387 s). v2 has the lowest total disk time in all three. It warms up more slowly: 70 µs for hot files in the first phase vs v1's 45 µs.

**Open after v2 (addressed in v3.2, below)**

- Cache classes changed 2.9 M times on the Twitter trace. Cache class must stay in-memory soft state and never be written to the inode; only tier location should be persisted.
- The cost-benefit margin sets a trade-off between latency and disk work (Twitter: −10% latency for +11% disk). It could be tuned per system or made adaptive.
- Block traces have no file names, so the VM test uses disk regions as stand-in files. A file-level trace, or the FUSE prototype, is the next real test.

## Design v3.2 against fair baselines

With fair baselines, v3.2 wins on mixed file workloads and saves SSD wear, but its scan isolation is no better than S3-FIFO's. The earlier "150× isolation" result came from a weak baseline.

Simulator v3 adds what the earlier ones lacked: write-back caching with 30 s dirty expiry, device queues (HDD with one queue, 6 ms seek or 50 µs next-sequential; SSD with 8 channels at 100 µs), migration that takes real device time and aborts on a concurrent write, SSD bytes written, memory overhead, reboot, and data held only on the SSD. Load is set so the LRU baseline's HDD runs at 80% in the busiest 1% of each trace. Baselines: LRU; Linux-style active/inactive list plus bcache's 4 MiB sequential cutoff; S3-FIFO plus the cutoff.

| Workload | Measure | S3-FIFO + cutoff (best baseline) | Design v2 | Design v3.2 |
| --- | --- | --- | --- | --- |
| CloudPhysics VM trace (1.14 M accesses, 57% writes) | Mean latency | 1,124 µs | 1,127 µs | 1,033 µs |
|  | SSD written | 4.22 GB | 4.26 GB | 0.57 GB |
|  | Data held only on SSD (avg) | 22.2 MB | 34.9 MB | 12.4 MB |
| Twitter cache, 4 windows of 1 M requests | Mean latency | 2,194 ± 140 µs | 3,069 ± 162 µs | same as baseline (falls back) |
| Synthetic: hot files during streaming (5 seeds) | Hot / normal latency | 11 / 3,067 µs | 17 / 2,097 µs | 14 / 1,682 µs |
|  | HDD busy | 464 s | 342 s | 336 s |
| Synthetic: hot set shifts (5 seeds) | New hot files | 156 µs | 68 µs | 32 µs |
|  | HDD busy | 312 s | 237 s | 221 s |
| Synthetic: flat popularity (5 seeds) | Mean latency / SSD written | 5,738 µs / 0.59 GB | 5,512 µs / 0.62 GB | 5,223 µs / 0.07 GB |

Seed-to-seed spread on synthetic tests was under 3% for every number above.

**Robustness checks on the VM trace (mean latency, v3.2 vs S3-FIFO):** small caches (0.5% / 2% / 5%) 1,033 vs 1,089 µs; large caches (2% / 8% / 20%) 1,063 vs 1,164 µs; 64 KiB stand-in files 1,236 vs 1,326 µs; 1 MiB stand-in files 1,043 vs 1,074 µs.

**What each v3 feature did (ablation, removing one at a time):** second-miss SSD admission cut SSD writes by 97% on the VM trace, but slowed hot files on synthetic data and cost 16% on Twitter, so v3.2 admits hot files on first miss. Exclusive caching (no block in both caches) made things slightly worse, so v3.2 is inclusive. Keeping the HDD copy cut data held only on the SSD from 42 MB to 1.5 MB, at no measurable latency cost on the VM trace and 8% more HDD work on synthetic data. Restoring heat after a reboot gave 844–910 µs in the window after restart on synthetic data, vs 2,544 µs for the Linux-style baseline. It made no difference on the VM trace.

**Tuning and held-out check:** a sweep on the VM trace and one synthetic seed showed slower heat decay (0.75) and a stricter margin (3×) worked best, so v3.2 uses them. The other synthetic scenarios, seeds 2–5, the Twitter windows, and the size and stand-in-file variants were not used for tuning, and v3.2 held up on all of them.

**Write safety (exhaustive model check, crash at every point):**

| Scenario | Naive protocol | v3.2 protocol |
| --- | --- | --- |
| Two writers during a move | loses an acknowledged write | correct (651 states) |
| Reader during a move | reader can see freed or stale data; write lost | correct (1,531 states) |
| Delete during a move | double free and leaked copy | correct (34 states) |
| Dirty RAM flush during a move | loses the flushed write | correct (73 states) |

## Design rules not covered by the simulation

- **Class hints and permissions:** only a file's owner or root can set a class hint. Each user has a cap on bytes in the hot class and on the SSD tier, so one user cannot take the fast tier.
- **Where the class lives:** a few spare inode bits, not an xattr, so open() needs no extra lookup.
- **Hard links:** one inode, so one class; nothing extra needed.
- **Reflinks, dedup, snapshots:** shared extents take the hottest class of any file using them and are charged to the heaviest user. A snapshot never forces a move.
- **Sparse files:** holes are never moved or cached.
- **Truncate or delete during a move:** they take the per-block lock, so the move aborts (model-checked).
- **mmap:** pages mapped by a process are not moved until unmapped, or are moved with the same lock at page-fault time.
- **Direct I/O:** it skips the RAM cache, so it is charged to the tier only, and its heat still counts.
- **Rename across directories:** the class is kept. Directory inheritance applies only at create, so renames never fail (unlike bcachefs's EXDEV rule).
- **SSD cache durability:** dirty data in the SSD cache needs a mirrored SSD, or write-through for that class.

## Remaining limits

- Everything here is simulated in Python: there is no real hardware, no SSD garbage collection or internal write amplification, and a simple HDD seek model.
- Block traces have no file names; the only file-level evidence is synthetic. A real file-level trace, or the FUSE prototype, is still the decisive test.
- Hot-file isolation is now slightly behind S3-FIFO (14 vs 11 µs). The gains come from tiering, stream handling and wear, not from partitioning alone.
- Cache metadata for v3.2 was 14% of the RAM cache on the VM trace, vs 8% for S3-FIFO, because of per-class ghost lists.

## Open questions

- Should classes be set mainly by users and apps, or mainly learned? This changes how much the heat tracker matters.
- How many classes are enough before overhead outweighs isolation: 8, 16, 64?
- Should a file be able to span classes (hot header, cold body), or is one class per file enough?
- How should the RAM share per class be enforced in the kernel: a new cgroup-like controller keyed by inode class, or a hook in the page-cache reclaim path?

## Sources

- [bcachefs options (per-inode targets)](https://bcachefs-docs.readthedocs.io/en/latest/options.html)
- [Differentiated Storage Services, SOSP 2011](https://unpaywall.org/10.1145%2F2043556.2043563)
- [Ziggurat, FAST 2019](https://www.usenix.org/conference/fast19/presentation/zheng)
- [Strata, SOSP 2017](https://homes.cs.washington.edu/~tom/pubs/sosp17-final207.pdf)
- [Mux, HotOS 2025](https://digitalcommons.uri.edu/ele_facpubs/1795)
- [Orthus, FAST 2021](https://usenix.org/conference/fast21/presentation/wu-kan)
- [ZFS special allocation class](https://forum.level1techs.com/t/zfs-metadata-special-device-z/159954)
- [Linux memory cgroup documentation](https://kernel.org/doc/html/v6.6/admin-guide/cgroup-v1/memory.html)
- [libCacheSim (source of the CloudPhysics and Twitter traces)](https://github.com/1a1a11a/libCacheSim)
- [CacheSack: Admission Optimization for Google Datacenter Flash Caches (USENIX ATC 2022)](https://www.usenix.org/conference/atc22/presentation/yang-tzu-wei)
