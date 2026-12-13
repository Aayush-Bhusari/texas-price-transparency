#!/usr/bin/env bash
# Download, verify and extract every Texas in-network file listed in data/raw/tx_files.tsv.
# Safe to rerun: finished downloads are reused and finished extracts are skipped by SHA-256.
set -euo pipefail
cd "$(dirname "$0")/.."

while IFS=$'\t' read -r desc url; do
  net=$(echo "${desc% in-network file}" | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '_' | sed 's/_$//')
  gz="data/raw/${net}.json.gz"
  if [[ ! -s "$gz" ]]; then
    echo "$(date +%T) downloading $net"
    curl -sSf --retry 3 -o "$gz.part" "$url" && mv "$gz.part" "$gz"
  fi
  echo "$(date +%T) verifying $net"
  gzip -t "$gz"
  echo "$(date +%T) extracting $net"
  .venv/bin/python -m pipeline.extract "$gz" --network "$net"
done < data/raw/tx_files.tsv

echo "$(date +%T) all done"