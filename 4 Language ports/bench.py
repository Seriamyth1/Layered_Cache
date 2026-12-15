"""Run every port on each trace (3 runs), check outputs match, record time and peak memory.
Each run happens inside a fresh wrapper process so peak memory (ru_maxrss) is per run."""
import json, subprocess, sys, statistics as st

IMPLS = {
    "Python": ["python3", "core.py"],
    "C": ["c/core"],
    "Rust": ["rust/target/release/core"],
    "Go": ["go/core"],
    "Java": ["java", "-Xmx5g", "-cp", "java", "Core"],
    "JavaScript (Node)": ["node", "--max-old-space-size=6000", "js/core.js"],
}
WRAP = r'''
import resource, subprocess, sys, time, json
t = time.perf_counter()
p = subprocess.run(sys.argv[1:], capture_output=True, text=True)
dt = time.perf_counter() - t
out = [l for l in p.stdout.splitlines() if l.strip()]
print(json.dumps({"secs": dt, "maxrss_kb": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                  "out": out[-1] if out else "", "rc": p.returncode, "err": p.stderr[-300:]}))
'''

def loc(path):
    n = 0
    for line in open(path):
        s = line.strip()
        if s and not s.startswith(("//", "#", "/*", "*")): n += 1
    return n

SRC = {"Python": "core.py", "C": "c/core.c", "Rust": "rust/src/main.rs", "Go": "go/core.go",
       "Java": "java/Core.java", "JavaScript (Node)": "js/core.js"}

def available(cmd):
    import os, shutil
    exe = cmd[0]
    return os.path.exists(exe) if "/" in exe else shutil.which(exe) is not None and \
        (exe != "java" or os.path.exists("java/Core.class"))

if __name__ == "__main__":
    import os
    os.chdir(os.path.dirname(os.path.abspath(__file__)))     # run from anywhere
    missing = [n for n, c in IMPLS.items() if not available(c)]
    for n in missing:
        print(f"skipping {n}: not built or not installed (run ./build_ports.sh)")
        del IMPLS[n]
    traces = sys.argv[1:] or ["cp.bin", "tw.bin"]
    results = {}
    for tr in traces:
        results[tr] = {}
        for name, cmd in IMPLS.items():
            reps = 1 if (name == "Python" and tr == "tw.bin") else 3
            runs = []
            for _ in range(reps):
                r = json.loads(subprocess.run([sys.executable, "-c", WRAP] + cmd + [tr], capture_output=True, text=True).stdout)
                runs.append(r)
            outs = {r["out"] for r in runs}
            results[tr][name] = {"median_s": round(st.median(r["secs"] for r in runs), 3),
                                 "peak_MB": round(max(r["maxrss_kb"] for r in runs) / 1024, 1),
                                 "runs": reps, "output": runs[0]["out"], "consistent": len(outs) == 1,
                                 "rc": runs[0]["rc"], "err": runs[0]["err"] if runs[0]["rc"] else ""}
            print(tr, name, results[tr][name]["median_s"], "s", results[tr][name]["peak_MB"], "MB", runs[0]["out"], flush=True)
        ref = results[tr]["Python"]["output"] if "Python" in results[tr] else next(iter(results[tr].values()))["output"]
        for name in IMPLS:
            results[tr][name]["matches_python"] = results[tr][name]["output"] == ref
    results["lines_of_code"] = {n: loc(p) for n, p in SRC.items()}
    for tr in traces:
        print(tr, "all implementations agree:", all(results[tr][n]["matches_python"] for n in IMPLS))
    sys.path.insert(0, os.path.join("..", "2 Simulator code")); import paths
    json.dump(results, open(paths.out("bench_results_" + "_".join(t.replace(".bin", "") for t in traces) + ".json"), "w"), indent=1)
    print(json.dumps(results["lines_of_code"]))
