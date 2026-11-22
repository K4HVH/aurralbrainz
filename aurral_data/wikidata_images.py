"""Enrich artists missing images with Wikidata P18 photos into enrichment.db and build.duckdb."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import duckdb

root = Path(os.environ.get("DATA_DIR", ".")).resolve()
work = Path(os.environ.get("WORK", root / "work"))
ENRICHMENT = Path(os.environ.get("ENRICHMENT", root / "enrichment.db"))
USER_AGENT = "aurral-data/1.0 (https://data.aurral.org; contact@aurral.org)"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
BATCH_SIZE = 50
WORKERS = int(os.environ.get("WIKIDATA_WORKERS", "4"))
PHOTO_WIDTH = 960
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
QID_RE = re.compile(r"https?://(?:www\.)?wikidata\.org/wiki/(Q\d+)\b", re.IGNORECASE)


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def extract_qid(doc_text: str) -> str | None:
    match = QID_RE.search(doc_text)
    return match.group(1).upper() if match else None


def pick_p18_filename(entity: dict) -> str | None:
    claims = entity.get("claims", {}).get("P18") or []
    preferred = [c for c in claims if c.get("rank") == "preferred"]
    normal = [c for c in claims if c.get("rank") != "deprecated"]
    for claim in preferred + normal:
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if not isinstance(value, str):
            continue
        name = value.strip()
        if not name:
            continue
        if Path(name).suffix.lower() in PHOTO_EXTS:
            return name
    return None


def commons_url(filename: str) -> str:
    canon = filename.strip().replace(" ", "_")
    canon = canon[0].upper() + canon[1:]
    digest = hashlib.md5(canon.encode("utf-8")).hexdigest()
    encoded = urllib.parse.quote(canon, safe="")
    return f"https://upload.wikimedia.org/wikipedia/commons/{digest[0]}/{digest[:2]}/{encoded}"


def fetch_batch(qids: list[str]) -> dict[str, str | None]:
    params = urllib.parse.urlencode(
        {
            "action": "wbgetentities",
            "ids": "|".join(qids),
            "props": "claims",
            "format": "json",
        }
    )
    url = f"{WIKIDATA_API}?{params}"
    for attempt in range(6):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read())
            entities = payload.get("entities") or {}
            out: dict[str, str | None] = {}
            for qid in qids:
                entity = entities.get(qid)
                filename = pick_p18_filename(entity) if isinstance(entity, dict) else None
                out[qid] = commons_url(filename) if filename else None
            return out
        except urllib.error.HTTPError as err:
            if err.code in (429, 500, 502, 503, 504) and attempt < 5:
                retry_after = err.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else (2.0 * (2**attempt))
                time.sleep(min(wait, 60.0))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt < 5:
                time.sleep(2.0 * (2**attempt))
                continue
            raise
    return {}


def init_enrichment(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS enrichment (mbid TEXT PRIMARY KEY, overview TEXT, images TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS wikidata_checked (qid TEXT PRIMARY KEY, image_url TEXT, checked_at INTEGER NOT NULL)"
    )
    db.commit()


def load_candidates(con: duckdb.DuckDBPyConnection, limit: int | None) -> list[tuple[str, str]]:
    sql = """
        SELECT c.id::VARCHAR, c.doc
        FROM core c
        LEFT JOIN artist_stats s ON s.artist = c.id
        WHERE c.image IS NULL
          AND c.doc LIKE '%wikidata.org/wiki/Q%'
        ORDER BY coalesce(s.listeners, 0) DESC, c.id
    """
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    candidates: list[tuple[str, str]] = []
    for mbid, doc_text in con.execute(sql).fetchall():
        qid = extract_qid(doc_text)
        if qid:
            candidates.append((mbid, qid))
    return candidates


def save_enrichment_images(db: sqlite3.Connection, updates: list[tuple[str, str]]) -> None:
    if not updates:
        return
    mbids = [mbid for mbid, _ in updates]
    existing: dict[str, tuple[str | None, list]] = {}
    for start in range(0, len(mbids), 500):
        chunk = mbids[start : start + 500]
        placeholders = ",".join("?" * len(chunk))
        for mbid, overview, images_json in db.execute(
            f"SELECT mbid, overview, images FROM enrichment WHERE mbid IN ({placeholders})",
            chunk,
        ):
            existing[mbid] = (overview, json.loads(images_json))
    rows = []
    for mbid, image_url in updates:
        overview, saved = existing.get(mbid, (None, []))
        if not saved:
            saved = [{"CoverType": "Artist", "Url": image_url}]
        rows.append((mbid, overview, json.dumps(saved, ensure_ascii=False)))
    db.executemany("INSERT OR REPLACE INTO enrichment VALUES (?, ?, ?)", rows)
    db.commit()


def apply_to_duckdb(con: duckdb.DuckDBPyConnection, updates: list[tuple[str, str]]) -> int:
    if not updates:
        return 0
    staged_path = work / "wikidata-images.jsonl"
    by_mbid = dict(updates)
    mbids = list(by_mbid.keys())
    written = 0
    with staged_path.open("w") as out:
        for start in range(0, len(mbids), 5_000):
            chunk = mbids[start : start + 5_000]
            rows = con.execute(
                "SELECT id::VARCHAR, doc FROM core WHERE id::VARCHAR IN (SELECT unnest(?::VARCHAR[]))",
                [chunk],
            ).fetchall()
            for mbid, doc_text in rows:
                image_url = by_mbid.get(mbid)
                if not image_url:
                    continue
                doc = json.loads(doc_text)
                if doc.get("images"):
                    continue
                doc["images"] = [{"kind": "Artist", "url": image_url}]
                out.write(
                    json.dumps(
                        {"id": mbid, "image": image_url, "doc": json.dumps(doc, ensure_ascii=False)},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                written += 1
    if written:
        con.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE wikidata_updates AS
            SELECT * FROM read_json(
                '{staged_path}',
                format='newline_delimited',
                columns={{'id': 'UUID', 'image': 'VARCHAR', 'doc': 'VARCHAR'}},
                maximum_object_size=268435456
            )
            """
        )
        con.execute(
            """
            UPDATE core
            SET image = u.image, doc = u.doc
            FROM wikidata_updates u
            WHERE core.id = u.id AND core.image IS NULL
            """
        )
        con.execute("DROP TABLE wikidata_updates")
    staged_path.unlink(missing_ok=True)
    return written


