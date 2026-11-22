#!/bin/sh
set -eu
DATA_DIR=${DATA_DIR:-/srv/aurral-data}
LAB=${LAB:-/srv/similarity-lab}
REPO=${REPO:-/opt/aurral-data}
PY=${PY:-/opt/aurral-data-venv/bin/python}
LB=https://data.metabrainz.org/pub/musicbrainz/listenbrainz/incremental
export PYTHONFAULTHANDLER=1 DATA_DIR WORK=${WORK:-/var/lib/aurral-data}
set -a; . "$DATA_DIR/.r2"; [ -f "$DATA_DIR/.gotify" ] && . "$DATA_DIR/.gotify"; set +a
cd "$DATA_DIR"
mkdir -p "$WORK" state exports lb-incr

START_TS=$(date -u +%s)
STEP="init"
on_exit() {
  rc=$?
  trap - EXIT
  if [ "$rc" -eq 0 ]; then
    "$PY" "$REPO/aurral_data/build.py" status ok "$START_TS" || true
  else
    "$PY" "$REPO/aurral_data/build.py" status error "$START_TS" "Step '$STEP' exited with code $rc" || true
  fi
  exit "$rc"
}
trap on_exit EXIT

STEP="listenbrainz"
for dump in $(curl -fsS -A aurral-data "$LB/" | grep -oE 'listenbrainz-dump-[0-9]+-[0-9]+-[0-9]+-incremental' | sort -u); do
  [ -e "lb-incr/$dump.done" ] && continue
  tar="lb-incr/$(echo "$dump" | sed 's/listenbrainz-dump/listenbrainz-spark-dump/').tar"
  if [ ! -e "$tar" ]; then
    curl -fsS -A aurral-data -o "$tar.part" "$LB/$dump/$(basename "$tar")"
    mv "$tar.part" "$tar"
  fi
  "$PY" "$REPO/aurral_data/listenbrainz/reduce_tracks.py" "$DATA_DIR/lb" "$tar"
  "$PY" "$REPO/aurral_data/listenbrainz/reduce_artists.py" "$LAB/reduced" "$tar"
  rm -f "$tar"
  touch "lb-incr/$dump.done"
done

STEP="export"
since=$(cat state/watermark)
watermark=$("$PY" "$REPO/aurral_data/export.py" watermark)
"$PY" "$REPO/aurral_data/export.py" artist since "$since" > exports/artists.jsonl
"$PY" "$REPO/aurral_data/export.py" album since "$since" > exports/albums.jsonl
STEP="ingest"
"$PY" "$REPO/aurral_data/build.py" ingest exports/artists.jsonl exports/albums.jsonl
STEP="wikidata_images"
"$PY" "$REPO/aurral_data/wikidata_images.py"
month=$(date -u +%Y-%m)
if [ "$(cat state/stats-month 2>/dev/null)" != "$month" ]; then
  STEP="monthly"
  sh "$REPO/deploy/monthly.sh"
  "$PY" "$REPO/aurral_data/build.py" stats "$LAB"
  echo "$month" > state/stats-month
fi
STEP="artists"
"$PY" "$REPO/aurral_data/build.py" artists
STEP="genres"
"$PY" "$REPO/aurral_data/build.py" genres
STEP="fresh"
"$PY" "$REPO/aurral_data/build.py" fresh
STEP="albums"
"$PY" "$REPO/aurral_data/build.py" albums
if [ -f "$DATA_DIR/.cf" ]; then
  STEP="search_sync"
  set -a; . "$DATA_DIR/.cf"; set +a
  "$PY" "$REPO/aurral_data/search_sync.py" sync all
fi
echo "$watermark" > state/watermark
STEP="backup"
"$PY" "$REPO/aurral_data/build.py" backup
if [ -f "$DATA_DIR/.cf" ]; then
  STEP="ids"
  "$PY" "$REPO/aurral_data/ids.py" sync
fi
