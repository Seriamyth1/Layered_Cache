"""Reference implementation of SPEC.md (Python)."""
import struct, sys
from collections import deque

class S3:
    def __init__(self, cap):
        self.cap = cap
        self.m = {}                      # key -> [gen, size, freq, in_main]
        self.small, self.main, self.ghost_q = deque(), deque(), deque()
        self.ghost = {}
        self.sused = self.mused = self.nmain = 0
        self.ngen = 0
    def contains(self, k): return k in self.m
    def hit(self, k):
        e = self.m.get(k)
        if e is None: return False
        if e[2] < 3: e[2] += 1
        return True
    def remove(self, k):
        e = self.m.pop(k, None)
        if e is None: return
        if e[3]: self.mused -= e[1]; self.nmain -= 1
        else: self.sused -= e[1]
    def _gen(self):
        self.ngen += 1; return self.ngen
    def insert(self, k, size):
        if k in self.m:
            self.hit(k); return []
        ev = []
        while self.sused + self.mused + size > self.cap and (self.sused > 0 or self.mused > 0):
            self._evict_one(ev)
        if size > self.cap: return ev
        g = self._gen()
        if k in self.ghost:
            del self.ghost[k]
            self.m[k] = [g, size, 0, True]; self.main.append((k, g)); self.mused += size; self.nmain += 1
        else:
            self.m[k] = [g, size, 0, False]; self.small.append((k, g)); self.sused += size
        return ev
    def _evict_one(self, ev):
        if self.sused > 0 and (self.sused > self.cap // 10 or self.mused == 0):
            while True:
                k, g = self.small.popleft()
                e = self.m.get(k)
                if e is not None and e[0] == g and not e[3]: break
            if e[2] > 0:
                e[2] = 0; e[3] = True; e[0] = self._gen(); self.main.append((k, e[0]))
                self.sused -= e[1]; self.mused += e[1]; self.nmain += 1
            else:
                del self.m[k]; self.sused -= e[1]; ev.append((k, e[1]))
                gg = self._gen(); self.ghost[k] = gg; self.ghost_q.append((k, gg))
                while len(self.ghost) > self.nmain + 1:
                    kk, g2 = self.ghost_q.popleft()
                    if self.ghost.get(kk) == g2: del self.ghost[kk]
        else:
            while True:
                k, g = self.main.popleft()
                e = self.m.get(k)
                if e is not None and e[0] == g: break
            if e[2] > 0:
                e[2] -= 1; e[0] = self._gen(); self.main.append((k, e[0]))
            else:
                del self.m[k]; self.mused -= e[1]; self.nmain -= 1; ev.append((k, e[1]))

def run(path):
    with open(path, "rb") as fh:
        nf, na, ram_cap, ssdc_cap, ssd_cap, epoch = struct.unpack("<6Q", fh.read(48))
        size = list(struct.unpack(f"<{nf}Q", fh.read(8 * nf)))
        data = fh.read(9 * na)
    ram, ssdc = S3(ram_cap), S3(ssdc_cap)
    last_off = [-2] * nf; runl = [0] * nf; score = [0] * nf; pinned = [False] * nf
    dirty = set()
    st = dict(ram_hits=0, ssdc_hits=0, ssd_hits=0, hdd_hits=0, lat=0, hw=0, hwb=0, moves=0, mb=0)
    ssd_used = 0

    def ram_insert(k, bsz, d):
        if d: dirty.add(k)
        ev = ram.insert(k, bsz)
        if d and not ram.contains(k):
            dirty.discard(k); st["hw"] += 1; st["hwb"] += bsz
        for kk, s in ev:
            if kk in dirty:
                dirty.discard(kk); st["hw"] += 1; st["hwb"] += s

    def dd(f): return 4096 if size[f] < 4096 else size[f]

    import functools
    def repin():
        nonlocal ssd_used
        def cmp_dense_first(a, b):
            x = score[a] * dd(b); y = score[b] * dd(a)
            if x != y: return -1 if x > y else 1
            return -1 if a < b else (1 if a > b else 0)
        cands = sorted((f for f in range(nf) if score[f] > 0 and not pinned[f]), key=functools.cmp_to_key(cmp_dense_first))
        def cmp_sparse_first(a, b):
            x = score[a] * dd(b); y = score[b] * dd(a)
            if x != y: return -1 if x < y else 1
            return -1 if a < b else (1 if a > b else 0)
        res = sorted((f for f in range(nf) if pinned[f]), key=functools.cmp_to_key(cmp_sparse_first))
        i = 0
        for f in cands:
            if ssd_used + size[f] <= ssd_cap:
                pinned[f] = True; ssd_used += size[f]; st["moves"] += 1; st["mb"] += size[f]; continue
            while ssd_used + size[f] > ssd_cap and i < len(res):
                r = res[i]
                if 2 * score[r] * dd(f) >= score[f] * dd(r): break
                pinned[r] = False; ssd_used -= size[r]; st["moves"] += 1; i += 1
            if ssd_used + size[f] <= ssd_cap:
                pinned[f] = True; ssd_used += size[f]; st["moves"] += 1; st["mb"] += size[f]

    acc = 0
    for j in range(na):
        fid, off, w = struct.unpack_from("<IIB", data, 9 * j)
        acc += 1
        k = (fid << 24) | off
        bsz = size[fid] if size[fid] < 4096 else 4096
        if last_off[fid] == off - 1: runl[fid] += 1
        else: runl[fid] = 0
        last_off[fid] = off
        if w:
            st["lat"] += 5
            if ssdc.contains(k): ssdc.remove(k)
            ram_insert(k, bsz, True)
        elif ram.hit(k):
            st["lat"] += 5; st["ram_hits"] += 1
        elif ssdc.hit(k):
            st["lat"] += 800; st["ssdc_hits"] += 1; ram_insert(k, bsz, False)
        else:
            if pinned[fid]: st["lat"] += 1000; st["ssd_hits"] += 1
            else: st["lat"] += 60000; st["hdd_hits"] += 1
            score[fid] += 1
            if not pinned[fid] and runl[fid] * 4096 < 4194304: ssdc.insert(k, bsz)
            ram_insert(k, bsz, False)
        if acc % epoch == 0: repin()
    print(acc, st["ram_hits"], st["ssdc_hits"], st["ssd_hits"], st["hdd_hits"], st["lat"],
          st["hw"], st["hwb"], st["moves"], st["mb"])

if __name__ == "__main__":
    run(sys.argv[1])
