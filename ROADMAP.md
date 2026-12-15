# Roadmap: solving the open items

Last updated: 2026-12-14 · Current design: v3.2 · Task IDs match `TRACKER.md`

## Where things stand

Design v3.2 beats the strongest baseline tested (S3-FIFO + bcache's sequential cutoff) on mixed file workloads in simulation: 8% faster on a real VM trace, 86% fewer SSD writes, 27–29% less HDD time on synthetic tests. Four things are still open:

| # | Open item | Why it matters | Size |
| --- | --- | --- | --- |
| A | No real-world proof | Everything so far is a Python simulation with synthetic file names or disk regions standing in for files | Large |
| B | Tiny-object workloads only match S3-FIFO | v3.2 falls back to plain S3-FIFO when most files are under 64 KiB, so it adds nothing there | Medium |
| C | Hot-file isolation slightly behind S3-FIFO | 14 µs vs 11 µs during streaming | Small |
| D | Extra memory | Cache metadata is 14% of the RAM cache vs 8% for S3-FIFO | Small |

Also tracked: making the simulator more realistic (E), building the design rules into the prototype (F), and documentation (G).

## After the gate (2026-12-14): result NO-GO

The gate ran on all available traces. A simple combination of existing techniques beat v3.2 by 27–65%: S3-FIFO, bcache cutoff, CacheSack-style admission, and pinning the files that were hot in the first 20% of the trace onto the SSD. The cause is that v3.2's careful mover leaves the SSD tier mostly empty. Details are in CHANGELOG.

**Follow-up (v4):** a last attempt tested only the layered part on top of a fair, learned version of the best existing setup. A RAM cache that adapts to what each miss would cost changed results by ±2–3%, which is noise. The no-go stands.

**Options from here:**
1. **Stop and keep it as a portfolio project.** The folder shows the full loop: idea, prior art, simulation, real traces, fair baselines, self-correction, model checking, and a go/no-go decision. That's worth presenting as-is.
2. **Write up the negative result.** A short note: "per-inode class coordination across RAM and tiers does not beat existing techniques combined; filling the fast tier early dominates." It's useful to others and quick to do.
3. **Pivot to a less settled tier.** For example DRAM in front of CXL-attached memory, or NVMe in front of QLC flash. Redo the prior-art check first.
4. **Not recommended:** keep tuning v3.2. Closing a 27–65% gap means turning it into the baseline, which isn't new.

## Go/no-go gate (added after the reality check)

Before building the prototype, check that the idea adds value. Google's CacheSack already does cost-based per-category admission for flash caches in production. The bar is therefore v3.2 vs a **combined** baseline: S3-FIFO + bcache cutoff + CacheSack-style admission + bcachefs-style per-inode targets, on a real file-level trace (A1). Continue only if v3.2 is at least 10% better on latency or HDD time. Otherwise stop, or pivot to a tier where the idea is less explored (for example CXL memory tiering).

## Recommended order

1. **G1, C, D**: quick simulator fixes, about a day each. They clean up v3.2 before anything is built.
2. **A1, A0, A2**: get a real file-level trace, run the go/no-go gate, then speed up the simulator. Every later step depends on these.
3. **B**: tiny-object work, tested on the real trace from A1.
4. **A3, F**: the FUSE prototype, with the design rules built in.
5. **A4, A5**: real-hardware benchmarks, then compare them with what the simulator predicted.
6. **E**: simulator realism, only where A5 shows the model is off.

---

## A. Real-world proof (the decisive test)

**Goal:** show the design works on real files and real drives, not only in simulation.

### A1. Get a file-level trace
The VM trace has no file names, so 256 KiB disk regions stood in for files. We need a trace with real file IDs.
1. Pick a source (any one is enough to start):
   - **Record your own on the Mac.** `sudo fs_usage -w -f filesys > trace.txt` during a normal working day. It records each file read and write with time, path and size.
   - **Record on Linux.** `strace -f -e trace=openat,read,write,pread64,pwrite64 -tt` on one program, or bpftrace/eBPF tools for the whole system.
   - **Public traces.** The SNIA IOTTA repository has file-system traces. They need a manual download in a browser, because this workspace can't reach that site.
2. Write a converter to the simulator format: `(time_us, file_id, block_offset, bytes, is_write)`. The file size comes from the trace, or from `stat` on the path.
3. Run all baselines and v3.2 on it with `exp3.py`, and record the results.

**Done when:** at least one day of real file-level activity is converted and simulated, and the results are in `3 Results/` and the changelog.

### A2. Faster simulator
Python handles about 1 million accesses in 5–10 seconds, so a multi-day trace will be slow.
1. Option 1: port `sim3.py`'s core (caches, devices, v3.2 policy) to C. Keep Python for the experiments.
2. Option 2: write v3.2 as a plugin for libCacheSim, which is written in C. That also gives its other eviction algorithms as extra baselines for free.
3. Check the port gives the same numbers as `sim3.py` on the VM trace, within 1%.

**Done when:** a 100-million-access trace runs in minutes, and the results match the Python version.

### A3. FUSE prototype
1. **Machine:** Linux with one SSD and one HDD (a USB HDD is fine), or a Linux VM with two virtual disks. Linux is recommended over macFUSE because bcache, lvmcache and bcachefs, the comparison points, are Linux-only.
2. **Steps, in order:**
   1. Pass-through FUSE file system over an SSD folder and an HDD folder.
   2. Class stored per file (an xattr first; inode bits only matter in a kernel version).
   3. A user-space RAM cache split by class: floors, ceilings, adaptive targets, S3-FIFO per class. Mount with `direct_io` so the kernel page cache doesn't hide the effect.
   4. Stream detection, and SSD-cache bypass for streams and for SSD-homed files.
   5. Heat tracker and cost-benefit mover with the full safety protocol: copy, journal, then under a per-block lock check the version and deletion, swap; deferred free; flushes take the lock.
   6. HDD shadow copies, and saving and restoring heat.
   7. The small-file fallback.
3. **Crash tests:** `kill -9` during moves, and VM power-off during moves. Check every file afterwards against checksums.

**Done when:** the prototype passes the crash tests, and runs the A4 benchmarks without errors.

### A4. Real-hardware benchmarks
1. Compare against plain ext4 on the HDD, bcache (writeback, default cutoff), lvmcache (dm-cache), and bcachefs with per-inode targets.
2. Workloads: fio (random, sequential, and a mix of the two at once), filebench (fileserver, webserver, varmail), and replay of the A1 trace.
3. Measure what the simulator measured: mean and p99/p99.9 latency, HDD busy time, SSD bytes written (from SMART), and data at risk after a power cut.

### A5. Check the simulator against reality
1. Run the A4 workloads through the simulator, with device speeds measured on the real drives.
2. Where the predictions are off by more than 20%, fix the model (see E).

**Done when:** the simulator's predictions match the hardware results within 20%, or the gaps are explained.

---

## B. Tiny-object workloads

**Goal:** beat plain S3-FIFO when most files are small, or decide on purpose that the fallback is good enough.

1. **B1. Decide scope.** Is beating S3-FIFO on key-value-cache-like workloads a goal? If not, record the decision, keep the fallback, and close B.
2. **B2. Group small files.** Treat small files as groups instead of one at a time:
   - Group by directory, or by creation time (files made together tend to be used together), into 1–4 MiB groups.
   - Classes and tier moves apply to the whole group. One seek then moves many files, and the heat table tracks groups instead of millions of files.
3. **B3. Fix admission for small objects.** Second-miss admission cost 16% on Twitter. Try S3-FIFO's small-queue style of admission inside each class.
4. **B4. Test** on the 4 Twitter windows, the small-file parts of the A1 trace, and a synthetic mail-server workload (many small files).

**Done when:** v3.2-B ties or beats S3-FIFO on mean latency and HDD time in every Twitter window, without losing elsewhere, or B1 decided to keep the fallback.

---

## C. Isolation gap (14 µs vs 11 µs)

1. **C1. Diagnose.** Likely causes:
   - The hot-class budget is fixed at half the SSD cache.
   - Each class's S3-FIFO small queue is sized from the class's ceiling, not its current target.
   - Files near the boundary flip between classes.

   Log class sizes and hot-file misses during the streaming phase to find out which.
2. **C2. Try fixes one at a time:**
   - Size the small queue from the target.
   - Pick hot files by S3-FIFO hit frequency instead of heat per block.
   - Let the hot budget adapt with the ghost lists.
3. **C3.** Rerun the synthetic tests (5 seeds) and the VM trace.

**Done when:** isolation is 11 µs or better, and no other result gets worse by more than 2%.

## D. Memory overhead (14% vs 8%)

1. **D1.** Cap each class's ghost list by bytes, not by entry count.
2. **D2.** Store ghost entries as 4-byte fingerprints in a hash set or a counting Bloom filter, not full keys.
3. **D3.** Measure the metadata percentage and check the hit rates don't drop.

**Done when:** cache metadata is 10% of the RAM cache or less, and the D3 check shows no loss.

---

## E. Simulator realism (only where A5 shows a gap)

- **E1. SSD model:** internal garbage collection, write amplification, and wear measured in drive writes per day.
- **E2. HDD model:** seek time by distance, rotational delay, readahead.
- **E3. Multi-user workloads:** test the per-user quota rule, so one user can't take the fast tier.
- **E4. fsync:** model apps that force data to disk, and how much is at risk without it.

## F. Design rules to build and test in the prototype

| ID | Rule | Test |
| --- | --- | --- |
| F1 | Only the owner or root sets class hints; per-user caps on hot and SSD-tier bytes | Two users; one marks everything hot |
| F2 | Class kept in inode bits (kernel version) | open() timing with and without an xattr |
| F3 | Hard links share one class | Link, access through both names |
| F4 | Reflinks, snapshots and deduped extents take the hottest class of any user | cp --reflink plus a snapshot during a move |
| F5 | Sparse holes are never moved or cached | Large sparse file |
| F6 | Truncate or delete during a move aborts the move safely | Truncate and unlink loops during moves, then check |
| F7 | mmap'd pages move only when unmapped, or under the lock | Program writing through mmap during a move |
| F8 | Direct I/O skips the RAM cache but still counts toward heat | fio with --direct=1 |
| F9 | Rename keeps the class and never fails | mv across directories with different classes |
| F10 | Dirty data in the SSD cache needs a mirrored SSD or write-through | Pull the SSD cache device; count lost writes |

## G. Documentation

- **G1.** Redraw the architecture diagram for v3.2. The current one shows the v1/v2 mover changing classes.
- **G2.** Keep `TRACKER.md` and `CHANGELOG.md` up to date in every work session. Name new result files with the date and version, for example `out4_2026-12-20_v33.json`.
- **G3.** The online design doc is the master copy. Re-export it into `1 Design doc/` after each change.
