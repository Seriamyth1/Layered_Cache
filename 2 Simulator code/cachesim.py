"""Trace-driven simulator for inode-class layered caching.

Layers: RAM page cache -> SSD cache -> home tier (SSD or HDD).
Latencies in microseconds (rough, typical 4 KiB block costs).
"""
import random
from collections import OrderedDict, defaultdict

LAT = {"ram": 0.5, "ssdc": 80.0, "ssd": 100.0, "hdd": 6000.0}

# ----------------------------------------------------------------- caches
class LRU:
    """Single shared LRU."""
    def __init__(self, cap):
        self.cap, self.d = cap, OrderedDict()
        self.evictions = 0
    def hit(self, blk, cls):
        if blk in self.d:
            self.d.move_to_end(blk); return True
        return False
    def insert(self, blk, cls):
        if self.cap <= 0: return
        if blk in self.d:
            self.d.move_to_end(blk); return
        if len(self.d) >= self.cap:
            self.d.popitem(last=False); self.evictions += 1
        self.d[blk] = cls
    def drop(self, blk):
        self.d.pop(blk, None)

class ClassPartitioned:
    """Per-class LRUs with floor/ceiling; idle space is lent out.
    floors/ceils: dict cls -> blocks. A class at its ceiling evicts its own;
    otherwise the victim comes from the class most over its floor."""
    def __init__(self, cap, floors, ceils):
        self.cap, self.floors, self.ceils = cap, floors, ceils
        self.lists = defaultdict(OrderedDict)
        self.used = defaultdict(int)
        self.total = 0
        self.evictions = 0
        self.borrow_evictions = 0   # evictions forced on another class
    def hit(self, blk, cls):
        l = self.lists[cls]
        if blk in l:
            l.move_to_end(blk); return True
        return False
    def _evict_from(self, c):
        self.lists[c].popitem(last=False)
        self.used[c] -= 1; self.total -= 1; self.evictions += 1
    def insert(self, blk, cls):
        ceil = self.ceils.get(cls, self.cap)
        if ceil <= 0: return
        l = self.lists[cls]
        if blk in l:
            l.move_to_end(blk); return
        if self.used[cls] >= ceil:
            self._evict_from(cls)
        elif self.total >= self.cap:
            # victim: class furthest over its floor (excluding self if at/below floor)
            best, over = None, 0
            for c, u in self.used.items():
                o = u - self.floors.get(c, 0)
                if u > 0 and o > over and c != cls:
                    best, over = c, o
            if best is None:
                if self.used[cls] > 0: best = cls
                else:
                    best = max(self.used, key=lambda c: self.used[c])
            if best != cls: self.borrow_evictions += 1
            self._evict_from(best)
        l[blk] = cls
        self.used[cls] += 1; self.total += 1
    def drop(self, blk, cls=None):
        for c, l in self.lists.items():
            if blk in l:
                del l[blk]; self.used[c] -= 1; self.total -= 1; return
    def reclass(self, blks, old, new):
        """Move cached blocks of a file from one class list to another."""
        lo, ln = self.lists[old], self.lists[new]
        for b in blks:
            if b in lo:
                del lo[b]; self.used[old] -= 1
                ln[b] = new; self.used[new] += 1

# ----------------------------------------------------------------- files
class FS:
    def __init__(self):
        self.files = []          # (fid, nblocks, cls, kind)
        self.block0 = []
        self.next_blk = 0
    def add(self, nblocks, cls, kind):
        fid = len(self.files)
        self.files.append([fid, nblocks, cls, kind])
        self.block0.append(self.next_blk)
        self.next_blk += nblocks
        return fid
    def blk(self, fid, off):
        return self.block0[fid] + off
    def meta_blk(self, fid):
        # one metadata block per 16 inodes, in a separate id space
        return -1 - fid // 16

# ----------------------------------------------------------------- policies
class Policy:
    name = "base"
    def __init__(self, fs, ram_cap, ssdc_cap):
        self.fs = fs
        self.stats = defaultdict(lambda: [0, 0.0, []])  # kind -> [n, sumlat, samples]
        self.layer_hits = defaultdict(int)
        self.migrated_blocks = 0
        self.inode_writes = 0
        self.reclass_events = 0
    def home(self, fid):
        return "hdd"
    def cls(self, fid):
        return self.fs.files[fid][2]
    def promote_ssdc(self, fid):
        return True
    def access(self, fid, off, kind, t):
        blk = self.fs.blk(fid, off)
        lat = self._lookup(blk, fid)
        # metadata touch for file opens (off == 0)
        if off == 0:
            lat += self._lookup(self.fs.meta_blk(fid), fid, meta=True)
        s = self.stats[kind]
        s[0] += 1; s[1] += lat
        if len(s[2]) < 200000: s[2].append(lat)
        self.after_access(fid, t)
        return lat
    def after_access(self, fid, t):
        pass

class SharedLRU(Policy):
    """bcache-style: one RAM LRU, one SSD-cache LRU, everything homed on HDD."""
    name = "Shared LRU (bcache-style)"
    def __init__(self, fs, ram_cap, ssdc_cap):
        super().__init__(fs, ram_cap, ssdc_cap)
        self.ram, self.ssdc = LRU(ram_cap), LRU(ssdc_cap)
    def _lookup(self, blk, fid, meta=False):
        c = 0 if meta else self.cls(fid)
        if self.ram.hit(blk, c):
            self.layer_hits["ram"] += 1; return LAT["ram"]
        if self.ssdc.hit(blk, c):
            self.layer_hits["ssdc"] += 1; self.ram.insert(blk, c); return LAT["ssdc"]
        h = "ssd" if meta and self.meta_on_ssd() else self.home(fid)
        self.layer_hits[h] += 1
        if self.promote_ssdc(fid) or meta: self.ssdc.insert(blk, c)
        self.ram.insert(blk, c)
        return LAT[h]
    def meta_on_ssd(self):
        return False

