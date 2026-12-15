"""Write a trace in the SPEC.md binary format. Usage: export.py cp|tw <out.bin>"""
import struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "2 Simulator code"))
import exp3

def write(path, tr, sizes, n_epochs=50):
    used = {}
    for x in tr: used[(x[1], x[2])] = x[3]
    fp = sum(used.values())
    ram, ssdc, ssd = int(fp * 0.01), int(fp * 0.04), int(fp * 0.10)
    epoch = max(1, len(tr) // n_epochs)
    with open(path, "wb") as f:
        f.write(struct.pack("<6Q", len(sizes), len(tr), ram, ssdc, ssd, epoch))
        f.write(struct.pack(f"<{len(sizes)}Q", *sizes))
        buf = bytearray(9 * len(tr))
        for i, x in enumerate(tr):
            struct.pack_into("<IIB", buf, 9 * i, x[1], x[2], 1 if x[4] else 0)
        f.write(buf)
    print(path, "files", len(sizes), "accesses", len(tr), "ram", ram, "ssdc", ssdc, "ssd", ssd, "epoch", epoch)

if __name__ == "__main__":
    kind, out = sys.argv[1], sys.argv[2]
    if kind == "cp":
        tr, sizes = exp3.cloudphysics(256)
    else:
        tr, sizes = exp3.twitter(0, 10_000_000)
    write(out, tr, sizes)
