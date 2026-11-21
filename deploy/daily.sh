#!/bin/sh
set -eu
DATA_DIR=${DATA_DIR:-/srv/aurral-data}
LAB=${LAB:-/srv/similarity-lab}
REPO=${REPO:-/opt/aurral-data}
PY=${PY:-/opt/aurral-data-venv/bin/python}
LB=https://data.metabrainz.org/pub/musicbrainz/listenbrainz/incremental
export DATA_DIR WORK=${WORK:-/var/lib/aurral-data}
set -a; . "$DATA_DIR/.r2"; set +a
cd "$DATA_DIR"
mkdir -p "$WORK" state exports lb-incr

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

since=$(cat state/watermark)
watermark=$("$PY" "$REPO/aurral_data/export.py" watermark)
"$PY" "$REPO/aurral_data/export.py" artist since "$since" > exports/artists.jsonl
"$PY" "$REPO/aurral_data/export.py" album since "$since" > exports/albums.jsonl
"$PY" "$REPO/aurral_data/build.py" ingest exports/artists.jsonl exports/albums.jsonl
"$PY" "$REPO/aurral_data/wikidata_images.py"
month=$(date -u +%Y-%m)
if [ "$(cat state/stats-month 2>/dev/null)" != "$month" ]; then
  sh "$REPO/deploy/monthly.sh"
  "$PY" "$REPO/aurral_data/build.py" stats "$LAB"
  echo "$month" > state/stats-month
fi
"$PY" "$REPO/aurral_data/build.py" artists
"$PY" "$REPO/aurral_data/build.py" genres
"$PY" "$REPO/aurral_data/build.py" albums
if [ -f "$DATA_DIR/.cf" ]; then
  set -a; . "$DATA_DIR/.cf"; set +a
  "$PY" "$REPO/aurral_data/search_sync.py" sync all
fi
echo "$watermark" > state/watermark
