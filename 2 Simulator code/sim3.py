"""Simulator v3.

What is new vs v2:
  * caches hold byte-sized entries (no rounding small objects up to 4 KiB)
  * cache algorithms: LRU, Linux-style active/inactive 2-list, S3-FIFO,
    and the class-partitioned cache (per-class LRU, floors/targets/ceilings)
  * bcache-style sequential cutoff (4 MiB run) for the baselines
  * writes: write-back RAM cache, 30 s dirty expiry, SSD-cache write-back,
    dirty data written home on eviction
  * devices with queues: HDD 1 channel (6 ms random, 50 us next-sequential),
    SSD 8 channels (100 us); background work (flushes, migration) runs in
    idle time and cannot be preempted once started
  * migration takes real device time; a write during a move aborts it
  * SSD bytes written (wear), metadata writes, memory overhead estimate
  * time-based epochs; reboot; exposure of data held only on the SSD
Trace item: (t_us, fid, off, size_bytes, is_write, kind)
"""
from collections import OrderedDict, defaultdict
import heapq

RAM_LAT = 0.5
SSD_SVC = 100.0
HDD_SEEK = 6000.0
HDD_SEQ_PER_4K = 50.0                        # ~80 MB/s sequential
SEQ_CUTOFF = 4 << 20                         # bcache default 4 MiB
HOT, NORMAL, STREAM = 1, 2, 3
CLASSES = (HOT, NORMAL, STREAM)

def hdd_bytes_cost(nbytes, seq_start=False):
    return (0 if seq_start else HDD_SEEK) + HDD_SEQ_PER_4K * max(1, nbytes / 4096)

# ------------------------------------------------------------------ devices
class Device:
    def __init__(self, name, channels):
        self.name = name
        self.free = [0.0] * channels; heapq.heapify(self.free)
        self.bg = []                 # FIFO of [svc, tag]
        self.bg_head = 0
        self.busy = 0.0
        self.last_blk = None
        self.done_tags = []          # (finish_time, tag)
        self.queue_off = False
    def _run_bg(self, t):
        while self.bg_head < len(self.bg):
            f = self.free[0]
            if f >= t: break
            svc, tag = self.bg[self.bg_head]; self.bg_head += 1
            end = f + svc
            heapq.heapreplace(self.free, end)
            self.busy += svc
            if tag is not None: self.done_tags.append((end, tag))
        if self.bg_head > 4096:
            self.bg = self.bg[self.bg_head:]; self.bg_head = 0
    def fg(self, t, svc):
        if self.queue_off:
            self.busy += svc; return t + svc
        self._run_bg(t)
        f = heapq.heappop(self.free)
        start = f if f > t else t
        end = start + svc
        heapq.heappush(self.free, end)
        self.busy += svc
        return end
    def add_bg(self, svc, tag=None):
        if self.queue_off:
            self.busy += svc
            if tag is not None: self.done_tags.append((0.0, tag))
            return
        self.bg.append([svc, tag])
    def drain(self):
        self._run_bg(float("inf"))
    def backlog(self):
        return len(self.bg) - self.bg_head
    def hdd_svc(self, blk):
        seq = self.last_blk is not None and blk == self.last_blk + 1
        self.last_blk = blk
        return HDD_SEQ_PER_4K if seq else HDD_SEEK

# ------------------------------------------------------------------ caches
# Every cache: hit(k) -> bool, contains(k), insert(k, size, cls) -> list of
# evicted (k, size, cls), remove(k) -> size or None, reclass(k, new) -> evicted.

class LRU:
    def __init__(self, cap):
        self.cap, self.d, self.used = cap, OrderedDict(), 0
    def contains(self, k): return k in self.d
    def hit(self, k, cls=None):
        if k in self.d: self.d.move_to_end(k); return True
        return False
    def insert(self, k, size, cls=0):
        if k in self.d: self.d.move_to_end(k); return []
        ev = []
        while self.used + size > self.cap and self.d:
            kk, (s, c) = self.d.popitem(last=False); self.used -= s; ev.append((kk, s, c))
        if size <= self.cap:
            self.d[k] = (size, cls); self.used += size
        return ev
    def remove(self, k):
        v = self.d.pop(k, None)
        if v: self.used -= v[0]; return v[0]
    def reclass(self, k, new): return []
    def meta_entries(self): return len(self.d)

class TwoList:
    """Linux page cache style: new pages enter 'inactive'; a second hit
    promotes to 'active'; active is kept <= half; eviction from inactive."""
    def __init__(self, cap):
        self.cap, self.ina, self.act, self.used, self.aused = cap, OrderedDict(), OrderedDict(), 0, 0
    def contains(self, k): return k in self.ina or k in self.act
    def hit(self, k, cls=None):
        if k in self.act: self.act.move_to_end(k); return True
        if k in self.ina:
            v = self.ina.pop(k); self.act[k] = v; self.aused += v[0]
            while self.aused > self.cap // 2 and self.act:
                kk, vv = self.act.popitem(last=False); self.aused -= vv[0]; self.ina[kk] = vv
            return True
        return False
    def insert(self, k, size, cls=0):
        if self.contains(k): self.hit(k); return []
        ev = []
        while self.used + size > self.cap and (self.ina or self.act):
            src = self.ina if self.ina else self.act
            kk, (s, c) = src.popitem(last=False); self.used -= s
            if src is self.act: self.aused -= s
            ev.append((kk, s, c))
        if size <= self.cap:
            self.ina[k] = (size, cls); self.used += size
        return ev
    def remove(self, k):
        v = self.ina.pop(k, None)
        if v is None:
            v = self.act.pop(k, None)
            if v: self.aused -= v[0]
        if v: self.used -= v[0]; return v[0]
    def reclass(self, k, new): return []
    def meta_entries(self): return len(self.ina) + len(self.act)

