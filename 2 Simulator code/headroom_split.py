"""Where does the headroom come from? Split hindsight into its two parts:
  A  hindsight EVICTION only:   Belady RAM + Belady SSD level (cache + tier space), no file placement
  B  hindsight PLACEMENT only:  files pinned to SSD with hindsight, practical S3-FIFO caches + cutoff
  C  both (the reference from headroom.py)
Same no-queue cost model as headroom.py."""
import json, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import paths
import exp3, headroom as H
from sim3 import CombinedBaseline

def split(tr, sizes, ram, ssdc, ssd, dur):
    keys, nxt = H.bounds(tr)
    pins = H.hindsight_pins(tr, sizes, ssd)
    A = H.run_belady(tr, keys, nxt, ram, ssdc + ssd, set())
    C = H.run_belady(tr, keys, nxt, ram, ssdc, pins)
    p = CombinedBaseline(sizes, ram, ssdc, ssd, "hindsight pins + S3-FIFO", oracle_ssd=pins, epoch_us=dur / 100, queue=False)
    for x in tr: p.access(*x)
    B = p.report(dur)["mean_us"]
    return {"A: hindsight eviction only": round(A, 1), "B: hindsight placement only": round(B, 1), "C: both": round(C, 1)}

if __name__ == "__main__":
    out = {}
    jobs = [("VM trace (CloudPhysics)", lambda: exp3.get_trace(("cp", 256))),
            ("Synthetic isolation", lambda: exp3.get_trace(("syn", "isolation", 1))),
            ("Synthetic shift", lambda: exp3.get_trace(("syn", "shift", 1))),
            ("Synthetic flat", lambda: exp3.get_trace(("syn", "flat", 1)))] + \
           [(n, lambda k=k: H.lang_trace(k)) for n, k in [("C (git)", "c_git"), ("Rust (cargo)", "rust_cargo"),
             ("Go (go build)", "go_build"), ("Java (indexer)", "java_indexer"), ("JavaScript (tsc)", "js_tsc"), ("Python (pip)", "python_pip")]]
    for name, load in jobs:
        out[name] = split(*load())
        print(name, out[name], flush=True)
    json.dump(out, open(paths.out("out_headroom_split.json"), "w"), indent=1)
