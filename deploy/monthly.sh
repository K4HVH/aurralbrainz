#!/bin/sh
set -eu
DATA_DIR=${DATA_DIR:-/srv/aurral-data}
LAB=${LAB:-/srv/similarity-lab}
REPO=${REPO:-/opt/aurral-data}
PY=${PY:-/opt/aurral-data-venv/bin/python}
cd "$LAB"
rm -rf reduced/buckets reduced/top_1000 similar-batches
"$PY" "$REPO/aurral_data/similarity/top_users.py" "$LAB/reduced"
psql "${MUSICBRAINZ_DSN:-postgresql://musicbrainz:musicbrainz@127.0.0.1:5432/musicbrainz_db}" -v ON_ERROR_STOP=1 -f "$REPO/aurral_data/similarity/mb_features.sql"
mkdir -p mb && mv /tmp/mb-artist*.csv mb/
"$PY" "$REPO/aurral_data/similarity/build.py" "$LAB" "$DATA_DIR/similar.parquet.next"
mv "$DATA_DIR/similar.parquet.next" "$DATA_DIR/similar.parquet"
