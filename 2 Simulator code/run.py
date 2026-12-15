import json, random, statistics, sys
from itertools import accumulate
from cachesim import (FS, SharedLRU, BcachefsLike, InodeClass, InodeClassLearned)

RAM, SSDC = 2000, 8000          # cache sizes in blocks
N = 300_000                      # accesses per phase

def zipf_cum(n, s=1.0):
    return list(accumulate(1.0 / (i + 1) ** s for i in range(n)))

def build_fs(seed):
    rnd = random.Random(seed)
    fs = FS()
    hot = [fs.add(4, 1, "hot") for _ in range(300)]          # 1,200 blocks
    normal = [fs.add(16, 2, "normal") for _ in range(2000)]  # 32,000 blocks
    stream = [fs.add(50_000, 3, "stream") for _ in range(4)] # 200,000 blocks
    rnd.shuffle(hot); rnd.shuffle(normal)
    return fs, hot, normal, stream

def gen_phase(rnd, mix, pools, phase):
    """mix: list of (kind, prob). pools: kind -> (file list, zipf cum) or stream state."""
    kinds = [k for k, _ in mix]
    cw = list(accumulate(p for _, p in mix))
    picks = rnd.choices(kinds, cum_weights=cw, k=N)
    out = []
    zipf_draws = {}
    for k in set(picks):
        if k != "stream":
            files, cum = pools[k]
            zipf_draws[k] = iter(rnd.choices(files, cum_weights=cum, k=N))
    for k in picks:
        if k == "stream":
            st = pools["stream"]
            fid, off = st["files"][st["i"]], st["off"]
            st["off"] += 1
            if st["off"] >= 50_000:
                st["off"] = 0; st["i"] = (st["i"] + 1) % len(st["files"])
            out.append((fid, off, f"stream@{phase}"))
        else:
            fid = next(zipf_draws[k])
            nb = 4 if k.startswith("hot") or k == "newhot" else 16
            out.append((fid, rnd.randrange(nb), f"{k}@{phase}"))
    return out

def summarize(p):
    res = {}
    for kind, (n, s, samp) in sorted(p.stats.items()):
        samp = sorted(samp)
        res[kind] = {"n": n, "mean_us": round(s / n, 1),
                     "p99_us": round(samp[int(len(samp) * 0.99) - 1], 1)}
    tot = sum(p.layer_hits.values())
    res["layer_share"] = {k: round(v / tot, 3) for k, v in sorted(p.layer_hits.items())}
    res["migrated_blocks"] = p.migrated_blocks
    res["inode_writes"] = p.inode_writes
    res["reclass_events"] = p.reclass_events
    for name in ("ram", "ssdc"):
        c = getattr(p, name)
        res[f"{name}_evictions"] = c.evictions
        if hasattr(c, "borrow_evictions"):
            res[f"{name}_borrow_evictions"] = c.borrow_evictions
    return res

def run(policies, trace, fs):
    out = {}
    for P in policies:
        p = P(fs, RAM, SSDC)
        for t, (fid, off, kind) in enumerate(trace):
            p.access(fid, off, kind, t)
        out[p.name] = summarize(p)
    return out

ALL = [SharedLRU, BcachefsLike, InodeClass, InodeClassLearned]

def scenario_isolation(seed):
    rnd = random.Random(seed)
    fs, hot, normal, stream = build_fs(seed)
    pools = {"hot": (hot, zipf_cum(len(hot))), "normal": (normal, zipf_cum(len(normal), 0.8)),
             "stream": {"files": stream, "i": 0, "off": 0}}
    a = gen_phase(rnd, [("hot", 0.7), ("normal", 0.3)], pools, "A")
    b = gen_phase(rnd, [("stream", 0.5), ("hot", 0.35), ("normal", 0.15)], pools, "B")
    c = gen_phase(rnd, [("hot", 0.7), ("normal", 0.3)], pools, "C")
    return run(ALL, a + b + c, fs)

def scenario_shift(seed):
    """Hot set moves: 300 'normal' files become the hot set; old hot files go quiet.
    Static classes still describe the old world."""
    rnd = random.Random(seed)
    fs, hot, normal, stream = build_fs(seed)
    newhot = normal[:300]
    pools = {"hot": (hot, zipf_cum(len(hot))), "normal": (normal, zipf_cum(len(normal), 0.8)),
             "newhot": (newhot, zipf_cum(len(newhot))),
             "stream": {"files": stream, "i": 0, "off": 0}}
    a = gen_phase(rnd, [("hot", 0.7), ("normal", 0.3)], pools, "A")
    b = gen_phase(rnd, [("newhot", 0.6), ("stream", 0.3), ("normal", 0.1)], pools, "B")
    return run(ALL, a + b, fs)

def scenario_pingpong(seed):
    """Flat popularity: 1,000 files accessed almost uniformly, so the 'top 10%'
    changes every epoch. Compare learned classes with and without hysteresis."""
    rnd = random.Random(seed)
    fs, hot, normal, stream = build_fs(seed)
    flat = normal[:1000]
    pools = {"flat": (flat, list(accumulate([1.0] * len(flat))))}
    tr = gen_phase(rnd, [("flat", 1.0)], pools, "A")
    out = {}
    for hyst in (False, True):
        p = InodeClassLearned(fs, RAM, SSDC, hysteresis=hyst)
        for t, (fid, off, kind) in enumerate(tr):
            p.access(fid, off, kind, t)
        r = summarize(p)
        r["migrated_per_epoch"] = p.mig_bytes_by_epoch
        out[f"learned, hysteresis={'on' if hyst else 'off'}"] = r
    return out

def scenario_floors(seed):
    """Stress: floors that add up to more than the cache (misconfiguration)."""
    rnd = random.Random(seed)
    fs, hot, normal, stream = build_fs(seed)
    pools = {"hot": (hot, zipf_cum(len(hot))), "normal": (normal, zipf_cum(len(normal), 0.8)),
             "stream": {"files": stream, "i": 0, "off": 0}}
    tr = gen_phase(rnd, [("stream", 0.5), ("hot", 0.35), ("normal", 0.15)], pools, "B")
    out = {}
    for label, rs in [("floors sum 55%", None),
                      ("floors sum 150%", {0: (0.3, 0.4), 1: (0.6, 0.9), 2: (0.6, 0.9), 3: (0.0, 0.1)})]:
        p = InodeClass(fs, RAM, SSDC, ram_shares=rs)
        for t, (fid, off, kind) in enumerate(tr):
            p.access(fid, off, kind, t)
        out[label] = summarize(p)
    return out

if __name__ == "__main__":
    which = sys.argv[1]
    seeds = [1, 2, 3]
    fn = {"isolation": scenario_isolation, "shift": scenario_shift,
          "pingpong": scenario_pingpong, "floors": scenario_floors}[which]
    results = {s: fn(s) for s in seeds}
    json.dump(results, open(__import__("paths").out(f"out_{which}.json"), "w"), indent=1)
    # print seed-1 compactly
    for pol, r in results[1].items():
        print("==", pol)
        print({k: v for k, v in r.items() if k != "migrated_per_epoch"})
