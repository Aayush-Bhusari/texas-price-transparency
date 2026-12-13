#!/usr/bin/env bash
# Download the reference data: NPPES provider registry, Census ZIP/metro files and Medicare hospital files.
# CMS file links change with every release, so they are looked up from CMS's own pages and catalogs.
# Safe to rerun: files that already exist are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/raw

fetch() {  # fetch <url> <target>: download unless the target already exists
  [[ -s "$2" ]] && { echo "have $2"; return; }
  echo "$(date +%T) downloading $2"
  curl -sSf --retry 3 -o "$2.part" "$1" && mv "$2.part" "$2"
}

# NPPES: newest V.2 monthly file linked from the CMS download page (about 1 GB)
if ! compgen -G "data/raw/nppes*.zip" > /dev/null; then
  nppes=$(curl -sSf https://download.cms.gov/nppes/NPI_Files.html \
    | grep -oE 'NPPES_Data_Dissemination_[A-Za-z]+_[0-9]{4}_V2\.zip' | head -1)
  fetch "https://download.cms.gov/nppes/${nppes}" data/raw/nppes.zip
fi

# Census: ZIP area to county (2020) and county to metro area (OMB 2023)
fetch https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt \
  data/raw/zcta_county_2020.txt
fetch https://www2.census.gov/programs-surveys/metro-micro/geographies/reference-files/2023/delineation-files/list1_2023.xlsx \
  data/raw/cbsa_delineation_2023.xlsx

# Medicare: hospital star ratings, and the files linking each hospital's ID to its NPIs
general=$(curl -sSf "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/xubh-q36u" \
  | jq -r '.. | strings | select(test("\\.csv$"))' | head -1)
resources=$(curl -sSf "https://data.cms.gov/data-api/v1/dataset-resources/f6f6505c-e8b0-4d57-b258-e2b94133aaf2")
enrollments=$(jq -r '.. | strings | select(test("Hospital_Enrollments_.*\\.csv$"))' <<< "$resources" | head -1)
additional=$(jq -r '.. | strings | select(test("Hospital_Additional_NPIs_.*\\.csv$"))' <<< "$resources" | head -1)
fetch "$general" data/raw/hospital_general_info.csv
fetch "$enrollments" data/raw/hospital_enrollments.csv
fetch "$additional" data/raw/hospital_additional_npis.csv