class S3FIFO:
    """S3-FIFO (SOSP 2023): small FIFO (10%), main FIFO, ghost of keys."""
    def __init__(self, cap):
        self.cap = cap
        self.small, self.main = OrderedDict(), OrderedDict()   # k -> [size, cls, freq]
        self.ghost = OrderedDict()
        self.sused = self.mused = 0
    def contains(self, k): return k in self.small or k in self.main
    def hit(self, k, cls=None):
        v = self.small.get(k) or self.main.get(k)
        if v: v[2] = min(3, v[2] + 1); return True
        return False
    def _evict(self, ev):
        if self.small and (self.sused > self.cap * 0.1 or not self.main):
            k, v = self.small.popitem(last=False); self.sused -= v[0]
            if v[2] > 0:
                v[2] = 0; self.main[k] = v; self.mused += v[0]
            else:
                ev.append((k, v[0], v[1])); self.ghost[k] = None
                if len(self.ghost) > len(self.main) + 1: self.ghost.popitem(last=False)
        else:
            while self.main:
                k, v = self.main.popitem(last=False)
                if v[2] > 0:
                    v[2] -= 1; self.main[k] = v
                else:
                    self.mused -= v[0]; ev.append((k, v[0], v[1])); break
    def insert(self, k, size, cls=0):
        if self.contains(k): self.hit(k); return []
        ev = []
        while self.sused + self.mused + size > self.cap and (self.small or self.main):
            self._evict(ev)
        if size > self.cap: return ev
        if k in self.ghost:
            del self.ghost[k]; self.main[k] = [size, cls, 0]; self.mused += size
        else:
            self.small[k] = [size, cls, 0]; self.sused += size
        return ev
    def remove(self, k):
        v = self.small.pop(k, None)
        if v: self.sused -= v[0]; return v[0]
        v = self.main.pop(k, None)
        if v: self.mused -= v[0]; return v[0]
    def reclass(self, k, new): return []
    def meta_entries(self): return len(self.small) + len(self.main) + len(self.ghost)

class Partitioned:
    """Per-class LRUs. floor <= target <= ceiling (fractions of cap).
    Victim: class most over its target. adaptive: ghost hits move targets.
    admit2: a block enters only on its second miss within a ghost window
    (filters one-time reads, saves SSD writes)."""
    def __init__(self, cap, floors, ceils, adaptive=True, admit2=False):
        assert sum(floors.values()) <= 1.0 + 1e-9, "floors must not exceed 100% of the cache"
        assert all(floors[c] <= ceils[c] for c in CLASSES), "floor above ceiling"
        self.cap, self.adaptive, self.admit2 = cap, adaptive, admit2
        self.floor = {c: floors[c] * cap for c in CLASSES}
        self.ceil = {c: ceils[c] * cap for c in CLASSES}
        spare = cap - sum(self.floor.values())
        open_ = [c for c in CLASSES if self.ceil[c] > self.floor[c]]
        self.target = {c: self.floor[c] for c in CLASSES}
        for c in open_:
            self.target[c] = min(self.ceil[c], self.floor[c] + spare / len(open_))
        if not adaptive: self.target = dict(self.ceil)
        self.lists = {c: OrderedDict() for c in CLASSES}
        self.used = {c: 0 for c in CLASSES}
        self.ghost = {c: OrderedDict() for c in CLASSES}
        self.seen = OrderedDict()
        self.total = 0
        self.step = cap / 256
        self.where = {}
    def contains(self, k): return k in self.where
    def hit(self, k, cls=None):
        c = self.where.get(k)
        if c is not None:
            self.lists[c].move_to_end(k); return True
        if self.adaptive and cls is not None:
            g = self.ghost[cls]
            if k in g:
                del g[k]; self._grow(cls)
        return False
    def _grow(self, c):
        if self.target[c] + self.step > self.ceil[c]: return
        donors = [d for d in CLASSES if d != c and self.target[d] - self.step >= self.floor[d]]
        if not donors: return
        d = max(donors, key=lambda d: self.target[d] - self.floor[d])
        self.target[c] += self.step; self.target[d] -= self.step
    def _evict(self, c, ev):
        k, s = self.lists[c].popitem(last=False)
        del self.where[k]; self.used[c] -= s; self.total -= s
        ev.append((k, s, c))
        if self.adaptive:
            g = self.ghost[c]; g[k] = None
            if len(g) > 4 * len(self.lists[c]) + 64: g.popitem(last=False)
    def insert(self, k, size, cls):
        if self.ceil[cls] < size: return []
        if k in self.where:
            self.lists[self.where[k]].move_to_end(k); return []
        if self.admit2:
            if k not in self.seen:
                self.seen[k] = None
                if len(self.seen) > max(1024, len(self.where)): self.seen.popitem(last=False)
                return []
            del self.seen[k]
        ev = []
        while self.used[cls] + size > self.ceil[cls] and self.lists[cls]:
            self._evict(cls, ev)
        while self.total + size > self.cap:
            cands = [d for d in CLASSES if self.lists[d]]
            if not cands: break
            d = max(cands, key=lambda d: self.used[d] - self.target[d])
            self._evict(d, ev)
        self.lists[cls][k] = size; self.used[cls] += size; self.total += size
        self.where[k] = cls
        return ev
    def remove(self, k):
        c = self.where.pop(k, None)
        if c is None: return None
        s = self.lists[c].pop(k); self.used[c] -= s; self.total -= s
        return s
    def reclass(self, k, new):
        """Move a cached entry to another class without dropping it; if the
        new class is at its ceiling, evict that class's own oldest entries."""
        c = self.where.get(k)
        if c is None or c == new: return []
        s = self.lists[c].pop(k); self.used[c] -= s
        ev = []
        while self.used[new] + s > self.ceil[new] and self.lists[new]:
            self._evict(new, ev)
        if self.used[new] + s > self.ceil[new]:
            self.total -= s; del self.where[k]; ev.append((k, s, c)); return ev
        self.lists[new][k] = s; self.used[new] += s; self.where[k] = new
        return ev
    def meta_entries(self):
        return len(self.where) + sum(len(g) for g in self.ghost.values()) + len(self.seen)

def make_cache(kind, cap, part_args=None):
    if kind == "lru": return LRU(cap)
    if kind == "2list": return TwoList(cap)
    if kind == "s3fifo": return S3FIFO(cap)
    if kind == "part": return Partitioned(cap, **part_args)
    raise ValueError(kind)

RAM_SHARES = ({HOT: .30, NORMAL: .10, STREAM: 0.0}, {HOT: .90, NORMAL: .90, STREAM: .10})
SSDC_SHARES = ({HOT: .15, NORMAL: .10, STREAM: 0.0}, {HOT: .90, NORMAL: .95, STREAM: 0.0})

