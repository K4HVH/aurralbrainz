#!/bin/sh
set -eu
DATA_DIR=${DATA_DIR:-/srv/aurral-data}
LAB=${LAB:-/srv/similarity-lab}
REPO=${REPO:-/opt/aurral-data}
PY=${PY:-/opt/aurral-data-venv/bin/python}
export DATA_DIR WORK=${WORK:-/var/lib/aurral-data} DUCKDB_MEMORY=${DUCKDB_MEMORY:-7GB} DUCKDB_THREADS=${DUCKDB_THREADS:-4}
cd "$DATA_DIR"
mkdir -p "$WORK" state
"$PY" "$REPO/aurral_data/build.py" enrich full-artists.jsonl full-albums.jsonl
"$PY" "$REPO/aurral_data/build.py" ingest full-artists.jsonl full-albums.jsonl
"$PY" "$REPO/aurral_data/build.py" stats "$LAB"
echo "2026-11-19T12:00:00+00:00" > state/watermark
date -u +%Y-%m > state/stats-month
echo seeded
