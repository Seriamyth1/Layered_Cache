"""Experiments for simulator v3. Usage: python3 exp3.py <experiment> -> out3_<experiment>.json"""
import csv, io, json, math, random, sys, time
from itertools import accumulate
from multiprocessing import Pool
import zstandard
import run as R
from sim3 import Sim, policies

import paths
DATA = str(paths.DATA)
PEAK_UTIL = 0.8    # scale time so the LRU baseline keeps the HDD 80% busy in its busiest 1% window

# ------------------------------------------------------------------ traces
def cloudphysics(region_kib=256):
    rows = []
    with open(paths.need_data("cloudPhysicsIO.csv")) as f:
        next(f)
        for r in csv.reader(f):
            rows.append((int(r[1]), r[2] == "2a", int(r[3]), int(r[4])))
    per = region_kib * 1024 // 4096
    regions, tr = {}, []
    for t, w, size, lbn in rows:
        b0 = lbn * 512 // 4096; b1 = (lbn * 512 + max(size, 1) - 1) // 4096
        for b in range(b0, b1 + 1):
            fid = regions.setdefault(b // per, len(regions))
            tr.append((float(t), fid, b % per, 4096, w, "write" if w else "read"))
    sizes = [per * 4096] * len(regions)
    return spread(tr), sizes

def spread(tr):
    """Timestamps are whole seconds: spread requests evenly inside each second."""
    out, j = [], 0
    while j < len(tr):
        k = j
        while k < len(tr) and tr[k][0] == tr[j][0]: k += 1
        n = k - j
        for m in range(j, k):
            out.append((tr[m][0] * 1e6 + (m - j) * 1e6 / n,) + tr[m][1:])
        j = k
    return out

def twitter(start, count):
    d = zstandard.ZstdDecompressor().stream_reader(open(paths.need_data("twitter_cluster52_10m.csv.zst"), "rb"))
    t = io.TextIOWrapper(d); next(t)
    ids, sizes, raw = {}, [], []
    for i, line in enumerate(t):
        if i < start: continue
        if i >= start + count: break
        ts, obj, size, _ = line.split(",")
        fid = ids.get(obj)
        if fid is None:
            fid = ids[obj] = len(sizes); sizes.append(max(1, int(size)))
        raw.append((int(ts), fid))
    # spread requests evenly inside each one-second timestamp
    out, j = [], 0
    while j < len(raw):
        k = j
        while k < len(raw) and raw[k][0] == raw[j][0]: k += 1
        n = k - j
        for m in range(j, k):
            out.append((raw[m][0] * 1e6 + (m - j) * 1e6 / n, raw[m][1], 0, sizes[raw[m][1]], False, "get"))
        j = k
    return out, sizes

def synthetic(kind, seed, n=150_000, write_frac=0.2):
    rnd = random.Random(seed)
    R.N = n
    fs, hot, normal, stream = R.build_fs(seed)
    sizes = [f[1] * 4096 for f in fs.files]
    if kind == "isolation":
        pools = {"hot": (hot, R.zipf_cum(300)), "normal": (normal, R.zipf_cum(2000, 0.8)),
                 "stream": {"files": stream, "i": 0, "off": 0}}
        tr = (R.gen_phase(rnd, [("hot", .7), ("normal", .3)], pools, "A")
              + R.gen_phase(rnd, [("stream", .5), ("hot", .35), ("normal", .15)], pools, "B")
              + R.gen_phase(rnd, [("hot", .7), ("normal", .3)], pools, "C"))
    elif kind == "shift":
        newhot = normal[:300]
        pools = {"hot": (hot, R.zipf_cum(300)), "normal": (normal, R.zipf_cum(2000, 0.8)),
                 "newhot": (newhot, R.zipf_cum(300)), "stream": {"files": stream, "i": 0, "off": 0}}
        tr = (R.gen_phase(rnd, [("hot", .7), ("normal", .3)], pools, "A")
              + R.gen_phase(rnd, [("newhot", .6), ("stream", .3), ("normal", .1)], pools, "B"))
    else:
        flat = normal[:1000]
        tr = R.gen_phase(rnd, [("flat", 1.0)], {"flat": (flat, list(accumulate([1.0] * 1000)))}, "A")
    out = []
    for i, (fid, off, k) in enumerate(tr):
        w = k.startswith("normal") and rnd.random() < write_frac
        out.append((float(i), fid, off, 4096, w, k))
    return out, sizes

# ------------------------------------------------------------------ running
def footprint(tr):
    return sum({(f, o): s for _, f, o, s, _, _ in tr}.values())

def scale_times(tr, sizes, ram, ssdc, ssd):
    """Time-scale the trace so the LRU baseline keeps the HDD ~60% busy."""
    t0, t1 = tr[0][0], tr[-1][0]
    span = max(1.0, t1 - t0)
    p = Sim(sizes, ram, ssdc, ssd, "cal", queue=False, epoch_us=span / 100)
    bins, last = [0.0] * 101, 0.0
    for x in tr:
        p.access(x[0], x[1], x[2], x[3], x[4], x[5])
        b = int((x[0] - t0) / span * 100)
        bins[b] += p.hdd.busy - last; last = p.hdd.busy
    p.report(1.0)
    bins[100] += p.hdd.busy - last
    s = max(bins) / PEAK_UTIL / (span / 100)
    dur = span * s
    return [((x[0] - t0) * s,) + x[1:] for x in tr], dur

_cache = {}
def get_trace(spec):
    if spec in _cache: return _cache[spec]
    kind = spec[0]
    if kind == "cp": tr, sizes = cloudphysics(spec[1])
    elif kind == "tw": tr, sizes = twitter(spec[1], spec[2])
    else: tr, sizes = synthetic(spec[1], spec[2])
    fp = footprint(tr)
    pct = spec[-1] if isinstance(spec[-1], tuple) else (0.01, 0.04, 0.10)
    ram, ssdc, ssd = int(fp * pct[0]), int(fp * pct[1]), int(fp * pct[2])
    tr, dur = scale_times(tr, sizes, ram, ssdc, ssd)
    _cache.clear()
    _cache[spec] = (tr, sizes, ram, ssdc, ssd, dur)
    return _cache[spec]

def oracle_ssd(tr, sizes, ssd_cap):
    """bcachefs-style targets set with perfect hindsight: the files with the
    most accesses per byte over the whole trace, up to the SSD tier size."""
    from collections import Counter
    cnt = Counter(x[1] for x in tr)
    ranked = sorted(cnt, key=lambda f: cnt[f] / max(4096, sizes[f]), reverse=True)
    chosen, used = [], 0
    for f in ranked:
        if used + sizes[f] > ssd_cap: continue
        chosen.append(f); used += sizes[f]
    return chosen

def job(args):
    spec, pidx, kw, reboot = args
    tr, sizes, ram, ssdc, ssd, dur = get_trace(spec)
    epoch = dur / 100
    if isinstance(pidx, str) and (pidx.startswith("combined") or pidx in ("learned", "v4")):
        from sim3 import CombinedBaseline
        if pidx == "combined":            # hindsight: whole-trace access counts (upper bound)
            pins, label = oracle_ssd(tr, sizes, ssd), "Combined + hindsight pins (upper bound)"
        elif pidx == "combined_warm":     # realistic admin: pin what was hot in the first 20%
            pins, label = oracle_ssd(tr[:len(tr) // 5], sizes, ssd), "Combined + pins from first 20%"
        elif pidx == "learned":
            from sim3 import LearnedPinning
            p = LearnedPinning(sizes, ram, ssdc, ssd, "Combined + learned pins", epoch_us=epoch, **kw)
            pins = None
        elif pidx == "v4":
            from sim3 import V4
            p = V4(sizes, ram, ssdc, ssd, "v4 (learned pins + cost-aware layered RAM)", epoch_us=epoch, **kw)
            pins = None
        else:                             # no per-inode pinning
            pins, label = (), "Combined, no pins"
        if pins is not None:
            p = CombinedBaseline(sizes, ram, ssdc, ssd, label, oracle_ssd=pins, epoch_us=epoch, **kw)
    else:
        p = policies(sizes, ram, ssdc, ssd, epoch, **kw)[pidx]
    rb_t = tr[len(tr) // 2][0] if reboot else None
    if reboot: p.window = (rb_t, tr[int(len(tr) * 0.55)][0])
    t0 = time.time()
    for x in tr:
        if rb_t is not None and x[0] >= rb_t:
            p.reboot(x[0]); rb_t = None
        p.access(*x)
    r = p.report(dur)
    r["secs"] = round(time.time() - t0)
    return (str(spec), p.name, json.dumps(kw), r)

def runjobs(jobs, out):
    res = []
    jobs = sorted(jobs, key=lambda j: (str(j[0]), str(j[1])))        # same trace back to back
    run = 1
    while run < len(jobs) and jobs[run][0] == jobs[0][0]: run += 1
    with Pool(2) as pool:
        for r in pool.imap_unordered(job, jobs, chunksize=max(1, run)):
            res.append(r)
            print(r[0], "|", r[1], r[2], "| mean", r[3]["mean_us"], "p99", r[3]["p99_us"],
                  "hdd", r[3]["hdd_util"], "ssdGB", r[3]["ssd_written_GB"], f"({r[3]['secs']}s)", flush=True)
    json.dump(res, open(out, "w"), indent=1)

if __name__ == "__main__":
    exp = sys.argv[1]
    J = []
    if exp == "main_real":
        for p in range(5):
            J.append((("cp", 256), p, {}, False))
            for w in (0, 3_000_000, 6_000_000, 9_000_000):
                J.append((("tw", w, 1_000_000), p, {}, False))
    elif exp == "quick":                  # smoke test: VM trace, best cache vs v3.2 (a few minutes)
        J = [(("cp", 256), 2, {}, False), (("cp", 256), 6, {}, False)]
    elif exp == "main_syn":
        for k in ("isolation", "shift", "flat"):
            for seed in range(1, 6):
                for p in range(5):
                    J.append((("syn", k, seed), p, {}, False))
    elif exp == "ablation":
        for spec in (("cp", 256), ("syn", "isolation", 1)):
            for off in ("exclusive", "admit2", "shadow", "ssd_bypass", "restore_heat"):
                J.append((spec, 4, {off: False}, False))
    elif exp == "sensitivity":
        for kw in ({"horizon": 4}, {"horizon": 16}, {"margin": 1.0}, {"margin": 3.0},
                   {"decay": 0.25}, {"decay": 0.75}, {"wear_w": 0.0}, {"wear_w": 100.0}):
            J.append((("cp", 256), 4, kw, False))
            J.append((("syn", "shift", 1), 4, kw, False))
    elif exp == "sizes":
        for pct in ((0.005, 0.02, 0.05), (0.02, 0.08, 0.20)):
            for p in (1, 2, 4):
                J.append((("cp", 256, pct), p, {}, False))
                J.append((("tw", 0, 1_000_000, pct), p, {}, False))
    elif exp == "regions":
        for kib in (64, 1024):
            for p in (1, 2, 4):
                J.append((("cp", kib), p, {}, False))
    elif exp == "reboot":
        for spec in (("cp", 256), ("syn", "isolation", 1)):
            for p in (1, 3, 4):
                J.append((spec, p, {}, True))
    elif exp == "v31":
        J.append((("cp", 256), 5, {}, False))
        for w in (0, 3_000_000, 6_000_000, 9_000_000):
            J.append((("tw", w, 1_000_000), 5, {}, False))
        for k in ("isolation", "shift", "flat"):
            for seed in range(1, 6):
                J.append((("syn", k, seed), 5, {}, False))
        for spec in (("cp", 256), ("syn", "isolation", 1)):
            J.append((spec, 5, {}, True))
        for pct in ((0.005, 0.02, 0.05), (0.02, 0.08, 0.20)):
            J.append((("cp", 256, pct), 5, {}, False)); J.append((("tw", 0, 1_000_000, pct), 5, {}, False))
        for kib in (64, 1024):
            J.append((("cp", kib), 5, {}, False))
    elif exp == "v32":
        J.append((("cp", 256), 6, {}, False))
        for w in (0, 3_000_000, 6_000_000, 9_000_000):
            J.append((("tw", w, 1_000_000), 6, {}, False))
        for k in ("isolation", "shift", "flat"):
            for seed in range(1, 6):
                J.append((("syn", k, seed), 6, {}, False))
        for spec in (("cp", 256), ("syn", "isolation", 1)):
            J.append((spec, 6, {}, True))
        for pct in ((0.005, 0.02, 0.05), (0.02, 0.08, 0.20)):
            J.append((("cp", 256, pct), 6, {}, False)); J.append((("tw", 0, 1_000_000, pct), 6, {}, False))
        for kib in (64, 1024):
            J.append((("cp", kib), 6, {}, False))
    elif exp == "v32tw":
        for w in (0, 3_000_000, 6_000_000, 9_000_000):
            J.append((("tw", w, 1_000_000), 6, {}, False))
        for pct in ((0.005, 0.02, 0.05), (0.02, 0.08, 0.20)):
            J.append((("tw", 0, 1_000_000, pct), 6, {}, False))
    elif exp == "gate":
        specs = [("cp", 256)] + [("tw", w, 1_000_000) for w in (0, 3_000_000, 6_000_000, 9_000_000)] \
              + [("syn", k, s) for k in ("isolation", "shift", "flat") for s in range(1, 6)]
        for spec in specs:
            for v in ("combined", "combined_warm", "combined_none"):
                J.append((spec, v, {}, False))
    elif exp == "v4":
        specs = [("cp", 256)] + [("tw", w, 1_000_000) for w in (0, 3_000_000, 6_000_000, 9_000_000)] \
              + [("syn", k, s) for k in ("isolation", "shift", "flat") for s in range(1, 6)]
        for spec in specs:
            for v in ("learned", "v4"):
                J.append((spec, v, {}, False))
    runjobs(J, paths.out(f"out3_{exp}.json"))
