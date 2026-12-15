#!/bin/bash
cd "$(dirname "$0")"
for e in main_real main_syn ablation sensitivity sizes regions reboot; do
  echo "=== $e $(date +%T)" >> runall.log
  python3 exp3.py $e >> runall.log 2>&1
done
echo "=== DONE $(date +%T)" >> runall.log
