"""Exhaustive crash test of block migration protocols.

A block moves from tier A to tier B. The system can crash after any step.
On restart, recovery runs, then we check the block's pointer leads to the
correct data. Also checks a dirty write landing mid-migration.
"""
from itertools import product

GOOD, OLD, GARBAGE = "v2", "v1", "??"

def fresh():
    # disk state survives a crash; 'journal' is a durable log
    return {"A": GOOD, "B": GARBAGE, "ptr": "A", "journal": None, "freedA": False}

def free_A(s):
    s["A"] = GARBAGE; s["freedA"] = True

SAFE = [
    ("copy A->B",      lambda s: s.__setitem__("B", s["A"])),
    ("journal intent", lambda s: s.__setitem__("journal", ("move", "B"))),
    ("swap pointer",   lambda s: s.__setitem__("ptr", "B")),
    ("free A",         free_A),
    ("clear journal",  lambda s: s.__setitem__("journal", None)),
]
def recover_safe(s):
    if s["journal"]:
        if s["ptr"] == "A":            # copy + intent are durable: finish the swap
            s["ptr"] = "B"
        if not s["freedA"]:
            free_A(s)
        s["journal"] = None

NAIVE = [  # "move": point at the new place first, then copy, then free
    ("swap pointer",   lambda s: s.__setitem__("ptr", "B")),
    ("copy A->B",      lambda s: s.__setitem__("B", s["A"])),
    ("free A",         free_A),
]
NO_JOURNAL = [  # right order, but no intent record
    ("copy A->B",      lambda s: s.__setitem__("B", s["A"])),
    ("free A",         free_A),
    ("swap pointer",   lambda s: s.__setitem__("ptr", "B")),
]
def recover_none(s):
    pass

def crash_test(steps, recover):
    fails = []
    for k in range(len(steps) + 1):          # crash after k steps
        s = fresh()
        for _, fn in steps[:k]:
            fn(s)
        recover(s)
        val = s[s["ptr"]]
        if val != GOOD:
            fails.append((k, steps[k - 1][0] if k else "start", val))
    return fails

def concurrent_write_test(guard):
    """A user writes v3 to the block in the middle of migration.
    Without a guard, the copy taken before the write is what gets installed."""
    s = {"A": "v2", "B": GARBAGE, "ptr": "A", "gen": 1}
    # mover copies (captures gen)
    s["B"] = s["A"]; gen_at_copy = s["gen"]
    # user write arrives, goes to current home
    s[s["ptr"]] = "v3"; s["gen"] += 1
    # mover swaps
    if guard and s["gen"] != gen_at_copy:
        return "aborted swap, retried later -> reads v3 (correct)"
    s["ptr"] = "B"
    return f"reads {s[s['ptr']]} ({'correct' if s[s['ptr']] == 'v3' else 'LOST WRITE'})"

if __name__ == "__main__":
    for name, steps, rec in [("copy-journal-swap-free (proposed)", SAFE, recover_safe),
                             ("swap-then-copy (naive move)", NAIVE, recover_none),
                             ("copy-free-swap, no journal", NO_JOURNAL, recover_none)]:
        f = crash_test(steps, rec)
        print(f"{name}: {len(steps)+1} crash points, {len(f)} lose data", f)
    print("concurrent write, no generation check:", concurrent_write_test(False))
    print("concurrent write, generation check:   ", concurrent_write_test(True))