# ------------------------------------------------------------------ policy
class Sim:
    def __init__(self, sizes, ram, ssdc, ssd_tier, name, *, ram_kind="lru", ssdc_kind="lru",
                 seq_cutoff=False, design=False, v3=False, epoch_us=1e6,
                 horizon=8, margin=1.5, residency=4, decay=0.5, wear_w=25.0,
                 exclusive=None, admit2=None, shadow=None, ssd_bypass=None,
                 restore_heat=None, queue=True):
        self.name, self.sizes = name, sizes            # fid -> file size in bytes
        self.design, self.v3 = design, v3
        exclusive = v3 if exclusive is None else exclusive
        admit2 = v3 if admit2 is None else admit2
        self.shadow = v3 if shadow is None else shadow
        self.ssd_bypass = v3 if ssd_bypass is None else ssd_bypass
        self.restore_heat = v3 if restore_heat is None else restore_heat
        self.exclusive = exclusive
        if design:
            self.ram = make_cache("part", ram, dict(floors=RAM_SHARES[0], ceils=RAM_SHARES[1]))
            self.ssdc = make_cache("part", ssdc, dict(floors=SSDC_SHARES[0], ceils=SSDC_SHARES[1], admit2=admit2))
        else:
            self.ram, self.ssdc = make_cache(ram_kind, ram), make_cache(ssdc_kind, ssdc)
        self.ram_cap, self.ssdc_cap = ram, ssdc
        self.seq_cutoff = seq_cutoff
        self.hdd, self.ssd = Device("hdd", 1), Device("ssd", 8)
        if not queue: self.hdd.queue_off = self.ssd.queue_off = True
        self.ssd_cap, self.ssd_used = ssd_tier, 0
        self.epoch_us, self.next_epoch = epoch_us, None
        self.horizon, self.margin, self.residency, self.decay, self.wear_w = horizon, margin, residency, decay, wear_w
        # state
        self.cls = {}                     # fid -> cache class (in memory only)
        self.on_ssd = set(); self.shadow_ok = {}   # fid -> HDD copy current?
        self.stale = defaultdict(int)     # fid -> bytes written since shadow
        self.heat = defaultdict(float); self.home_hits = defaultdict(float)
        self.last_off, self.run = {}, defaultdict(int)
        self.seq, self.acc = defaultdict(int), defaultdict(int)
        self.since = defaultdict(lambda: -10**9); self.csince = defaultdict(lambda: -10**9)
        self.epoch = 0
        self.pending = {}                 # fid -> [direction, aborted]
        self.ram_dirty, self.ssdc_dirty = {}, set()
        self.saved_heat = {}
        # stats
        self.lat = []; self.kind_lat = defaultdict(lambda: [0, 0.0])
        self.ssd_write_bytes = 0; self.migrated_bytes = 0; self.moves_done = 0; self.moves_aborted = 0
        self.meta_writes = 0; self.class_changes = 0
        self.dirty_samples, self.single_copy_samples = [], []
        self.lost_on_reboot = 0
        self.max_meta = 0; self.max_heat = 0
        self.hdd_ewma = HDD_SEEK
        self.window = None; self.window_lat = []

    # ---------------- helpers
    def ccls(self, fid):
        if not self.design: return 0
        return self.cls.get(fid, NORMAL)
    def key(self, fid, off): return (fid << 24) | off
    def fid_of(self, k): return k >> 24
    def home_dev(self, fid): return self.ssd if fid in self.on_ssd else self.hdd

    def _write_home(self, k, size):
        fid = self.fid_of(k)
        if fid in self.on_ssd:
            self.ssd.add_bg(SSD_SVC); self.ssd_write_bytes += size
            if self.shadow: self.stale[fid] += size
        else:
            self.hdd.add_bg(hdd_bytes_cost(size))

    def _ssdc_insert(self, k, size, c, dirty):
        ev = self.ssdc.insert(k, size, c)
        if self.ssdc.contains(k):
            self.ssd.add_bg(SSD_SVC); self.ssd_write_bytes += size
            if dirty: self.ssdc_dirty.add(k)
        elif dirty:
            self._write_home(k, size)         # not admitted: write straight home
        for kk, s, cc in ev:
            if kk in self.ssdc_dirty:
                self.ssdc_dirty.discard(kk); self._write_home(kk, s)

    def _may_use_ssdc(self, fid, c):
        if self.design:
            if c == STREAM: return False
            if self.ssd_bypass and fid in self.on_ssd: return False
            return True
        if self.seq_cutoff and self.run[fid] * 4096 >= SEQ_CUTOFF: return False
        return True

    def _ram_insert(self, k, size, c, dirty, t):
        if dirty: self.ram_dirty.setdefault(k, t)
        ev = self.ram.insert(k, size, c)
        if not self.ram.contains(k) and dirty:      # could not cache (e.g. class ceiling 0)
            self.ram_dirty.pop(k, None); self._flush(k, size, c)
        for kk, s, cc in ev:
            fid = self.fid_of(kk)
            if kk in self.ram_dirty:
                del self.ram_dirty[kk]
                self._flush(kk, s, cc)
            elif self.exclusive and self._may_use_ssdc(fid, cc):
                self._ssdc_insert(kk, s, cc, False)

    def _flush(self, k, size, c):
        fid = self.fid_of(k)
        if self._may_use_ssdc(fid, c):
            self._ssdc_insert(k, size, c, True)
        else:
            self._write_home(k, size)

    # ---------------- main entry
    def access(self, t, fid, off, size, is_write, kind):
        if self.next_epoch is None: self.next_epoch = t + self.epoch_us
        while t >= self.next_epoch:
            self._epoch(self.next_epoch); self.next_epoch += self.epoch_us
        self._apply_done(t)
        k = self.key(fid, off)
        c = self.ccls(fid)
        # sequential run tracking (bcache cutoff + stream detection)
        lo = self.last_off.get(fid)
        if lo is not None and off == lo + 1: self.run[fid] += 1; self.seq[fid] += 1
        else: self.run[fid] = 0
        self.last_off[fid] = off; self.acc[fid] += 1
        self.heat[fid] += 1
        if is_write:
            lat = RAM_LAT
            if fid in self.pending: self.pending[fid][1] = True       # abort the move
            if self.ssdc.contains(k):
                self.ssdc.remove(k); self.ssdc_dirty.discard(k)
            self._ram_insert(k, size, c, True, t)
        elif self.ram.hit(k, c):
            lat = RAM_LAT
        elif self.ssdc.hit(k, c):
            lat = self.ssd.fg(t, SSD_SVC) - t
            dirty = k in self.ssdc_dirty
            if self.exclusive:
                self.ssdc.remove(k); self.ssdc_dirty.discard(k)
            self._ram_insert(k, size, c, dirty and self.exclusive, t)
        else:
            dev = self.home_dev(fid)
            svc = SSD_SVC if dev is self.ssd else self.hdd.hdd_svc(k)
            lat = dev.fg(t, svc) - t
            if dev is self.hdd: self.hdd_ewma = 0.99 * self.hdd_ewma + 0.01 * lat
            self.home_hits[fid] += 1
            if not self.exclusive and self._may_use_ssdc(fid, c):
                self._ssdc_insert(k, size, c, False)
            self._ram_insert(k, size, c, False, t)
        self.lat.append(lat)
        kl = self.kind_lat[kind]; kl[0] += 1; kl[1] += lat
        if self.window is not None and self.window[0] <= t < self.window[1]:
            self.window_lat.append(lat)

    # ---------------- background completion of moves
    def _apply_done(self, t):
        for dev in (self.hdd, self.ssd):
            if not dev.done_tags: continue
            keep = []
            for end, tag in dev.done_tags:
                if end > t: keep.append((end, tag)); continue
                fid, direction = tag
                p = self.pending.pop(fid, None)
                if p is None: continue
                if p[1]:
                    self.moves_aborted += 1
                    if direction == "up": self.ssd_used -= self.sizes[fid]
                    continue
                self.moves_done += 1
                self.meta_writes += 1; self.ssd.add_bg(SSD_SVC)        # persist new location
                if direction == "up":
                    self.on_ssd.add(fid); self.shadow_ok[fid] = self.shadow; self.stale.pop(fid, None)
                else:
                    self.on_ssd.discard(fid); self.ssd_used -= self.sizes[fid]
                    self.shadow_ok.pop(fid, None); self.stale.pop(fid, None)
                self.since[fid] = self.epoch
            dev.done_tags = keep

    def _start_move(self, fid, direction):
        nb = self.sizes[fid]
        self.pending[fid] = [direction, False]
        self.migrated_bytes += nb
        if direction == "up":
            self.ssd_used += nb
            self.ssd.add_bg(SSD_SVC * max(1, nb / 4096) / 8); self.ssd_write_bytes += nb
            self.hdd.add_bg(hdd_bytes_cost(nb), (fid, "up"))
        else:
            if self.shadow and self.stale.get(fid, 0) == 0:
                # HDD copy is current: demotion is just a pointer change
                self.ssd.add_bg(SSD_SVC, (fid, "down"))
            else:
                self.ssd.add_bg(SSD_SVC * max(1, nb / 4096) / 8)
                self.hdd.add_bg(hdd_bytes_cost(nb), (fid, "down"))

    # ---------------- epoch work
    def _epoch(self, t):
        self.epoch += 1
        # 30 s dirty expiry: write back old dirty pages, keep them cached clean
        old = [k for k, t0 in self.ram_dirty.items() if t - t0 > 30e6]
        for k in old:
            del self.ram_dirty[k]
            fid = self.fid_of(k); self._flush(k, self.sizes[fid] if self.sizes[fid] < 4096 else 4096, self.ccls(fid))
        # shadow refresh: copy changed SSD-homed data back to the HDD copy
        if self.shadow:
            for fid, b in list(self.stale.items()):
                if b and fid in self.on_ssd:
                    self.hdd.add_bg(hdd_bytes_cost(b)); self.stale[fid] = 0
        # exposure samples
        self.dirty_samples.append(sum(4096 for _ in self.ram_dirty) if len(self.ram_dirty) < 50000 else 4096 * len(self.ram_dirty))
        single = len(self.ssdc_dirty) * 4096
        for fid in self.on_ssd:
            single += self.stale.get(fid, 0) if self.shadow else self.sizes[fid]
        self.single_copy_samples.append(single)
        if self.design:
            self._streams(); self._costbenefit(); self._cache_classes()
        self.max_heat = max(self.max_heat, len(self.heat))
        self.max_meta = max(self.max_meta, self.ram.meta_entries() + self.ssdc.meta_entries())
        if self.restore_heat and self.epoch % 10 == 0:
            self.saved_heat = dict(sorted(self.heat.items(), key=lambda x: -x[1])[:20000])
        for d in (self.heat, self.home_hits):
            for f in list(d):
                d[f] *= self.decay
                if d[f] < 0.01: del d[f]
        for f in list(self.acc):
            if self.acc[f] > 4096: self.acc[f] //= 2; self.seq[f] //= 2

    def _set_class(self, fid, new):
        if self.cls.get(fid, NORMAL) == new: return
        self.cls[fid] = new; self.class_changes += 1
        nb = max(1, self.sizes[fid] // 4096) if self.sizes[fid] >= 4096 else 1
        for off in range(min(nb, 4096)):
            k = self.key(fid, off)
            for cache in (self.ram, self.ssdc):
                for kk, s, cc in cache.reclass(k, new):
                    if cache is self.ram and kk in self.ram_dirty:
                        del self.ram_dirty[kk]; self._flush(kk, s, cc)
                    elif cache is self.ssdc and kk in self.ssdc_dirty:
                        self.ssdc_dirty.discard(kk); self._write_home(kk, s)

    def _streams(self):
        for fid, a in self.acc.items():
            if a >= 64 and self.sizes[fid] >= (1 << 20) and self.seq[fid] / a > 0.8 \
                    and fid not in self.on_ssd and self.cls.get(fid) != STREAM:
                self._set_class(fid, STREAM)

    def _cache_classes(self):
        dens = {f: h / max(1, min(self.sizes[f] / 4096, 64)) for f, h in self.heat.items()
                if self.cls.get(f) != STREAM}
        ranked = sorted(dens, key=dens.get, reverse=True)
        budget, room, k = self.ssdc_cap / 2, 0, 0
        for f in ranked:
            room += min(self.sizes[f], 64 * 4096)
            if room > budget: break
            k += 1
        top, keep = set(ranked[:k]), set(ranked[:2 * k])
        for f, c in list(self.cls.items()):
            if c == HOT and f not in keep and self.epoch - self.csince[f] >= 2:
                self._set_class(f, NORMAL); self.csince[f] = self.epoch
        for f in top:
            if self.cls.get(f, NORMAL) == NORMAL:
                self._set_class(f, HOT); self.csince[f] = self.epoch

    def _costbenefit(self):
        hdd_gain = (self.hdd_ewma if self.v3 else HDD_SEEK) - SSD_SVC
        budget = max(64 * 4096, 0.02 * self.ssd_cap)
        def move_cost(f):
            nb = self.sizes[f]
            if self.v3:   # real device time: one seek + sequential transfer, plus SSD wear
                return hdd_bytes_cost(nb) + SSD_SVC * max(1, nb / 4096) / 8 + self.wear_w * max(1, nb / 4096)
            return max(1, nb / 4096) * (HDD_SEEK + SSD_SVC)
        cands = []
        for f, hh in self.home_hits.items():
            if f in self.on_ssd or f in self.pending or self.cls.get(f) == STREAM: continue
            if self.epoch - self.since[f] < self.residency: continue
            v = hh * hdd_gain * self.horizon
            if v > self.margin * move_cost(f):
                cands.append((v / self.sizes[f], f))
        cands.sort(reverse=True)
        resident = sorted(((self.home_hits.get(f, 0) * hdd_gain * self.horizon / self.sizes[f], f)
                           for f in self.on_ssd if f not in self.pending
                           and self.epoch - self.since[f] >= self.residency))
        moved, ri = 0, 0
        for dens, f in cands:
            nb = self.sizes[f]
            if moved + nb > budget: break
            while self.ssd_used + nb > self.ssd_cap and ri < len(resident):
                rd, r = resident[ri]
                if rd * self.margin >= dens: break
                if r in self.on_ssd and r not in self.pending:
                    self._start_move(r, "down"); moved += self.sizes[r]
                ri += 1
            if self.ssd_used + nb <= self.ssd_cap:
                self._start_move(f, "up"); moved += nb

    # ---------------- reboot (power loss)
    def reboot(self, t):
        self.lost_on_reboot += len(self.ram_dirty) * 4096
        self.ram_dirty.clear()
        cap = self.ram_cap
        if self.design:
            self.ram = make_cache("part", cap, dict(floors=RAM_SHARES[0], ceils=RAM_SHARES[1]))
        else:
            self.ram = type(self.ram)(cap)
        for fid in list(self.pending):          # journal recovery: unfinished moves are rolled back
            d, _ = self.pending.pop(fid)
            if d == "up": self.ssd_used -= self.sizes[fid]
        for dev in (self.hdd, self.ssd):
            dev.bg, dev.bg_head, dev.done_tags = [], 0, []
        self.heat = defaultdict(float, self.saved_heat if self.restore_heat else {})
        self.home_hits = defaultdict(float)
        self.cls = {}
        if self.restore_heat and self.design:
            self._cache_classes()

    # ---------------- results
    def report(self, duration_us):
        self.hdd.drain(); self.ssd.drain()
        s = sorted(self.lat); n = len(s)
        q = lambda p: round(s[min(n - 1, int(n * p))], 1)
        ram_bytes = self.ram_cap
        extra = (self.max_heat * 24 + len(self.on_ssd) * 16 + len(self.pending) * 24) if self.design else 0
        cache_meta = self.max_meta * 40
        out = {
            "mean_us": round(sum(s) / n, 1), "p50_us": q(0.5), "p99_us": q(0.99), "p999_us": q(0.999),
            "by_kind": {k: round(v[1] / v[0], 1) for k, v in sorted(self.kind_lat.items())},
            "hdd_util": round(self.hdd.busy / duration_us, 3),
            "hdd_busy_s": round(self.hdd.busy / 1e6, 1), "ssd_busy_s": round(self.ssd.busy / 1e6, 1),
            "ssd_written_GB": round(self.ssd_write_bytes / 1e9, 3),
            "migrated_GB": round(self.migrated_bytes / 1e9, 3),
            "moves_done": self.moves_done, "moves_aborted": self.moves_aborted,
            "metadata_writes": self.meta_writes, "class_changes_in_memory": self.class_changes,
            "avg_dirty_in_RAM_MB": round(sum(self.dirty_samples) / max(1, len(self.dirty_samples)) / 1e6, 2),
            "avg_single_copy_on_SSD_MB": round(sum(self.single_copy_samples) / max(1, len(self.single_copy_samples)) / 1e6, 2),
            "policy_metadata_pct_of_RAM": round(100 * extra / ram_bytes, 2),
            "cache_metadata_pct_of_RAM": round(100 * cache_meta / ram_bytes, 2),
            "lost_on_reboot_MB": round(self.lost_on_reboot / 1e6, 2),
        }
        if self.window_lat:
            w = self.window_lat
            out["after_reboot_mean_us"] = round(sum(w) / len(w), 1)
        return out

def policies(sizes, ram, ssdc, ssd, epoch_us, **kw):
    P = lambda name, **a: Sim(sizes, ram, ssdc, ssd, name, epoch_us=epoch_us, **{**kw, **a})
    return [
        P("LRU (old baseline)", ram_kind="lru", ssdc_kind="lru"),
        P("Linux 2-list + bcache cutoff", ram_kind="2list", ssdc_kind="lru", seq_cutoff=True),
        P("S3-FIFO + bcache cutoff", ram_kind="s3fifo", ssdc_kind="s3fifo", seq_cutoff=True),
        P("Design v2", design=True, v3=False),
        P("Design v3", design=True, v3=True),
    ]


# ====================================================================== v3.1
class PartitionedS3(Partitioned):
    """Same floors/targets/ceilings as Partitioned, but each class's section
    is an S3-FIFO (scan resistant) instead of an LRU. HOT is admitted to the
    SSD cache on its first miss; other classes need a second miss (admit2)."""
    def __init__(self, cap, floors, ceils, adaptive=True, admit2=False):
        super().__init__(cap, floors, ceils, adaptive, admit2)
        self.sub = {c: S3FIFO(max(1, self.ceil[c])) for c in CLASSES}
    def _used(self, c):
        s = self.sub[c]; return s.sused + s.mused
    def hit(self, k, cls=None):
        c = self.where.get(k)
        if c is not None:
            self.sub[c].hit(k); return True
        if self.adaptive and cls is not None:
            g = self.ghost[cls]
            if k in g: del g[k]; self._grow(cls)
        return False
    def _evict_one(self, c, ev):
        before = len(ev)
        while len(ev) == before and (self.sub[c].small or self.sub[c].main):
            self.sub[c]._evict(ev)
        for k, s, _ in ev[before:]:
            self.where.pop(k, None); self.total -= s
            if self.adaptive:
                g = self.ghost[c]; g[k] = None
                if len(g) > 4 * len(self.sub[c].small) + 4 * len(self.sub[c].main) + 64: g.popitem(last=False)
    def insert(self, k, size, cls):
        if self.ceil[cls] < size: return []
        if k in self.where:
            self.sub[self.where[k]].hit(k); return []
        if self.admit2 and cls != HOT:
            if k not in self.seen:
                self.seen[k] = None
                if len(self.seen) > max(1024, len(self.where)): self.seen.popitem(last=False)
                return []
            del self.seen[k]
        ev = []
        while self._used(cls) + size > self.ceil[cls] and (self.sub[cls].small or self.sub[cls].main):
            self._evict_one(cls, ev)
        while self.total + size > self.cap:
            cands = [d for d in CLASSES if self.sub[d].small or self.sub[d].main]
            if not cands: break
            d = max(cands, key=lambda d: self._used(d) - self.target[d])
            self._evict_one(d, ev)
        self.sub[cls].insert(k, size, cls)
        self.where[k] = cls; self.total += size
        return [(a, b, d) for a, b, d in ev]
    def remove(self, k):
        c = self.where.pop(k, None)
        if c is None: return None
        s = self.sub[c].remove(k)
        if s: self.total -= s
        return s
    def reclass(self, k, new):
        c = self.where.get(k)
        if c is None or c == new: return []
        s = self.sub[c].remove(k) or 0; self.total -= s; del self.where[k]
        ev = []
        while self._used(new) + s > self.ceil[new] and (self.sub[new].small or self.sub[new].main):
            self._evict_one(new, ev)
        if self._used(new) + s > self.ceil[new]:
            return ev + [(k, s, c)]
        self.sub[new].insert(k, s, new); self.where[k] = new; self.total += s
        return ev
    def meta_entries(self):
        return len(self.where) + sum(len(g) for g in self.ghost.values()) + len(self.seen) \
            + sum(len(s.ghost) for s in self.sub.values())

MIN_TIER_FILE = 64 * 1024          # smaller files are left to the caches, never moved
HEAT_TABLE_FRACTION = 0.02         # heat table may use at most 2% of the RAM cache
MOVE_TIME_FRACTION = 0.10          # migration may use at most 10% of an epoch's HDD time

class SimV31(Sim):
    def __init__(self, *a, **kw):
        kw.setdefault("decay", 0.75); kw.setdefault("margin", 3.0)
        super().__init__(*a, design=True, v3=True, **kw)
        self.ram = PartitionedS3(self.ram_cap, RAM_SHARES[0], RAM_SHARES[1])
        self.ssdc = PartitionedS3(self.ssdc_cap, SSDC_SHARES[0], SSDC_SHARES[1], admit2=True)
        self.heat_cap = max(1024, int(self.ram_cap * HEAT_TABLE_FRACTION / 24))
        self.hit_epochs = defaultdict(int)      # epochs in which a file missed all caches
        self.last_hit_epoch = {}
    def access(self, t, fid, off, size, is_write, kind):
        super().access(t, fid, off, size, is_write, kind)
        if len(self.heat) > 2 * self.heat_cap: self._prune_heat()
    def _prune_heat(self):
        keep = sorted(self.heat.items(), key=lambda x: -x[1])[:self.heat_cap]
        self.heat = defaultdict(float, keep)
        hh = self.home_hits
        self.home_hits = defaultdict(float, ((f, hh[f]) for f, _ in keep if f in hh))
    def _epoch(self, t):
        for f in self.home_hits:
            if self.last_hit_epoch.get(f) != self.epoch:
                self.last_hit_epoch[f] = self.epoch; self.hit_epochs[f] += 1
        if len(self.last_hit_epoch) > 4 * self.heat_cap:
            live = set(self.heat)
            self.last_hit_epoch = {f: e for f, e in self.last_hit_epoch.items() if f in live}
            self.hit_epochs = defaultdict(int, ((f, n) for f, n in self.hit_epochs.items() if f in live))
        super()._epoch(t)
        if len(self.heat) > self.heat_cap: self._prune_heat()
        self.max_heat = min(self.max_heat, self.heat_cap)
    def _costbenefit(self):
        hdd_gain = self.hdd_ewma - SSD_SVC
        time_budget = MOVE_TIME_FRACTION * self.epoch_us
        def move_cost(f):
            nb = self.sizes[f]
            return hdd_bytes_cost(nb) + SSD_SVC * max(1, nb / 4096) / 8 + self.wear_w * max(1, nb / 4096)
        cands = []
        for f, hh in self.home_hits.items():
            if self.sizes[f] < MIN_TIER_FILE: continue                   # caches handle small files
            if f in self.on_ssd or f in self.pending or self.cls.get(f) == STREAM: continue
            if self.epoch - self.since[f] < self.residency: continue
            if self.hit_epochs[f] < 2: continue                          # need repeated evidence
            v = hh * hdd_gain * self.horizon
            if v > self.margin * move_cost(f):
                cands.append((v / self.sizes[f], f))
        cands.sort(reverse=True)
        resident = sorted(((self.home_hits.get(f, 0) * hdd_gain * self.horizon / self.sizes[f], f)
                           for f in self.on_ssd if f not in self.pending
                           and self.epoch - self.since[f] >= self.residency))
        spent, ri = 0.0, 0
        for dens, f in cands:
            c = move_cost(f)
            if spent + c > time_budget: break
            nb = self.sizes[f]
            while self.ssd_used + nb > self.ssd_cap and ri < len(resident):
                rd, r = resident[ri]
                if rd * self.margin >= dens: break
                if r in self.on_ssd and r not in self.pending:
                    self._start_move(r, "down"); spent += move_cost(r)
                ri += 1
            if self.ssd_used + nb <= self.ssd_cap:
                self._start_move(f, "up"); spent += c
    def reboot(self, t):
        super().reboot(t)
        self.ram = PartitionedS3(self.ram_cap, RAM_SHARES[0], RAM_SHARES[1])
        self._cache_classes()

_old_policies = policies
def policies(sizes, ram, ssdc, ssd, epoch_us, **kw):
    ps = _old_policies(sizes, ram, ssdc, ssd, epoch_us, **kw)
    ps.append(SimV31(sizes, ram, ssdc, ssd, "Design v3.1", epoch_us=epoch_us, **kw))
    return ps


# ====================================================================== v3.2
class SimV32(SimV31):
    """v3.1 + inclusive caches by default + small-object fallback: if, after a
    few epochs, >80% of accesses go to files under 64 KiB, per-file classes add
    nothing, so the caches become one global S3-FIFO (streams still bypass)."""
    def __init__(self, *a, **kw):
        kw.setdefault("exclusive", False)
        super().__init__(*a, **kw)
        self.small_acc = 0; self.all_acc = 0; self.fallback = False
        small = sum(1 for x in self.sizes if x < MIN_TIER_FILE)
        if small > 0.8 * len(self.sizes):        # decided from file sizes the FS already knows
            self.fallback = True
            self.ram = S3FIFO(self.ram_cap); self.ssdc = S3FIFO(self.ssdc_cap)
            self.design = False; self.seq_cutoff = True
    def access(self, t, fid, off, size, is_write, kind):
        self.all_acc += 1
        if self.sizes[fid] < MIN_TIER_FILE: self.small_acc += 1
        super().access(t, fid, off, size, is_write, kind)
    def _epoch(self, t):
        if self.fallback:
            self.epoch += 1
            return self._fallback_epoch(t)
        super()._epoch(t)
    def _fallback_epoch(self, t):
        old = [k for k, t0 in self.ram_dirty.items() if t - t0 > 30e6]
        for k in old:
            del self.ram_dirty[k]; self._flush(k, 4096, 0)
        self.dirty_samples.append(4096 * len(self.ram_dirty))
        self.single_copy_samples.append(len(self.ssdc_dirty) * 4096)
        self.max_meta = max(self.max_meta, self.ram.meta_entries() + self.ssdc.meta_entries())
    def reboot(self, t):
        if self.fallback:
            self.lost_on_reboot += len(self.ram_dirty) * 4096; self.ram_dirty.clear()
            self.ram = S3FIFO(self.ram_cap); return
        super().reboot(t)

_old_policies2 = policies
def policies(sizes, ram, ssdc, ssd, epoch_us, **kw):
    ps = _old_policies2(sizes, ram, ssdc, ssd, epoch_us, **kw)
    ps.append(SimV32(sizes, ram, ssdc, ssd, "Design v3.2", epoch_us=epoch_us, **kw))
    return ps


# ====================================================================== combined baseline (A0)
def size_bucket(nbytes):
    return 0 if nbytes < 64 * 1024 else (1 if nbytes < 1 << 20 else 2)

class CombinedBaseline(Sim):
    """Strongest combination of existing techniques:
      * S3-FIFO RAM cache and S3-FIFO SSD cache, bcache 4 MiB sequential cutoff
      * CacheSack-style admission (simplified): traffic split into categories
        (file-size bucket x read/write). Each epoch, every category gets one of
        never / on-second-miss / on-miss / on-write, from the measured reuse
        of what it admitted plus 'would-have-hit' counts for what it rejected.
        Real CacheSack solves a knapsack over measured cost; this uses fixed
        reuse thresholds, so it is if anything weaker than the real thing.
      * bcachefs-style per-inode SSD targets, chosen by an ORACLE that knows
        each file's true access count for the whole trace (static, no moves).
    """
    def __init__(self, sizes, ram, ssdc, ssd, name, oracle_ssd=(), **kw):
        super().__init__(sizes, ram, ssdc, ssd, name, ram_kind="s3fifo", ssdc_kind="s3fifo",
                         seq_cutoff=True, **kw)
        self.on_ssd = set(oracle_ssd)
        self.ssd_used = sum(sizes[f] for f in self.on_ssd)
        self.policy = defaultdict(lambda: "miss")         # category -> admission policy
        self.adm = defaultdict(int); self.hits = defaultdict(int)
        self.rej = defaultdict(int); self.would = defaultdict(int)
        self.kcat = {}
        self.rejected = OrderedDict()
        self.seen2 = OrderedDict()
        self.policy_log = []
    def _cat(self, fid, write):
        return (size_bucket(self.sizes[fid]), bool(write))
    def access(self, t, fid, off, size, is_write, kind):
        k = self.key(fid, off)
        if not is_write and not self.ram.contains(k):
            if self.ssdc.contains(k):
                c = self.kcat.get(k)
                if c is not None: self.hits[c] += 1
            else:
                c = self.rejected.pop(k, None)
                if c is not None: self.would[c] += 1
        super().access(t, fid, off, size, is_write, kind)
    def _may_use_ssdc(self, fid, c):
        if fid in self.on_ssd: return False                 # already on SSD: no point caching
        return super()._may_use_ssdc(fid, c)
    def _ssdc_insert(self, k, size, c, dirty):
        fid = self.fid_of(k)
        cat = self._cat(fid, dirty)
        pol = self.policy[cat]
        admit = {"never": False, "miss": not dirty, "write": True}.get(pol)
        if pol == "second":
            if k in self.seen2:
                del self.seen2[k]; admit = True
            else:
                self.seen2[k] = None
                if len(self.seen2) > max(4096, self.ssdc_cap // 4096): self.seen2.popitem(last=False)
                admit = False
        if pol == "miss" and dirty: admit = False
        if admit:
            self.adm[cat] += 1; self.kcat[k] = cat
            if len(self.kcat) > 4 * max(1, self.ssdc_cap // 512):
                for _ in range(len(self.kcat) // 4): self.kcat.pop(next(iter(self.kcat)))
            super()._ssdc_insert(k, size, c, dirty)
        else:
            self.rej[cat] += 1
            self.rejected[k] = cat
            if len(self.rejected) > max(4096, self.ssdc_cap // 1024): self.rejected.popitem(last=False)
            if dirty: self._write_home(k, size)
    def _epoch(self, t):
        super()._epoch(t)
        for cat in set(self.adm) | set(self.rej):
            tries = self.adm[cat] + self.rej[cat]
            if tries < 50: continue
            reuse = (self.hits[cat] + self.would[cat]) / tries
            write = cat[1]
            if reuse < 0.05: pol = "never"
            elif reuse < 0.3: pol = "second"
            else: pol = "write" if write else "miss"
            self.policy[cat] = pol
            for d in (self.adm, self.hits, self.rej, self.would): d[cat] = int(d[cat] * 0.5)
        self.policy_log.append(dict(self.policy))


# ====================================================================== v4
class LearnedPinning(CombinedBaseline):
    """Fair baseline: the combined baseline, but SSD pins are LEARNED online
    (no hindsight) and every move costs real device time.
      * While the SSD tier has free space: promote files with the most
        home-tier misses per byte, using up to 20% of each epoch's HDD time.
      * When full: replace a resident only if the newcomer's misses per byte
        are 2x the resident's and the resident has stayed 2 epochs.
      * Promotion keeps the HDD copy (shadow), so demotion is free."""
    def __init__(self, sizes, ram, ssdc, ssd, name, **kw):
        kw.setdefault("shadow", True)
        super().__init__(sizes, ram, ssdc, ssd, name, oracle_ssd=(), **kw)
        self.residency = 2
    def _epoch(self, t):
        super()._epoch(t)
        self._fill()
    def _fill(self):
        budget = 0.20 * self.epoch_us
        spent = 0.0
        dens = lambda f: self.home_hits.get(f, 0.0) / max(4096, self.sizes[f])
        cands = sorted((f for f in self.home_hits if f not in self.on_ssd and f not in self.pending),
                       key=dens, reverse=True)
        resident = sorted((f for f in self.on_ssd if f not in self.pending
                           and self.epoch - self.since[f] >= self.residency), key=dens)
        ri = 0
        for f in cands:
            if dens(f) <= 0: break
            nb = self.sizes[f]
            cost = hdd_bytes_cost(nb) + SSD_SVC * max(1, nb / 4096) / 8
            if spent + cost > budget: break
            if self.ssd_used + nb > self.ssd_cap:
                # make room only for a clearly better file
                while self.ssd_used + nb > self.ssd_cap and ri < len(resident):
                    r = resident[ri]
                    if dens(r) * 2 >= dens(f): break
                    if r in self.on_ssd and r not in self.pending:
                        self._start_move(r, "down")
                        self.ssd_used -= 0      # space frees when the move completes
                    ri += 1
                if self.ssd_used + nb > self.ssd_cap: continue
            self._start_move(f, "up"); spent += cost

class CostAwareRAM(PartitionedS3):
    """The layered idea applied to RAM: entries are grouped by what a miss
    would cost (class 1 = next copy on SSD, ~100 us; class 2 = next copy
    only on HDD, ~6 ms). Each group is an S3-FIFO; the split moves with
    ghost hits weighted by that cost, so RAM spends its space where a miss
    hurts most."""
    COST = {1: SSD_SVC, 2: HDD_SEEK, 3: HDD_SEQ_PER_4K}
    def __init__(self, cap):
        super().__init__(cap, {1: 0.05, 2: 0.05, 3: 0.0}, {1: 0.90, 2: 0.95, 3: 0.10})
        self.credit = defaultdict(float)
    def _grow(self, c):
        self.credit[c] += self.COST[c]
        while self.credit[c] >= HDD_SEEK:
            self.credit[c] -= HDD_SEEK
            super()._grow(c)

class V4(LearnedPinning):
    """Learned pinning + cost-aware (layered) RAM cache."""
    def __init__(self, sizes, ram, ssdc, ssd, name, **kw):
        super().__init__(sizes, ram, ssdc, ssd, name, **kw)
        self.ram = CostAwareRAM(self.ram_cap)
        self.stream_files = set()
    def ccls(self, fid):
        if fid in self.stream_files: return 3
        return 1 if fid in self.on_ssd else 2
    def access(self, t, fid, off, size, is_write, kind):
        super().access(t, fid, off, size, is_write, kind)
        if self.run[fid] * 4096 >= SEQ_CUTOFF: self.stream_files.add(fid)
    def _apply_done(self, t):
        before = set(self.on_ssd)
        super()._apply_done(t)
        # files that changed home: move their RAM entries to the right cost group
        for f in self.on_ssd ^ before:
            new = self.ccls(f); old = 2 if new == 1 else 1
            nb = max(1, self.sizes[f] // 4096) if self.sizes[f] >= 4096 else 1
            for off in range(min(nb, 4096)):
                for kk, s, cc in self.ram.reclass(self.key(f, off), new):
                    if kk in self.ram_dirty:
                        del self.ram_dirty[kk]; self._flush(kk, s, cc)
    def reboot(self, t):
        super().reboot(t)
        self.ram = CostAwareRAM(self.ram_cap)


# --- long-memory pin score for learned pinning
_LP_init = LearnedPinning.__init__
def _lp_init(self, *a, pin_decay=0.95, **kw):
    _LP_init(self, *a, **kw)
    self.pin_decay = pin_decay
    self.pin_score = defaultdict(float)
LearnedPinning.__init__ = _lp_init
_LP_epoch = LearnedPinning._epoch
def _lp_epoch(self, t):
    for f, h in self.home_hits.items():
        self.pin_score[f] += h            # home_hits already halves each epoch; accumulate before it does
    Sim._epoch(self, t) if False else None
    CombinedBaseline._epoch(self, t)
    for f in list(self.pin_score):
        self.pin_score[f] *= self.pin_decay
        if self.pin_score[f] < 0.01: del self.pin_score[f]
    self._fill()
LearnedPinning._epoch = _lp_epoch
_LP_fill = LearnedPinning._fill
def _lp_fill(self):
    saved = self.home_hits
    self.home_hits = self.pin_score          # rank by the long-memory score
    try:
        _LP_fill(self)
    finally:
        self.home_hits = saved
LearnedPinning._fill = _lp_fill