def run(limit: int | None = None) -> None:
    db = sqlite3.connect(ENRICHMENT)
    init_enrichment(db)
    con = duckdb.connect(str(work / "build.duckdb"), read_only=True)
    candidates = load_candidates(con, limit)
    con.close()
    log(f"wikidata: {len(candidates)} artists missing images with Wikidata links")
    if not candidates:
        db.close()
        return

    checked: dict[str, str | None] = dict(
        db.execute("SELECT qid, image_url FROM wikidata_checked").fetchall()
    )
    qids_to_fetch = sorted({qid for _, qid in candidates if qid not in checked})
    log(f"wikidata: {len(qids_to_fetch)} uncached QIDs to fetch ({len(checked)} cached)")

    batches = [qids_to_fetch[i : i + BATCH_SIZE] for i in range(0, len(qids_to_fetch), BATCH_SIZE)]
    done_batches = 0
    found_new = 0
    now = int(time.time())
    pending_rows: list[tuple[str, str | None, int]] = []

    if batches:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {pool.submit(fetch_batch, batch): batch for batch in batches}
            for future in as_completed(futures):
                result = future.result()
                for qid, image_url in result.items():
                    checked[qid] = image_url
                    pending_rows.append((qid, image_url, now))
                    if image_url:
                        found_new += 1
                done_batches += 1
                if len(pending_rows) >= 2_500:
                    db.executemany(
                        "INSERT OR REPLACE INTO wikidata_checked VALUES (?, ?, ?)", pending_rows
                    )
                    db.commit()
                    pending_rows.clear()
                if done_batches % 200 == 0 or done_batches == len(batches):
                    log(
                        f"wikidata: {done_batches}/{len(batches)} batches fetched, {found_new} photos found"
                    )
        if pending_rows:
            db.executemany("INSERT OR REPLACE INTO wikidata_checked VALUES (?, ?, ?)", pending_rows)
            db.commit()

    updates = [(mbid, checked[qid]) for mbid, qid in candidates if checked.get(qid)]
    log(f"wikidata: applying {len(updates)} artist photos to enrichment.db and build.duckdb")
    save_enrichment_images(db, updates)
    con = duckdb.connect(str(work / "build.duckdb"))
    applied = apply_to_duckdb(con, updates)
    log(f"wikidata: updated {applied} artists in build.duckdb")

    con.close()
    db.close()


if __name__ == "__main__":
    limit_arg = None
    if len(sys.argv) >= 3 and sys.argv[1] == "--limit":
        limit_arg = int(sys.argv[2])
    run(limit=limit_arg)
