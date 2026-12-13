#!/usr/bin/env bash
# Extract every downloaded Texas in-network file listed in data/raw/tx_files.tsv (see fetch_bcbstx.sh).
# Safe to rerun: files already extracted are skipped by SHA-256.
set -euo pipefail
cd "$(dirname "$0")/.."

while IFS=$'\t' read -r network _description _url; do
  echo "$(date +%T) extracting $network"
  pricetx extract "data/raw/${network}.json.gz" --network "$network"
done < data/raw/tx_files.tsv
echo "$(date +%T) all done"