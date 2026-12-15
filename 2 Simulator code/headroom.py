"""How much room is left? Compare practical designs with hindsight upper bounds.

All runs use the same cost model with NO queueing (so bounds and designs are
comparable): RAM 0.5 us, SSD (cache or tier) 100 us, HDD 6000 us random or
50 us if it is the next block after the previous HDD access. Writes cost RAM.

Bounds (no real design can beat them at these cache sizes):
  * Infinite: every block's first read goes to the HDD, every later access hits RAM.
  * Belady (hindsight): RAM and one SSD level (SSD cache + SSD tier capacity
    together) each evict the block whose next use is furthest away, and skip
    caching blocks that won't be used again soon enough. Not a proven optimum
    for two levels, but far beyond anything an online policy can do.
"""
import heapq, json, pickle, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import paths
import exp3
from sim3 import policies, LearnedPinning, V4, HDD_SEEK, HDD_SEQ_PER_4K, SSD_SVC, RAM_LAT

def next_uses(keys):
    nxt, last = [0] * len(keys), {}
    INF = len(keys) + 1
    for i in range(len(keys) - 1, -1, -1):
        nxt[i] = last.get(keys[i], INF); last[keys[i]] = i
    return nxt

class Belady:
    def __init__(self, cap):
        self.cap, self.used, self.nu, self.sz, self.h = cap, 0, {}, {}, []
    def access(self, k, size, nu):
        """Returns True on hit. Updates/inserts with next use `nu`; evicts furthest."""
        hit = k in self.nu
        if not hit:
            self.sz[k] = size; self.used += size
        self.nu[k] = nu
        heapq.heappush(self.h, (-nu, k))
        while self.used > self.cap:
            negnu, kk = heapq.heappop(self.h)
            if self.nu.get(kk) != -negnu: continue        # stale heap entry
            del self.nu[kk]; self.used -= self.sz.pop(kk)
        return hit

def bounds(tr):
    keys = [(x[1] << 24) | x[2] for x in tr]
    nxt = next_uses(keys)
    return keys, nxt

def hdd_cost(state, k):
    seq = state[0] is not None and k == state[0] + 1
    state[0] = k
    return HDD_SEQ_PER_4K if seq else HDD_SEEK

def run_infinite(tr, keys):
    """Everything on SSD and unlimited RAM: first read of a block costs an SSD
    read, everything else is a RAM hit. (Stronger than 'infinite RAM over HDD',
    because designs that place whole files on SSD avoid HDD first-touches.)"""
    seen, lat = set(), 0.0
    for x, k in zip(tr, keys):
        if x[4] or k in seen: lat += RAM_LAT
        else: lat += SSD_SVC
        seen.add(k)
    return lat / len(tr)

def hindsight_pins(tr, sizes, cap):
    """Files to place on the SSD tier with perfect hindsight: the most accesses
    per byte over the whole trace, up to the tier size (same rule as the oracle
    baseline)."""
    return set(exp3.oracle_ssd(tr, sizes, cap))

def run_belady(tr, keys, nxt, ram, ssdc, pins):
    """Hindsight reference at the same capacities: Belady RAM; files in `pins`
    live on the SSD tier; other blocks go through a Belady SSD cache, then HDD."""
    R, S = Belady(ram), Belady(ssdc)
    lat, st = 0.0, [None]
    for i, (x, k) in enumerate(zip(tr, keys)):
        size = x[3]
        if x[4]:
            lat += RAM_LAT; R.access(k, size, nxt[i]); continue
        if R.access(k, size, nxt[i]):
            lat += RAM_LAT
        elif x[1] in pins:
            lat += SSD_SVC
        elif S.access(k, size, nxt[i]):
            lat += SSD_SVC
        else:
            lat += hdd_cost(st, k)
    return lat / len(tr)

def practical(tr, sizes, ram, ssdc, ssd, dur):
    ep = dur / 100
    ps = policies(sizes, ram, ssdc, ssd, ep, queue=False)
    chosen = [ps[0], ps[2], ps[6],
              LearnedPinning(sizes, ram, ssdc, ssd, "Combined + learned pins", epoch_us=ep, pin_decay=1.0, queue=False),
              V4(sizes, ram, ssdc, ssd, "v4 (layered RAM)", epoch_us=ep, pin_decay=1.0, queue=False)]
    out = {}
    for p in chosen:
        for x in tr: p.access(*x)
        out[p.name] = p.report(dur)["mean_us"]
    return out

def lang_trace(key):
    tr, sizes, _ = pickle.load(open(paths.WORKLOADS / "traces" / f"{key}_nommap.pkl", "rb"))
    fp = exp3.footprint(tr)
    ram, ssdc, ssd = max(4096 * 16, int(fp * 0.01)), max(4096 * 64, int(fp * 0.04)), max(4096 * 128, int(fp * 0.10))
    tr2, dur = exp3.scale_times(tr, sizes, ram, ssdc, ssd)
    return tr2, sizes, ram, ssdc, ssd, dur

if __name__ == "__main__":
    specs = [("VM trace (CloudPhysics)", ("cp", 256)), ("Twitter window 1", ("tw", 0, 1_000_000)),
             ("Synthetic isolation", ("syn", "isolation", 1)), ("Synthetic shift", ("syn", "shift", 1)),
             ("Synthetic flat", ("syn", "flat", 1))]
    langs = [("C (git)", "c_git"), ("Rust (cargo)", "rust_cargo"), ("Go (go build)", "go_build"),
             ("Java (indexer)", "java_indexer"), ("JavaScript (tsc)", "js_tsc"), ("Python (pip)", "python_pip")]
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which.startswith("spec:"):
        i = int(which[5:]); specs = [specs[i]]; which = f"main{i}"
    res = {}
    jobs = ([(n, lambda s=s: exp3.get_trace(s)) for n, s in specs] if which in ("all", "main") or which.startswith("main") else []) + \
           ([(n, lambda k=k: lang_trace(k)) for n, k in langs] if which in ("all", "langs") else [])
    for name, load in jobs:
        tr, sizes, ram, ssdc, ssd, dur = load()
        keys, nxt = bounds(tr)
        r = practical(tr, sizes, ram, ssdc, ssd, dur)
        pins = hindsight_pins(tr, sizes, ssd)
        r["Bound: Belady hindsight"] = round(min(run_belady(tr, keys, nxt, ram, ssdc, pins),
                                                 run_belady(tr, keys, nxt, ram, ssdc + ssd, set())), 1)
        r["Bound: all-SSD + infinite RAM"] = round(run_infinite(tr, keys), 1)
        best = min(v for n2, v in r.items() if not n2.startswith("Bound"))
        r["best practical"] = best
        r["gap to Belady %"] = round(100 * (best - r["Bound: Belady hindsight"]) / best, 1)
        r["gap to all-SSD %"] = round(100 * (best - r["Bound: all-SSD + infinite RAM"]) / best, 1)
        res[name] = r
        print(name, json.dumps(r), flush=True)
    json.dump(res, open(paths.out(f"out_headroom_{which}.json"), "w"), indent=1)
