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

Merged MBIDs get a copy of the current file. Listener counts show one significant figure and lists sort on two, so a file only changes when its popularity really moves. Every list has a fixed order, so the same data always builds the same bytes.

Search lives in `search/`, a Cloudflare Worker on `data.aurral.org/v1/search*` (and legacy `/search/*`) backed by three Cloudflare D1 FTS5 databases (`aurral-search-artists`, `aurral-search-albums`, `aurral-search-tracks`) built by `aurral_data/search_index.py` and kept in sync daily by `aurral_data/search_sync.py`.

## Pipeline

1. **Mirror.** A MusicBrainz database-only mirror from [musicbrainz-docker](https://github.com/metabrainz/musicbrainz-docker), replicated daily.
2. **Export.** `aurral_data/export.py` reads artists and release groups from the mirror as JSON lines: everything (`all`), what changed (`since <ISO time>`), or IDs on stdin.
3. **ListenBrainz.** `listenbrainz/reduce_artists.py` and `reduce_tracks.py` reduce one full dump, then each daily incremental, to per-user artist, recording and release counts.
4. **Similarity.** `similarity/mb_features.sql` exports MusicBrainz relationships, `top_users.py` keeps each user's top 1,000 artists, and `similarity/build.py` scores candidates with the LightGBM model in `similarity/model` and writes `similar.parquet`.
5. **Build.** `aurral_data/build.py` keeps a DuckDB store. `ingest` upserts the entities an export carries, `stats` refreshes popularity, and `artists`, `albums` and `genres` upload only files whose content changed. `enrich` seeds bios and images, which later builds reapply.

`deploy/daily.sh` runs at 05:00, after MusicBrainz replication: it reduces new ListenBrainz incremental dumps, exports what changed since the last replication watermark, and rebuilds. The first run each month also rebuilds similar artists (`deploy/monthly.sh`) and refreshes popularity.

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

Then `apt install libgomp1` (LightGBM needs it), a Python virtualenv with this project's dependencies, and an R2 or S3 bucket in `R2_ENDPOINT`, `R2_BUCKET`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY`. The build store lives in `WORK` (default `/var/lib/aurral-data`); keep it on an SSD, since a full build reads it at random. `DRY_RUN=1` builds without uploading and writes samples and content hashes to the work directory.

## Credits

The MusicBrainz SQL comes from the Lidarr metadata server by way of [blampe/hearring-aid](https://github.com/blampe/hearring-aid) and [statichum/brainzmash-hearring-aid](https://github.com/statichum/brainzmash-hearring-aid). Data comes from [MusicBrainz](https://musicbrainz.org) and [ListenBrainz](https://listenbrainz.org) under their licenses.

GPL-3.0, like the code it grew from.
