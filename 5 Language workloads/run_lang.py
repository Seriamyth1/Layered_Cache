"""Run the competing designs on each language's recorded workload."""
import json, pickle, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2 Simulator code"))
import paths
import exp3
from sim3 import policies, LearnedPinning, V4

LANGS = [("C (git)", "c_git"), ("Rust (cargo build)", "rust_cargo"), ("Go (go build)", "go_build"),
         ("Java (javac + indexer)", "java_indexer"), ("JavaScript (tsc + node)", "js_tsc"),
         ("Python (pip + scripts)", "python_pip")]

def run_one(tr, sizes):
    fp = exp3.footprint(tr)
    ram, ssdc, ssd = max(4096 * 16, int(fp * 0.01)), max(4096 * 64, int(fp * 0.04)), max(4096 * 128, int(fp * 0.10))
    tr2, dur = exp3.scale_times(tr, sizes, ram, ssdc, ssd)
    epoch = dur / 100
    ps = policies(sizes, ram, ssdc, ssd, epoch)
    chosen = [ps[0], ps[2], ps[6],
              LearnedPinning(sizes, ram, ssdc, ssd, "Combined + learned pins", epoch_us=epoch, pin_decay=1.0),
              V4(sizes, ram, ssdc, ssd, "v4 (learned pins + layered RAM)", epoch_us=epoch, pin_decay=1.0)]
    out = {}
    for p in chosen:
        for x in tr2: p.access(*x)
        r = p.report(dur)
        out[p.name] = {k: r[k] for k in ("mean_us", "p99_us", "hdd_busy_s", "ssd_written_GB", "migrated_GB")}
    return out

if __name__ == "__main__":
    suffix = sys.argv[1] if len(sys.argv) > 1 else "_nommap"
    only = sys.argv[2:]                      # optional: limit to some keys, e.g. c_git
    res = {}
    for label, key in LANGS:
        if only and key not in only: continue
        tr, sizes, names = pickle.load(open(HERE / "traces" / f"{key}{suffix}.pkl", "rb"))
        t0 = time.time()
        res[label] = run_one(tr, sizes)
        print(label, {n: v["mean_us"] for n, v in res[label].items()}, f"({time.time()-t0:.0f}s)", flush=True)
    json.dump(res, open(paths.out(f"lang_results{suffix}" + ("_" + "_".join(only) if only else "") + ".json"), "w"), indent=1)
