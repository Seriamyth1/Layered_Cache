"""Exhaustive model check: one block migrating A -> B while a user write of v3
runs concurrently, with a crash allowed at every point of every interleaving.

Correct means:
  - no crash: the block reads v3 afterwards
  - crash: the block reads v2 or v3, never garbage, and reads v3 if the
    write was acknowledged before the crash
"""
import copy

GARB = "??"

def init():
    return {"A": "v2", "B": GARB, "ptr": "A", "gen": 0, "jgen": None,
            "lock": None, "loc": None, "rec": None, "aborted": False, "acked": False}

# ---------------- protocol variants
# Each process is a list of steps; a step is (guard(s) -> bool, action(s)).
def lock_free(s, who): return s["lock"] in (None, who)

def variant(name):
    W, M = [], []
    if name == "no check":
        W = [(None, lambda s: s.__setitem__("loc", s["ptr"])),
             (None, lambda s: s.__setitem__(s["loc"], "v3")),
             (None, lambda s: s.__setitem__("acked", True))]
        M = [(None, lambda s: s.__setitem__("B", s["A"])),
             (None, lambda s: s.__setitem__("jgen", 0)),
             (None, lambda s: s.__setitem__("ptr", "B")),
             (None, lambda s: s.__setitem__("A", GARB)),
             (None, lambda s: s.__setitem__("jgen", None))]
    elif name == "generation check":
        W = [(None, lambda s: s.__setitem__("loc", s["ptr"])),
             (None, lambda s: s.__setitem__(s["loc"], "v3")),
             (None, lambda s: s.__setitem__("gen", s["gen"] + 1)),
             (None, lambda s: s.__setitem__("acked", True))]
        M = _mover_with_check(locked=False)
    elif name == "generation check + per-block lock":
        W = [(lambda s: lock_free(s, "W"), lambda s: s.__setitem__("lock", "W")),
             (None, lambda s: s.__setitem__("loc", s["ptr"])),
             (None, lambda s: s.__setitem__(s["loc"], "v3")),
             (None, lambda s: s.__setitem__("gen", s["gen"] + 1)),
             (None, lambda s: s.__setitem__("lock", None)),
             (None, lambda s: s.__setitem__("acked", True))]
        M = _mover_with_check(locked=True)
    return W, M

def _mover_with_check(locked):
    def copy_(s): s["B"] = s["A"]; s["rec"] = s["gen"]
    def journal(s): s["jgen"] = s["rec"]
    def check_swap_free(s):
        if s["gen"] == s["rec"]:
            s["ptr"] = "B"; s["A"] = GARB
        else:
            s["aborted"] = True; s["B"] = GARB
        s["jgen"] = None
    def take(s): s["lock"] = "M"
    def give(s): s["lock"] = None
    steps = [(None, copy_), (None, journal)]
    if locked:
        steps += [(lambda s: lock_free(s, "M"), take), (None, check_swap_free), (None, give)]
    else:
        # without a lock the check and the swap are separate steps
        def check(s): s["ok"] = s["gen"] == s["rec"]
        def swap_free(s):
            if s.get("ok"): s["ptr"] = "B"; s["A"] = GARB
            else: s["aborted"] = True; s["B"] = GARB
            s["jgen"] = None
        steps += [(None, check), (None, swap_free)]
    return steps

def recover(s):
    s["lock"] = None
    if s["jgen"] is not None and s["ptr"] == "A":
        # finish the move only if nothing was written since the copy
        if s["gen"] == s["jgen"] and s["B"] != GARB: s["ptr"] = "B"; s["A"] = GARB
        else: s["B"] = GARB
        s["jgen"] = None

def check(name):
    W, M = variant(name)
    bad, explored = [], 0
    def dfs(s, wi, mi, trace):
        nonlocal explored
        explored += 1
        # crash here
        c = copy.deepcopy(s); recover(c)
        v = c[c["ptr"]]
        if v == GARB or (c["acked"] and v != "v3"):
            bad.append(("crash after: " + " | ".join(trace) or "start", v))
        if wi == len(W) and mi == len(M):
            v = s[s["ptr"]]
            if v != "v3": bad.append(("no crash: " + " | ".join(trace), v))
            return
        for who, steps, i in (("W", W, wi), ("M", M, mi)):
            if i < len(steps):
                g, act = steps[i]
                if g is None or g(s):
                    n = copy.deepcopy(s); act(n)
                    dfs(n, wi + (who == "W"), mi + (who == "M"), trace + [f"{who}{i+1}"])
    dfs(init(), 0, 0, [])
    return explored, bad

if __name__ == "__main__":
    for v in ("no check", "generation check", "generation check + per-block lock"):
        n, bad = check(v)
        uniq = {b[1] for b in bad}
        print(f"{v}: {n} states explored, {len(bad)} failing (outcomes {sorted(uniq) or '-'})")
        for b in bad[:2]: print("   e.g.", b)
