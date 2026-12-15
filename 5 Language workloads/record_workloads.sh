#!/usr/bin/env bash
# How the six language workloads were recorded (Linux only: needs strace).
# This documents the original runs; recordings differ from machine to machine.
# The converted traces used for the results are already in traces/*_nommap.pkl.
#
# Prerequisites prepared beforehand (not traced): a clone of a git repo in capp/,
# a cargo crate in rustapp/ with regex + serde + serde_json fetched, a Go program
# in goapp/, Indexer.java in javaapp/, a 300-file TypeScript project in jsapp/
# with typescript installed, and wheels for requests/rich/pyyaml in wheels/.
set -uo pipefail
mkdir -p traces
S="strace -f -qq -tt -y -s 0 -e trace=openat,open,creat,read,write,pread64,pwrite64,readv,writev,preadv,pwritev,lseek,mmap,close,ftruncate,copy_file_range"
rec(){ name=$1; shift; $S -o "traces/$name.strace" bash -c "$*" >/dev/null 2>&1; echo "$name recorded"; }

rec c_git        "cd capp && git log -p --stat -n 400 && git grep -c cache && git status && git gc -q"
rec rust_cargo   "cd rustapp && cargo build --release --offline -q"
rec go_build     "cd goapp && GOCACHE=\$(mktemp -d) go build -o app . && ./app"
rec java_indexer "cd javaapp && javac Indexer.java && java Indexer <some-source-tree> /usr/share/doc"
rec js_tsc       "cd jsapp && npx tsc -p . && node -e \"const fs=require('fs'),p=require('path');function w(d){for(const f of fs.readdirSync(d)){const q=p.join(d,f);fs.statSync(q).isDirectory()?w(q):fs.readFileSync(q)}}w('dist');w('node_modules/typescript/lib')\""
rec python_pip   "pyenv/bin/pip install -q --no-index --find-links wheels requests rich pyyaml && pyenv/bin/python -m compileall -q -f pyenv/lib && pyenv/bin/python -c \"import csv,json;r=list(csv.reader(open('cloudPhysicsIO.csv')));json.dump(r,open('/tmp/cp.json','w'));json.load(open('/tmp/cp.json'))\""

# Convert (works on the .strace files or the gzipped copies in "strace logs/"):
#   python3 convert.py traces/*.strace
# File sizes are looked up on the recording machine when possible, so converting
# elsewhere can give slightly different sizes than the shipped traces/*.pkl.
