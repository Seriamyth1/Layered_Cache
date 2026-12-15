"""Extended exhaustive model check of block migration (A -> B).

Every interleaving of the processes in each scenario is explored, and at every
reachable state a crash + recovery is also checked. Variants compare a naive
protocol with the fixed one.

Durable-ack rule: a write counts as acknowledged once it has reached a disk
location (for the RAM write-back case: once the flush completed).
"""
import copy, itertools

G = "??"

def base():
    return {"A": "v2", "B": G, "ptr": "A", "gen": 0, "jgen": None, "rec": None,
            "lock": None, "acked": set(), "deleted": False, "allocB": False,
            "refs": {"A": 0, "B": 0}, "rd": {}, "ok": None, "ram": None, "freed": set(), "dfree": False}

def free_ok(s, loc, deferred):
    return (not deferred) or s["refs"][loc] == 0

# ---------------------------------------------------------------- processes
def mover(locked, deferred, check_deleted):
    def copy_(s):
        if s["deleted"]: s["rec"] = "abort"; return
        s["B"] = s["A"]; s["allocB"] = True; s["rec"] = s["gen"]
    def journal(s):
        if s["rec"] != "abort": s["jgen"] = s["rec"]
    def take(s): s["lock"] = "M"
    def decide(s):
        good = s["rec"] != "abort" and s["gen"] == s["rec"]
        if check_deleted and s["deleted"]: good = False
        s["ok"] = good
        if good: s["ptr"] = "B"
        s["jgen"] = None
    def give(s): s["lock"] = None
    def free(s):
        loc = "A" if s["ok"] else "B"
        if loc in s["freed"]: s["dfree"] = True
        s["freed"].add(loc); s[loc] = G
        if loc == "B": s["allocB"] = False
    steps = [(None, copy_), (None, journal)]
    if locked:
        steps += [(lambda s: s["lock"] in (None, "M"), take), (None, decide), (None, give)]
    else:
        steps += [(None, decide)]
    # the old copy is freed only when no reader still holds a pointer to it
    steps += [(lambda s: free_ok(s, "A" if s["ok"] else "B", deferred), free)]
    return ("M", steps)

def writer(name, val, locked):
    def lk(s): s["lock"] = name
    def rp(s): s["rd"][name] = s["ptr"]
    def wr(s):
        if not s["deleted"]: s[s["rd"][name]] = val
    def gen(s): s["gen"] += 1
    def ul(s): s["lock"] = None
    def ack(s): s["acked"].add(val)
    st = []
    if locked: st.append((lambda s: s["lock"] in (None, name), lk))
    st += [(None, rp), (None, wr), (None, gen)]
    if locked: st.append((None, ul))
    st.append((None, ack))
    return (name, st)

def reader(name, deferred):
    def rp(s):
        s["rd"][name] = s["ptr"]
        if deferred: s["refs"][s["ptr"]] += 1
    def rdata(s):
        s["rd"][name + "_val"] = s[s["rd"][name]]
        s["rd"][name + "_acked_before"] = set(s["acked"])
    def done(s):
        if deferred: s["refs"][s["rd"][name]] -= 1
    return (name, [(None, lambda s: s["rd"].__setitem__(name + "_start_acked", set(s["acked"]))),
                   (None, rp), (None, rdata), (None, done)])

def deleter(locked):
    def lk(s): s["lock"] = "D"
    def dl(s):
        s["deleted"] = True
        loc = s["ptr"]
        if loc in s["freed"]: s["dfree"] = True
        s["freed"].add(loc); s[loc] = G
        if loc == "B": s["allocB"] = False
    def ul(s): s["lock"] = None
    st = []
    if locked: st.append((lambda s: s["lock"] in (None, "D"), lk))
    st.append((None, dl))
    if locked: st.append((None, ul))
    return ("D", st)

