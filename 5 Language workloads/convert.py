"""Convert an strace log (-f -tt -y -s 0) into a block-level file trace.
Output: list of (t_us, fid, block, bytes, is_write, kind) + sizes, plus a summary.
Limits: mmap'd files are counted as one read of the mapped range (real page faults
are not visible to strace); fds inherited across fork start at offset 0."""
import gzip, os, re, sys, pickle
from pathlib import Path
from collections import defaultdict

LINE = re.compile(r"^(\d+)\s+(\d\d):(\d\d):(\d\d\.\d+)\s+(.*)$")
CALL = re.compile(r"^(\w+)\((.*)\)\s+=\s+(-?\d+|0x[0-9a-f]+)(?:<(.*)>)?")
FDARG = re.compile(r"^(-?\d+)<(.*?)>(?:,|$)")
SKIP = ("/proc", "/sys", "/dev", "pipe:", "socket:", "anon_inode:", "/tmp/claude")
READS = {"read", "readv", "pread64", "preadv", "mmap"}
WRITES = {"write", "writev", "pwrite64", "pwritev"}

def clean(p):
    return p[:-10] if p.endswith(" (deleted)") else p

def convert(path):
    pending = {}
    fds = {}                       # (pid, fd) -> [path, offset, append]
    size = defaultdict(int)
    out = []
    opener = gzip.open if str(path).endswith(".gz") else open
    for line in opener(path, "rt", errors="replace"):
        m = LINE.match(line.rstrip("\n"))
        if not m: continue
        pid, hh, mm, ss, body = m.groups()
        t = (int(hh) * 3600 + int(mm) * 60 + float(ss)) * 1e6
        if body.endswith("<unfinished ...>"):
            name = body.split("(", 1)[0]
            pending[(pid, name)] = body[: -len("<unfinished ...>")].rstrip()
            continue
        if body.startswith("<... "):
            name = body[5:].split(" ", 1)[0]
            head = pending.pop((pid, name), None)
            if head is None: continue
            body = head + body.split("resumed>", 1)[1]
        c = CALL.match(body)
        if not c: continue
        name, args, ret, retpath = c.groups()
        if ret.startswith("0x"): rv = 0
        else: rv = int(ret)
        if name in ("openat", "open", "creat"):
            if rv >= 0 and retpath:
                p = clean(retpath)
                fds[(pid, rv)] = [p, 0, "O_APPEND" in args]
                if "O_TRUNC" in args or name == "creat": size[p] = 0
            continue
        if name == "close":
            fa = FDARG.match(args)
            if fa: fds.pop((pid, int(fa.group(1))), None)
            continue
        if name == "mmap":
            parts = [a.strip() for a in args.split(",")]
            if len(parts) < 6: continue
            fa = FDARG.match(parts[4] + ",")
            if not fa or int(fa.group(1)) < 0: continue
            p = clean(fa.group(2)); n = int(parts[1]); off = int(parts[5], 0)
            if p.startswith(SKIP) or not p.startswith("/"): continue
            emit(out, size, t, p, off, n, False, "mmap"); continue
        fa = FDARG.match(args)
        if not fa: continue
        fd, p = int(fa.group(1)), clean(fa.group(2))
        if p.startswith(SKIP) or not p.startswith("/"): continue
        st = fds.setdefault((pid, fd), [p, 0, False])
        if st[0] != p: st[:] = [p, 0, False]
        if name == "lseek":
            if rv >= 0: st[1] = rv
            continue
        if name == "ftruncate":
            parts = [a.strip() for a in args.split(",")]
            try: size[p] = int(parts[-1])
            except ValueError: pass
            continue
        if rv <= 0: continue
        if name in ("pread64", "pwrite64", "preadv", "pwritev"):
            off = int(args.rsplit(",", 1)[1].strip(), 0)
            emit(out, size, t, p, off, rv, name in WRITES, name)
        elif name in READS:
            emit(out, size, t, p, st[1], rv, False, name); st[1] += rv
        elif name in WRITES:
            if st[2]: st[1] = size[p]
            emit(out, size, t, p, st[1], rv, True, name); st[1] += rv
    return out, size

def emit(out, size, t, p, off, n, w, how):
    end = off + n
    if end > size[p]: size[p] = end
    for b in range(off // 4096, (end - 1) // 4096 + 1):
        out.append((t, p, b, w, how))

def build(strace_path):
    raw, size = convert(strace_path)
    raw.sort(key=lambda x: x[0])
    ids, sizes, tr = {}, [], []
    for t, p, b, w, how in raw:
        fid = ids.get(p)
        if fid is None:
            fid = ids[p] = len(sizes)
            try: s = os.stat(p).st_size
            except OSError: s = 0
            sizes.append(max(1, s, size[p]))
        tr.append((t, fid, b, min(4096, sizes[fid]), w, "mmap" if how == "mmap" else "io"))
    return tr, sizes, list(ids)

def summarize(tr, sizes):
    n = len(tr)
    uniq = {(f, b) for _, f, b, *_ in tr}
    writes = sum(1 for x in tr if x[4])
    seq = sum(1 for i in range(1, n) if tr[i][1] == tr[i - 1][1] and tr[i][2] == tr[i - 1][2] + 1)
    files_used = {x[1] for x in tr}
    small_acc = sum(1 for x in tr if sizes[x[1]] < 64 * 1024)
    fs = sorted(sizes[f] for f in files_used)
    return {"accesses": n, "files": len(files_used), "footprint_MB": round(len(uniq) * 4096 / 2**20, 1),
            "write_pct": round(100 * writes / n, 1), "sequential_pct": round(100 * seq / n, 1),
            "reuse": round(n / len(uniq), 2), "median_file_KB": round(fs[len(fs) // 2] / 1024, 1),
            "small_file_access_pct": round(100 * small_acc / n, 1),
            "duration_s": round((tr[-1][0] - tr[0][0]) / 1e6, 1),
            "mmap_pct": round(100 * sum(1 for x in tr if x[5] == "mmap") / n, 1)}

if __name__ == "__main__":
    for f in sys.argv[1:]:
        tr, sizes, names = build(f)
        s = summarize(tr, sizes)
        outdir = Path(__file__).resolve().parent / "traces"; outdir.mkdir(exist_ok=True)
        base = os.path.basename(f).replace(".gz", "").replace(".strace", "")
        pickle.dump((tr, sizes, names), open(outdir / f"{base}.pkl", "wb"))
        tr2 = [x for x in tr if x[5] != "mmap"]          # explicit read/write syscalls only
        s2 = summarize(tr2, sizes)
        pickle.dump((tr2, sizes, names), open(outdir / f"{base}_nommap.pkl", "wb"))
        print(os.path.basename(f), "ALL", s, flush=True)
        print(os.path.basename(f), "NO-MMAP", s2, flush=True)
