"""Second-generation simulator: one configurable policy covering
  - shared LRU caches vs static class shares vs adaptive (ghost-driven) shares
  - home-tier placement: none / top-k heat with hysteresis / cost-benefit
  - optional sequential-stream detection
  - a capacity-limited SSD home tier
  - device-time accounting that includes migration I/O
Trace items: (fid, off, kind). Block = 4 KiB.
"""
from collections import OrderedDict, defaultdict
import heapq

LAT = {"ram": 0.5, "ssdc": 80.0, "ssd": 100.0, "hdd": 6000.0}
MOVE_COST = LAT["hdd"] + LAT["ssd"]          # read one tier + write the other, per block
HOT, NORMAL, STREAM = 1, 2, 3
CLASSES = (HOT, NORMAL, STREAM)

# --------------------------------------------------------------- caches
class SharedLRU:
    def __init__(self, cap):
        self.cap, self.d = cap, OrderedDict()
    def hit(self, b, c):
        if b in self.d: self.d.move_to_end(b); return True
        return False
    def insert(self, b, c):
        if b in self.d: self.d.move_to_end(b); return
        if len(self.d) >= self.cap: self.d.popitem(last=False)
        self.d[b] = c
    def reclass(self, blks, old, new): pass

class Partitioned:
    """Per-class LRU lists. Each class has floor <= target <= ceiling.
    Victim = class most over its target. With adaptive=True, targets move:
    a miss that hits a class's ghost list (recently evicted) grows that
    class's target by `step`, taken from the class furthest above its floor."""
    def __init__(self, cap, floors, ceils, adaptive=False):
        self.cap, self.adaptive = cap, adaptive
        self.floor = {c: int(floors[c] * cap) for c in CLASSES}
        self.ceil = {c: int(ceils[c] * cap) for c in CLASSES}
        spare = cap - sum(self.floor.values())
        open_ = [c for c in CLASSES if self.ceil[c] > self.floor[c]]
        self.target = {c: self.floor[c] for c in CLASSES}
        for c in open_:
            self.target[c] = min(self.ceil[c], self.floor[c] + spare // len(open_))
        if not adaptive:                     # static: target = ceiling, lend freely
            self.target = dict(self.ceil)
        self.lists = {c: OrderedDict() for c in CLASSES}
        self.ghost = {c: OrderedDict() for c in CLASSES}
        self.used = {c: 0 for c in CLASSES}
        self.total = 0
        self.step = max(1, cap // 256)
    def hit(self, b, c):
        l = self.lists[c]
        if b in l: l.move_to_end(b); return True
        if self.adaptive:
            g = self.ghost[c]
            if b in g:
                del g[b]; self._grow(c)
        return False
    def _grow(self, c):
        if self.target[c] + self.step > self.ceil[c]: return
        donors = [d for d in CLASSES if d != c and self.target[d] - self.step >= self.floor[d]]
        if not donors: return
        d = max(donors, key=lambda d: self.target[d] - self.floor[d])
        self.target[c] += self.step; self.target[d] -= self.step
    def _evict(self, c):
        b, _ = self.lists[c].popitem(last=False)
        self.used[c] -= 1; self.total -= 1
        if self.adaptive:
            g = self.ghost[c]; g[b] = 1
            if len(g) > self.cap: g.popitem(last=False)
    def insert(self, b, c):
        if self.ceil[c] <= 0: return
        l = self.lists[c]
        if b in l: l.move_to_end(b); return
        if self.used[c] >= self.ceil[c]:
            self._evict(c)
        elif self.total >= self.cap:
            over = max((d for d in CLASSES if self.used[d] > 0),
                       key=lambda d: self.used[d] - self.target[d])
            self._evict(over)
        l[b] = c; self.used[c] += 1; self.total += 1
    def reclass(self, blks, old, new):
        lo, ln = self.lists[old], self.lists[new]
        for b in blks:
            if b in lo:
                del lo[b]; self.used[old] -= 1
                if self.used[new] < self.ceil[new]:
                    ln[b] = new; self.used[new] += 1
                else:
                    self.total -= 1

# --------------------------------------------------------------- policy
class Policy:
    def __init__(self, nblocks, ram, ssdc, ssd_cap, *, cache="shared", mover="none",
                 stream_detect=False, period=20000, name="", decoupled=False,
                 ram_shares=None, ssdc_shares=None, size_stream=False):
        self.name = name
        self.nblocks = nblocks                 # fid -> size in blocks
        self.base = []                         # fid -> first global block id
        s = 0
        for n in nblocks:
            self.base.append(s); s += n
        rs = ram_shares or ({HOT: .30, NORMAL: .10, STREAM: 0}, {HOT: .90, NORMAL: .90, STREAM: .10})
        ss = ssdc_shares or ({HOT: .15, NORMAL: .10, STREAM: 0}, {HOT: .90, NORMAL: .95, STREAM: 0})
        if cache == "shared":
            self.ram, self.ssdc = SharedLRU(ram), SharedLRU(ssdc)
            self.stream_bypass = False
        else:
            ad = cache == "adaptive"
            self.ram = Partitioned(ram, rs[0], rs[1], ad)
            self.ssdc = Partitioned(ssdc, ss[0], ss[1], ad)
            self.stream_bypass = True
        self.mover, self.stream_detect, self.period = mover, stream_detect, period
        self.decoupled, self.ssdc_cap = decoupled, ssdc
        self.csince = defaultdict(lambda: -10**9)
        self.ssd_cap, self.ssd_used = ssd_cap, 0
        self.cls = defaultdict(lambda: NORMAL)
        if size_stream:                        # v1 rule: very large files are streams
            for f, n in enumerate(nblocks):
                if n >= 2000: self.cls[f] = STREAM
        self.on_ssd = set()
        self.heat = defaultdict(float)
        self.home_hits = defaultdict(float)
        self.last_off = {}
        self.seq = defaultdict(int); self.acc = defaultdict(int)
        self.since = defaultdict(lambda: -10**9)
        self.epoch = 0; self.n = 0
        self.migrated = 0; self.reclass_events = 0
        self.stats = defaultdict(lambda: [0, 0.0])
        self.samples = []
        self.fg_time = 0.0

    def access(self, fid, off, kind):
        b = self.base[fid] + off
        c = self.cls[fid]
        if self.ram.hit(b, c):
            lat = LAT["ram"]
        elif self.ssdc.hit(b, c):
            lat = LAT["ssdc"]; self.ram.insert(b, c)
        else:
            lat = LAT["ssd"] if fid in self.on_ssd else LAT["hdd"]
            self.home_hits[fid] += 1
            if not (self.stream_bypass and c == STREAM):
                self.ssdc.insert(b, c)
            self.ram.insert(b, c)
        st = self.stats[kind]; st[0] += 1; st[1] += lat
        self.fg_time += lat
        if len(self.samples) < 2_000_000: self.samples.append(lat)
        self.heat[fid] += 1
        if self.stream_detect:
            lo = self.last_off.get(fid)
            self.acc[fid] += 1
            if lo is not None and off == lo + 1: self.seq[fid] += 1
            self.last_off[fid] = off
        self.n += 1
        if self.n % self.period == 0:
            self.epoch += 1
            self._reclassify()

    # --- helpers
    def _blocks(self, fid):
        b0 = self.base[fid]; return range(b0, b0 + self.nblocks[fid])
    def _set_class(self, fid, new):
        old = self.cls[fid]
        if old == new: return
        self.cls[fid] = new; self.reclass_events += 1
        blks = self._blocks(fid)
        self.ram.reclass(blks, old, new); self.ssdc.reclass(blks, old, new)
    def _promote(self, fid):
        self.on_ssd.add(fid); self.ssd_used += self.nblocks[fid]
        self.migrated += self.nblocks[fid]; self.since[fid] = self.epoch
        if not self.decoupled: self._set_class(fid, HOT)
    def _demote(self, fid):
        self.on_ssd.discard(fid); self.ssd_used -= self.nblocks[fid]
        self.migrated += self.nblocks[fid]; self.since[fid] = self.epoch
        if not self.decoupled: self._set_class(fid, NORMAL)

    def _cache_classes(self):
        """v2.1: cache class follows heat density directly (only an inode
        write, no data moves). Hot set sized to half the SSD cache, with
        hysteresis (stay hot while in the top 2x) and 2-epoch residency."""
        dens = {f: h / min(self.nblocks[f], 64) for f, h in self.heat.items()
                if self.cls[f] != STREAM}
        ranked = sorted(dens, key=dens.get, reverse=True)
        budget = self.ssdc_cap // 2
        k, room = 0, 0
        for f in ranked:
            room += min(self.nblocks[f], 64)
            if room > budget: break
            k += 1
        top, keep = set(ranked[:k]), set(ranked[:2 * k])
        for f, c in list(self.cls.items()):
            if c == HOT and f not in keep and self.epoch - self.csince[f] >= 2:
                self._set_class(f, NORMAL); self.csince[f] = self.epoch
        for f in top:
            if self.cls[f] == NORMAL:
                self._set_class(f, HOT); self.csince[f] = self.epoch

    def _reclassify(self):
        # stream detection: large mostly-sequential files go to STREAM
        if self.stream_detect:
            for fid, a in self.acc.items():
                if a >= 64 and self.nblocks[fid] >= 256 and self.seq[fid] / a > 0.8 \
                        and fid not in self.on_ssd:
                    self._set_class(fid, STREAM)
        if self.mover == "topk":
            self._topk()
        elif self.mover == "costbenefit":
            self._costbenefit()
        if self.decoupled:
            self._cache_classes()
        for d in (self.heat, self.home_hits):
            for k in list(d):
                d[k] *= 0.5
                if d[k] < 0.01: del d[k]

    def _topk(self):
        """v1: rank by heat per block; top files promoted, demote when out of
        the top 2x set (hysteresis). SSD full -> demote the coldest SSD file."""
        dens = {f: h / min(self.nblocks[f], 64) for f, h in self.heat.items()
                if self.cls[f] != STREAM}
        ranked = sorted(dens, key=dens.get, reverse=True)
        # how many files fit roughly in the SSD tier
        k, room = 0, 0
        for f in ranked:
            room += self.nblocks[f]
            if room > self.ssd_cap: break
            k += 1
        top, keep = set(ranked[:k]), set(ranked[:2 * k])
        for f in list(self.on_ssd):
            if f not in keep: self._demote(f)
        for f in ranked[:k]:
            if f not in self.on_ssd:
                while self.ssd_used + self.nblocks[f] > self.ssd_cap and self.on_ssd:
                    worst = min(self.on_ssd, key=lambda x: dens.get(x, 0))
                    self._demote(worst)
                if self.ssd_used + self.nblocks[f] <= self.ssd_cap:
                    self._promote(f)

    def _costbenefit(self, horizon=8, margin=1.5, residency=4, budget_frac=0.02):
        """v2: promote only if the HDD time it would save over `horizon` epochs
        beats the cost of moving it, by `margin`. Uses home-tier hits (what the
        caches did NOT absorb), so files the caches already serve never move.
        Minimum residency and a per-epoch budget stop churn."""
        gain = LAT["hdd"] - LAT["ssd"]
        budget = max(64, int(self.ssd_cap * budget_frac))
        def value(f):   # saved device time per epoch if on SSD
            return self.home_hits.get(f, 0.0) * gain
        cands = []
        for f, hh in self.home_hits.items():
            if f in self.on_ssd or self.cls[f] == STREAM: continue
            if self.epoch - self.since[f] < residency: continue
            v = value(f) * horizon
            cost = self.nblocks[f] * MOVE_COST
            if v > margin * cost:
                cands.append((v / self.nblocks[f], f))
        cands.sort(reverse=True)
        moved = 0
        resident = sorted(((value(f) / self.nblocks[f], f) for f in self.on_ssd
                           if self.epoch - self.since[f] >= residency))
        ri = 0
        for dens, f in cands:
            nb = self.nblocks[f]
            if moved + nb > budget: break
            while self.ssd_used + nb > self.ssd_cap and ri < len(resident):
                rdens, r = resident[ri]
                if rdens * margin >= dens: break      # incumbent good enough
                if r in self.on_ssd: self._demote(r); moved += self.nblocks[r]
                ri += 1
            if self.ssd_used + nb <= self.ssd_cap:
                self._promote(f); moved += nb

    def report(self):
        s = sorted(self.samples)
        n = sum(v[0] for v in self.stats.values())
        mig_time = self.migrated * MOVE_COST
        return {
            "mean_us": round(self.fg_time / n, 1),
            "p99_us": s[int(len(s) * 0.99) - 1],
            "p999_us": s[int(len(s) * 0.999) - 1],
            "by_kind": {k: round(v[1] / v[0], 1) for k, v in sorted(self.stats.items())},
            "fg_device_s": round(self.fg_time / 1e6, 1),
            "migration_device_s": round(mig_time / 1e6, 1),
            "total_device_s": round((self.fg_time + mig_time) / 1e6, 1),
            "migrated_blocks": self.migrated,
            "class_changes": self.reclass_events,
        }

def configs(ram, ssdc, ssd, nblocks, period):
    common = dict(period=period)
    return [
        Policy(nblocks, ram, ssdc, ssd, cache="shared", mover="none",
               name="Shared LRU, no tiering", **common),
        Policy(nblocks, ram, ssdc, ssd, cache="shared", mover="topk",
               name="Heat tiering only (Ziggurat-style)", **common),
        Policy(nblocks, ram, ssdc, ssd, cache="static", mover="topk", size_stream=True,
               name="Design v1 (static shares, top-k)", **common),
        Policy(nblocks, ram, ssdc, ssd, cache="adaptive", mover="costbenefit",
               stream_detect=True, decoupled=True,
               name="Design v2 (adaptive, cost-benefit, decoupled)", **common),
    ]
