# aurral-data (AurralBrainz)

Builds **AurralBrainz**, the metadata files Aurral reads from `data.aurral.org`: one file per artist, album and genre, built from open [MetaBrainz](https://metabrainz.org) data ([MusicBrainz](https://musicbrainz.org), [ListenBrainz](https://listenbrainz.org), and the [Cover Art Archive](https://coverartarchive.org)). Run it yourself to serve your own copy, then point Aurral's metadata base URL at it.

## Files

All JSON, gzip-encoded, under `v1/`.

| Path | Contents |
|---|---|
| `v1/artist/<mbid>` | Profile, albums (bootleg-only albums left out), appears-on (100), top tracks (20), similar artists (30) with their genres, listeners |
| `v1/album/<mbid>` | Release group with every release and track, per-track artist credits and popular flags, album listeners |
| `v1/genre/<slug>` | Top 200 artists in the genre by listeners |
| `v1/genres` | Genre index |
| `v1/fresh-releases` | Albums, EPs and singles first released in the last 90 days or the next 90, newest first |

Merged MBIDs get a copy of the current file. Listener counts show one significant figure and lists sort on two, so a file only changes when its popularity really moves. Every list has a fixed order, so the same data always builds the same bytes.

Search lives in `search/`, a Cloudflare Worker on `data.aurral.org/v1/search*` (and legacy `/search/*`) backed by three Cloudflare D1 FTS5 databases (`aurral-search-artists`, `aurral-search-albums`, `aurral-search-tracks`) built by `aurral_data/search_index.py` and kept in sync daily by `aurral_data/search_sync.py`.

The same Worker answers `v1/ids?keys=`, up to 100 keys a request, from an `ids` table in the tracks database. `aurral_data/ids.py` fills it from MusicBrainz's own ISRCs and Deezer links:

| Key | Answers |
|---|---|
| `isrc:<code>` | The recording, its best-known album, and its artist |
| `deezer-album:<id>` | The album and its artist |
| `deezer-artist:<id>` | The artist |

## Pipeline

1. **Mirror.** A MusicBrainz database-only mirror from [musicbrainz-docker](https://github.com/metabrainz/musicbrainz-docker), replicated daily.
2. **Export.** `aurral_data/export.py` reads artists and release groups from the mirror as JSON lines: everything (`all`), what changed (`since <ISO time>`), or IDs on stdin.
3. **ListenBrainz.** `listenbrainz/reduce_artists.py` and `reduce_tracks.py` reduce one full dump, then each daily incremental, to per-user artist, recording and release counts.
4. **Similarity.** `similarity/mb_features.sql` exports MusicBrainz relationships, `top_users.py` keeps each user's top 1,000 artists, and `similarity/build.py` scores candidates with the LightGBM model in `similarity/model` and writes `similar.parquet`.
5. **Build.** `aurral_data/build.py` keeps a DuckDB store. `ingest` upserts the entities an export carries, `stats` refreshes popularity, and `artists`, `albums` and `genres` upload only files whose content changed. `enrich` seeds bios and images, which later builds reapply.

`deploy/daily.sh` runs at 05:00, after MusicBrainz replication: it reduces new ListenBrainz incremental dumps, exports what changed since the last replication watermark, and rebuilds. The first run each month also rebuilds similar artists (`deploy/monthly.sh`) and refreshes popularity.

## What a run can cost

R2 charges $4.50 per million files written, and D1 charges $1.00 per million rows written past the 50 million a month the Workers Paid plan includes. A normal night writes tens of thousands of files and costs nothing. A format change, a lost state file, or the monthly refresh can touch millions.

- **Upload limit.** `artists`, `albums` and `genres` each count the files that changed before uploading any. Past `UPLOAD_LIMIT` (default 100,000) the step uploads nothing, sends the alert with the count and the price, and exits with code 3. To publish, run `ALLOW_BULK=1 sh deploy/daily.sh`. `DRY_RUN=1` gives the count without the alert.
- **ID lookup limit.** `ids.py sync` holds the same way past `IDS_LIMIT` (default 200,000) changed rows, and does nothing until `ids.py seed` has sent the first copy. `seed` sends everything that differs, so run it early in a billing month.
- **State.** `published.db`, `search-state.db` and `ids.duckdb` in `WORK` record what Cloudflare already has. Without them the next run sends everything again. Each good run copies them to `$DATA_DIR/state-backup/`. To restore, stop the timer and copy them back into `WORK`.
- **Crashes.** The unit restarts a failed run up to three times, five minutes apart. Every step picks up where it stopped. A held upload does not restart.
- **Silence.** A run that never starts sends no alert. `deploy/watch.sh` reads `_meta/status.json` and alerts when the last good run is more than 30 hours old. Run it from `aurral-data-watch.timer` on a different host than the build, with `GOTIFY_URL` and `GOTIFY_TOKEN` in `/etc/aurral-data-watch.env`.

## Setup

On a Debian host with Docker:

```sh
git clone https://github.com/metabrainz/musicbrainz-docker.git /opt/musicbrainz-docker
cd /opt/musicbrainz-docker
cp /path/to/aurral-data/mirror/*.yml local/compose/
admin/configure with alt-db-only-mirror
admin/configure add local/compose/memory-settings.yml local/compose/expose-db.yml
docker compose build
docker compose run --rm musicbrainz createdb.sh -fetch
admin/set-replication-token
admin/configure add replication-token replication-cron
docker compose up -d
```

Then `apt install libgomp1` (LightGBM needs it), a Python virtualenv with this project's dependencies, and an R2 or S3 bucket in `R2_ENDPOINT`, `R2_BUCKET`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY`. The build store lives in `WORK` (default `/var/lib/aurral-data`); keep it on an SSD, since a full build reads it at random. `DRY_RUN=1` builds without uploading, logs how many files differ from what is published, and writes samples and content hashes to the work directory.

## Credits

The MusicBrainz SQL comes from the Lidarr metadata server by way of [blampe/hearring-aid](https://github.com/blampe/hearring-aid) and [statichum/brainzmash-hearring-aid](https://github.com/statichum/brainzmash-hearring-aid). Data comes from [MusicBrainz](https://musicbrainz.org) and [ListenBrainz](https://listenbrainz.org) under their licenses.

GPL-3.0, like the code it grew from.
