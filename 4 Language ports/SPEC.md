# Core simulator spec (identical in every language)

All numbers are integers, so every port must print exactly the same line.

## Trace file (little-endian)
```
u64 n_files, u64 n_acc, u64 ram_cap, u64 ssdc_cap, u64 ssd_cap, u64 epoch
u64 size[n_files]                      file size in bytes
n_acc records of 9 bytes: u32 fid, u32 off (4 KiB block index), u8 is_write
```
Block bytes: `bsz = size < 4096 ? size : 4096` (size >= 1). Key: `(fid << 24) | off`.

## Latency (units of 0.1 us)
RAM 5, SSD cache 800, SSD home 1000, HDD 60000.

## S3-FIFO cache (byte capacity `cap`)
State: map key -> {gen, size, freq, in_main}; FIFO queues `small` and `main` of (key, gen);
ghost map key -> gen plus FIFO `ghost_q` of (key, gen); `sused`, `mused`, `nmain` (entries in main); counter `ngen`.
A queue item is stale if the key is not in the map, or its gen differs, or (for `small`) the entry is now in main.

- `hit(k)`: if k in map: freq = min(3, freq + 1); true. Else false.
- `contains(k)`: k in map.
- `remove(k)`: if in map: subtract size from sused or mused (and nmain -= 1 if in main); delete.
- `insert(k, size)` -> list of evicted (key, size):
  - if k in map: hit(k); return [].
  - while sused + mused + size > cap and (sused > 0 or mused > 0): evict_one().
  - if size > cap: return evicted.
  - if k in ghost: delete it from ghost; put k in main (freq 0, new gen), mused += size, nmain += 1.
  - else put k in small (freq 0, new gen), sused += size.
- `evict_one()`:
  - if sused > 0 and (sused > cap / 10 (integer division) or mused == 0): pop small until a non-stale item.
    - freq > 0: freq = 0, move to main (new gen, push main), sused -= size, mused += size, nmain += 1.
    - else: delete, sused -= size, evicted += (k, size); ghost[k] = new gen, push (k, gen) to ghost_q;
      while ghost size > nmain + 1: pop ghost_q; if ghost[key] == that gen, delete it.
  - else: pop main until a non-stale item.
    - freq > 0: freq -= 1, new gen, push back to main.
    - else: delete, mused -= size, nmain -= 1, evicted += (k, size).

## Per access (fid, off, w), counter `acc` from 1
```
run tracking: if last_off[fid] == off - 1 (last_off starts at -2): run[fid] += 1 else run[fid] = 0; last_off[fid] = off
if w:   lat += 5; if ssdc.contains(k): ssdc.remove(k); ram_insert(k, bsz, dirty=1)
elif ram.hit(k):  lat += 5; ram_hits += 1
elif ssdc.hit(k): lat += 800; ssdc_hits += 1; ram_insert(k, bsz, 0)
else:
    if pinned[fid]: lat += 1000; ssd_hits += 1 else: lat += 60000; hdd_hits += 1
    score[fid] += 1
    if not pinned[fid] and run[fid] * 4096 < 4194304: ssdc.insert(k, bsz)     (evictions ignored)
    ram_insert(k, bsz, 0)
if acc % epoch == 0: repin()
```
`ram_insert(k, bsz, dirty)`: if dirty, add k to dirty set. ev = ram.insert(k, bsz).
If dirty and k not in ram: remove k from dirty set, home_writes += 1, home_write_bytes += bsz.
For each evicted (kk, s): if kk in dirty set: remove it, home_writes += 1, home_write_bytes += s.

## repin()
`d(f) = max(4096, size[f])`; f is denser than g if `score[f] * d(g) > score[g] * d(f)`.
- cands: files with score > 0 and not pinned, densest first, ties by smaller fid.
- res: pinned files, least dense first, ties by smaller fid. pointer i = 0.
- for f in cands:
  - if ssd_used + size[f] <= ssd_cap: pin(f); continue
  - while ssd_used + size[f] > ssd_cap and i < len(res):
    - r = res[i]; if `2 * score[r] * d(f) >= score[f] * d(r)`: break
    - unpin(r); i += 1
  - if ssd_used + size[f] <= ssd_cap: pin(f)
- pin: pinned = 1, ssd_used += size, moves += 1, moved_bytes += size. unpin: pinned = 0, ssd_used -= size, moves += 1.

## Output (one line)
`acc ram_hits ssdc_hits ssd_hits hdd_hits lat home_writes home_write_bytes moves moved_bytes`
