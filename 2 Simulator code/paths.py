"""Where the project keeps its data and results.

Everything is found relative to the project folder, so the code runs from
wherever the folder is. Override with environment variables if needed:
  LIBCACHESIM_DATA  folder holding cloudPhysicsIO.csv and twitter_cluster52_10m.csv.zst
                    (default: <project>/data/libCacheSim/data, created by setup_data.sh)
  RESULTS_DIR       where reruns write their JSON (default: <project>/3 Results/reruns)
"""
import os
from pathlib import Path

CODE = Path(__file__).resolve().parent                 # "2 Simulator code"
PROJECT = CODE.parent
DATA = Path(os.environ.get("LIBCACHESIM_DATA", PROJECT / "data" / "libCacheSim" / "data"))
RESULTS = Path(os.environ.get("RESULTS_DIR", PROJECT / "3 Results" / "reruns"))
WORKLOADS = PROJECT / "5 Language workloads"


def out(name):
    """Path for a result file; creates the results folder if needed."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    return str(RESULTS / name)


def need_data(filename):
    """Path to a trace file, with a clear message if it hasn't been downloaded."""
    p = DATA / filename
    if not p.exists():
        raise SystemExit(f"Trace file not found: {p}\n"
                         f"Run ./setup_data.sh from the project folder, or set LIBCACHESIM_DATA.")
    return str(p)
