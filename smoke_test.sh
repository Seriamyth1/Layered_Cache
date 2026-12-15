#!/usr/bin/env bash
# Quick check that every part of the project runs from this folder (about 5-10 minutes).
# Needs: python3, and the traces from ./setup_data.sh. Compilers for the ports are optional.
set -uo pipefail
cd "$(dirname "$0")"
pass=0; fail=0
step() {
  local name="$1"; shift
  echo; echo "=== $name"
  if "$@"; then echo "--- OK: $name"; pass=$((pass+1)); else echo "--- FAILED: $name"; fail=$((fail+1)); fi
}

step "Crash test of migration orders"      python3 "2 Simulator code/crash.py"
step "Model check (write during a move)"   python3 "2 Simulator code/modelcheck.py"
step "Extended model check (4 scenarios)"  python3 "2 Simulator code/modelcheck2.py"
step "Simulator v3: VM trace, S3-FIFO vs v3.2" python3 "2 Simulator code/exp3.py" quick
step "Build language ports"                bash "4 Language ports/build_ports.sh"
step "Run ports on the VM trace and compare" python3 "4 Language ports/bench.py" cp.bin
step "Language workload: git trace"        python3 "5 Language workloads/run_lang.py" _nommap c_git

echo; echo "Smoke test: $pass passed, $fail failed. New results are in '3 Results/reruns'."
[ "$fail" -eq 0 ]
