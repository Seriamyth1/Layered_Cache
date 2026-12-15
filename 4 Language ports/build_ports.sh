#!/usr/bin/env bash
# Builds the C, Rust, Go and Java ports of the simulator core and writes the two
# binary traces they read (cp.bin, tw.bin). Languages whose compiler is missing
# are skipped with a message. Python and JavaScript need no build.
set -uo pipefail
cd "$(dirname "$0")"

have() { command -v "$1" >/dev/null 2>&1; }

if have gcc || have cc; then (cd c && ${CC:-cc} -O2 -o core core.c) && echo "C: built c/core"; else echo "C: no compiler, skipped"; fi
if have cargo; then (cd rust && cargo build --release -q) && echo "Rust: built rust/target/release/core"; else echo "Rust: cargo not found, skipped"; fi
if have go; then (cd go && go build -o core core.go) && echo "Go: built go/core"; else echo "Go: not found, skipped"; fi
if have javac; then (cd java && javac Core.java) && echo "Java: built java/Core.class"; else echo "Java: javac not found, skipped"; fi
have node && echo "JavaScript: node found (no build needed)" || echo "JavaScript: node not found"

[ -f cp.bin ] || python3 export.py cp cp.bin
if [ "${1:-}" = "--twitter" ] && [ ! -f tw.bin ]; then python3 export.py tw tw.bin; fi
echo "Run all ports and compare: python3 bench.py cp.bin   (add tw.bin after ./build_ports.sh --twitter)"
