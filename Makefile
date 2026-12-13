# BCBS Texas price transparency: one command per stage. `make help` lists them.
# Recipes start with ">" instead of a tab (.RECIPEPREFIX) so the file survives copy and paste.
.RECIPEPREFIX = >
.PHONY: help install fetch extract reference warehouse quality export audit all test lint format serve

export PATH := $(CURDIR)/.venv/bin:$(PATH)
NPPES_ZIP := $(firstword $(wildcard data/raw/nppes*.zip))

help:            ## list the commands
> @grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

install:         ## create .venv and install the package with dev tools
> python3 -m venv .venv
> .venv/bin/pip install -q -e ".[dev]"

fetch:           ## download BCBS Texas files and reference data (about 11 GB)
> scripts/fetch_bcbstx.sh
> scripts/fetch_reference.sh

extract:         ## stream every Texas file into Parquet (about 30 minutes)
> scripts/extract_all.sh

reference:       ## build provider registry and ZIP to metro tables
> pricetx nppes $(NPPES_ZIP)
> pricetx geo

warehouse:       ## build the DuckDB warehouse
> pricetx warehouse

quality:         ## hospital price vs star rating analysis
> pricetx quality

export:          ## write the website's JSON files
> pricetx export

audit:           ## flag misleading price ranges
> pricetx audit

all: extract reference warehouse quality export audit  ## everything after fetch

test:            ## run all tests
> pytest

lint:            ## formatting, lint and type checks
> ruff format --check src tests
> ruff check src tests
> mypy src

format:          ## auto-format and auto-fix
> ruff format src tests
> ruff check --fix src tests

serve:           ## preview the website at localhost:8000
> python -m http.server 8000 --directory site