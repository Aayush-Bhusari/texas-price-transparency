#!/usr/bin/env bash
# Download the BCBS Texas table of contents and the six Texas in-network rate files.
# Writes data/raw/tx_files.tsv (network, description, url) and data/raw/<network>.json.gz.
# Safe to rerun: finished downloads are kept, and every file is integrity-checked.
# Usage: scripts/fetch_bcbstx.sh [TOC_URL]
set -euo pipefail
cd "$(dirname "$0")/.."

TOC_URL="${1:-https://app0004702110a5prdnc868.blob.core.windows.net/toc/2026-11-20_Blue-Cross-and-Blue-Shield-of-Texas_index.json}"
TX_NETWORKS='^(Blue Choice PPO|Blue Essentials|Blue Advantage HMO|Blue Premier|MyBlue Health HMO|ParPlan)'

mkdir -p data/raw
curl -sSf -o data/raw/toc.json "$TOC_URL"

# Unique Texas files only: other states' Blue networks and capitation tables are left out.
jq -r --arg re "$TX_NETWORKS" '
  [.reporting_structure[] | (.in_network_files // [])[]] | unique_by(.location) | .[]
  | select(.description | test($re))
  | select(.description | test("Cap Table|capitation") | not)
  | [(.description | sub(" in-network file$"; "") | ascii_downcase | gsub("[^a-z0-9]+"; "_") | sub("_$"; "")),
     .description, .location] | @tsv' data/raw/toc.json > data/raw/tx_files.tsv

while IFS=$'\t' read -r network _description url; do
  gz="data/raw/${network}.json.gz"
  if [[ ! -s "$gz" ]]; then
    echo "$(date +%T) downloading $network"
    curl -sSf --retry 3 -o "$gz.part" "$url"
    mv "$gz.part" "$gz"
  fi
  gzip -t "$gz"
  echo "$(date +%T) verified $network"
done < data/raw/tx_files.tsv