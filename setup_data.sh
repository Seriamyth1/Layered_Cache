#!/usr/bin/env bash
# Downloads the real traces (CloudPhysics VM trace, Twitter cluster 52) from the
# libCacheSim repository into ./data/libCacheSim, and installs the Python package
# needed to read the Twitter trace. Run once from anywhere.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f data/libCacheSim/data/cloudPhysicsIO.csv ]; then
  mkdir -p data
  echo "Downloading libCacheSim (traces live in its data/ folder)..."
  git clone --depth 1 https://github.com/1a1a11a/libCacheSim data/libCacheSim
else
  echo "Traces already present in data/libCacheSim/data"
fi

echo "Installing Python requirements..."
python3 -m pip install -q -r requirements.txt || python3 -m pip install -q --user -r requirements.txt

ls -la data/libCacheSim/data/cloudPhysicsIO.csv data/libCacheSim/data/twitter_cluster52_10m.csv.zst
echo "Done."