def flusher(locked):
    """RAM holds dirty v3 (already returned to the app). Flush writes it home."""
    def lk(s): s["lock"] = "F"
    def rp(s): s["rd"]["F"] = s["ptr"]
    def wr(s): s[s["rd"]["F"]] = "v3"
    def gen(s): s["gen"] += 1
    def ul(s): s["lock"] = None
    def ack(s): s["acked"].add("v3")
    st = []
    if locked: st.append((lambda s: s["lock"] in (None, "F"), lk))
    st += [(None, rp), (None, wr), (None, gen)]
    if locked: st.append((None, ul))
    st.append((None, ack))
    return ("F", st)

def recover(s):
    s["lock"] = None; s["refs"] = {"A": 0, "B": 0}
    if s["jgen"] is not None and s["ptr"] == "A":
        if s["gen"] == s["jgen"] and s["B"] != G and not s["deleted"]:
            s["ptr"] = "B"; s["A"] = G
        else:
            s["B"] = G; s["allocB"] = False
        s["jgen"] = None

def latest(acked):
    order = ["v2", "v3", "v4"]
    return max(acked, key=order.index) if acked else "v2"

def invariants(s, final, crashed, procs_done):
    errs = []
    if s["dfree"]: errs.append("double free")
    if s["deleted"]:
        if final and s["allocB"]: errs.append("leaked copy after delete")
        return errs
    v = s[s["ptr"]]
    if v == G: errs.append("block reads garbage")
    elif s["acked"]:
        allowed = {latest(s["acked"])}
        if not final: allowed |= {"v3", "v4"}
        if final and len(s["acked"]) > 1: allowed = set(s["acked"])   # two writers: either order
        if v not in allowed and not (final and v == latest(s["acked"])):
            errs.append(f"acknowledged write lost (reads {v})")
    if final and not crashed and s["allocB"] and s["ptr"] == "A" and s["B"] != G:
        errs.append("leaked copy")
    for k, val in list(s["rd"].items()):
        if k.endswith("_val"):
            if val == G: errs.append("reader saw garbage")
            name = k[:-4]
            before = s["rd"].get(name + "_start_acked", set())
            if before and val != latest(before) and val not in ("v3", "v4"):
                errs.append("reader saw stale data")
    return errs

def explore(procs):
    bad, seen = {}, set()
    names = [p[0] for p in procs]
    def sig(s, idx):
        return (repr(sorted((k, repr(v)) for k, v in s.items())), idx)
    def dfs(s, idx):
        key = sig(s, idx)
        if key in seen: return
        seen.add(key)
        c = copy.deepcopy(s); recover(c)
        for e in invariants(c, False, True, idx):
            bad.setdefault("crash: " + e, idx)
        if all(idx[i] == len(p[1]) for i, p in enumerate(procs)):
            for e in invariants(s, True, False, idx):
                bad.setdefault(e, idx)
            return
        progressed = False
        for i, (name, steps) in enumerate(procs):
            j = idx[i]
            if j < len(steps):
                g, a = steps[j]
                if g is None or g(s):
                    n = copy.deepcopy(s); a(n)
                    dfs(n, idx[:i] + (j + 1,) + idx[i + 1:]); progressed = True
        if not progressed:
            bad.setdefault("deadlock", idx)
    dfs(base(), tuple(0 for _ in procs))
    return len(seen), bad

SCENARIOS = {
    "two writers during a move": lambda fix: [mover(fix, fix, fix), writer("W1", "v3", fix), writer("W2", "v4", fix)],
    "reader during a move": lambda fix: [mover(fix, fix, fix), reader("R", fix), writer("W1", "v3", fix)],
    "delete during a move": lambda fix: [mover(fix, fix, fix), deleter(fix)],
    "dirty RAM flush during a move": lambda fix: [mover(fix, fix, fix), flusher(fix)],
}

if __name__ == "__main__":
    for name, mk in SCENARIOS.items():
        for fix in (False, True):
            n, bad = explore(mk(fix))
            label = "fixed protocol" if fix else "naive protocol"
            print(f"{name:32s} {label:15s} {n:6d} states  {'OK' if not bad else 'FAIL: ' + '; '.join(sorted(bad))}")
