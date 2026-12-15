import csv, io, math, sys, time, json, random
from itertools import accumulate
import zstandard
from sim2 import configs
import run as R   # synthetic generators

import paths

def cloudphysics():
    """Real VM block trace. No file names in a block trace, so each 256 KiB
    region of the disk stands in for one file (pseudo-inode)."""
    reqs = []
    with open(paths.need_data("cloudPhysicsIO.csv")) as f:
        next(f)
        for row in csv.reader(f):
            op, size, lbn = row[2], int(row[3]), int(row[4])
            b0 = lbn * 512 // 4096
            b1 = (lbn * 512 + max(size, 1) - 1) // 4096
            kind = "write" if op == "2a" else "read"
            for b in range(b0, b1 + 1):
                reqs.append((b, kind))
    regions = {}
    trace = []
    for b, kind in reqs:
        r = b // 64
        fid = regions.setdefault(r, len(regions))
        trace.append((fid, b % 64, kind))
    nblocks = [64] * len(regions)
    return trace, nblocks

def twitter(limit):
    """Real Twitter cache trace (cluster 52): each object stands in for a file."""
    d = zstandard.ZstdDecompressor().stream_reader(open(paths.need_data("twitter_cluster52_10m.csv.zst"), "rb"))
    t = io.TextIOWrapper(d)
    next(t)
    ids, sizes, trace = {}, [], []
    for i, line in enumerate(t):
        if i >= limit: break
        _, obj, size, _ = line.split(",")
        fid = ids.get(obj)
        if fid is None:
            fid = ids[obj] = len(sizes)
            sizes.append(max(1, min(16, math.ceil(int(size) / 4096))))
        for off in range(sizes[fid]):
            trace.append((fid, off, "get"))
    return trace, sizes

def footprint(trace, nblocks):
    seen = set((f, o) for f, o, _ in trace)
    return len(seen)

def run_trace(label, trace, nblocks, ram_pct=0.01, ssdc_pct=0.04, ssd_pct=0.10):
    fp = footprint(trace, nblocks)
    ram, ssdc, ssd = max(64, int(fp * ram_pct)), max(256, int(fp * ssdc_pct)), max(512, int(fp * ssd_pct))
    period = max(2000, len(trace) // 200)
    out = {"accesses": len(trace), "files": len(nblocks), "footprint_blocks": fp,
           "ram": ram, "ssdc": ssdc, "ssd_tier": ssd, "results": {}}
    for p in configs(ram, ssdc, ssd, nblocks, period):
        t0 = time.time()
        for fid, off, kind in trace:
            p.access(fid, off, kind)
        out["results"][p.name] = p.report()
        print(f"  {label} | {p.name}: {out['results'][p.name]['mean_us']} us mean, "
              f"{out['results'][p.name]['total_device_s']} s device, {time.time()-t0:.0f}s", flush=True)
    return out

def synthetic(kind, seed=1):
    rnd = random.Random(seed)
    fs, hot, normal, stream = R.build_fs(seed)
    nblocks = [f[1] for f in fs.files]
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
    elif kind == "flat":
        flat = normal[:1000]
        pools = {"flat": (flat, list(accumulate([1.0] * 1000)))}
        tr = R.gen_phase(rnd, [("flat", 1.0)], pools, "A")
    return tr, nblocks

if __name__ == "__main__":
    what = sys.argv[1]
    if what == "synthetic":
        res = {}
        for k in ("isolation", "shift", "flat"):
            tr, nb = synthetic(k)
            fp = footprint(tr, nb)
            res[k] = {"results": {}}
            for p in configs(2000, 8000, 4000, nb, 20000):
                for fid, off, kind in tr: p.access(fid, off, kind)
                res[k]["results"][p.name] = p.report()
                r = res[k]["results"][p.name]
                print(k, "|", p.name, r["by_kind"], "dev", r["total_device_s"], "mig", r["migration_device_s"], flush=True)
        json.dump(res, open(paths.out("out2_synthetic.json"), "w"), indent=1)
    elif what == "cloudphysics":
        tr, nb = cloudphysics()
        json.dump(run_trace("cloudphysics", tr, nb), open(paths.out("out2_cloudphysics.json"), "w"), indent=1)
    elif what == "twitter":
        tr, nb = twitter(int(sys.argv[2]))
        json.dump(run_trace("twitter", tr, nb), open(paths.out("out2_twitter.json"), "w"), indent=1)