class BcachefsLike(SharedLRU):
    """Per-inode targets (home tier, promote on/off), but RAM and SSD cache
    are still shared LRUs with no per-class shares."""
    name = "Per-inode tiers (bcachefs-style)"
    def home(self, fid):
        return "ssd" if self.cls(fid) in (0, 1) else "hdd"
    def promote_ssdc(self, fid):
        return self.cls(fid) != 3
    def meta_on_ssd(self):
        return True

CLASS_HOME = {0: "ssd", 1: "ssd", 2: "hdd", 3: "hdd"}
CLASS_PROMOTE = {0: True, 1: True, 2: True, 3: False}

class InodeClass(Policy):
    """The proposed design: class drives home tier AND per-class shares of RAM
    and SSD cache (floor/ceiling, idle space lent)."""
    name = "Inode-class (static classes)"
    def __init__(self, fs, ram_cap, ssdc_cap, ram_shares=None, ssdc_shares=None):
        super().__init__(fs, ram_cap, ssdc_cap)
        rs = ram_shares or {0: (0.05, 0.10), 1: (0.40, 0.85), 2: (0.10, 0.60), 3: (0.0, 0.10)}
        ss = ssdc_shares or {0: (0.02, 0.05), 1: (0.40, 0.90), 2: (0.10, 0.60), 3: (0.0, 0.0)}
        self.ram = ClassPartitioned(ram_cap, {c: int(f * ram_cap) for c, (f, _) in rs.items()},
                                    {c: int(x * ram_cap) for c, (_, x) in rs.items()})
        self.ssdc = ClassPartitioned(ssdc_cap, {c: int(f * ssdc_cap) for c, (f, _) in ss.items()},
                                     {c: int(x * ssdc_cap) for c, (_, x) in ss.items()})
        self.home_of = {}   # fid -> tier currently holding home copy
    def home(self, fid):
        return self.home_of.get(fid, CLASS_HOME[self.cls(fid)])
    def _lookup(self, blk, fid, meta=False):
        c = 0 if meta else self.cls(fid)
        if self.ram.hit(blk, c):
            self.layer_hits["ram"] += 1; return LAT["ram"]
        if self.ssdc.hit(blk, c):
            self.layer_hits["ssdc"] += 1; self.ram.insert(blk, c); return LAT["ssdc"]
        h = "ssd" if meta else self.home(fid)
        self.layer_hits[h] += 1
        if CLASS_PROMOTE[c]: self.ssdc.insert(blk, c)
        self.ram.insert(blk, c)
        return LAT[h]

class InodeClassLearned(InodeClass):
    """Same, but every file starts in class 2 (or 3 if huge) and a heat tracker
    reclassifies files every `period` accesses. Moving a file's home between
    tiers costs migration I/O; class changes cost one inode write each."""
    name = "Inode-class (learned classes)"
    def __init__(self, fs, ram_cap, ssdc_cap, period=20000, hysteresis=True,
                 hot_frac=0.10, decay=0.5, **kw):
        super().__init__(fs, ram_cap, ssdc_cap, **kw)
        self.period, self.hyst, self.hot_frac, self.decay = period, hysteresis, hot_frac, decay
        self.heat = defaultdict(float)
        self.learned = {}
        for f in fs.files:
            self.learned[f[0]] = 3 if f[1] > 2000 else 2
        self.n = 0
        self.mig_bytes_by_epoch = []
    def cls(self, fid):
        return self.learned[fid]
    def after_access(self, fid, t):
        self.heat[fid] += 1
        self.n += 1
        if self.n % self.period == 0:
            self._reclassify()
    def _reclassify(self):
        files = self.fs.files
        # heat per block, so one big file does not look hot just for its size
        dens = {f[0]: self.heat[f[0]] / max(1, min(f[1], 64)) for f in files}
        ranked = sorted(dens, key=dens.get, reverse=True)
        k = max(1, int(len(ranked) * self.hot_frac))
        top = set(ranked[:k])
        # with hysteresis: must fall out of top 2k to be demoted
        keep = set(ranked[:2 * k]) if self.hyst else top
        moved = 0
        for f in files:
            fid, nb = f[0], f[1]
            cur = self.learned[fid]
            if cur == 3:
                continue
            new = cur
            if cur == 2 and fid in top: new = 1
            elif cur == 1 and fid not in keep: new = 2
            if new != cur:
                old_home = self.home(fid)
                self.learned[fid] = new
                self.reclass_events += 1
                self.inode_writes += 1
                blks = [self.fs.blk(fid, o) for o in range(nb)]
                self.ram.reclass(blks, cur, new)
                self.ssdc.reclass(blks, cur, new)
                if CLASS_HOME[new] != old_home:
                    self.home_of[fid] = CLASS_HOME[new]
                    moved += nb
        self.migrated_blocks += moved
        self.mig_bytes_by_epoch.append(moved)
        for fid in list(self.heat):
            self.heat[fid] *= self.decay
