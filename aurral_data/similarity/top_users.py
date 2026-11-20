import os
import sys
from pathlib import Path

import duckdb

reduced = Path(sys.argv[1])
BUCKETS = 64
TOP = 1000
buckets = reduced / "buckets"
top_dir = reduced / "top_1000"
top_dir.mkdir(parents=True, exist_ok=True)
con = duckdb.connect()
con.execute(f"SET memory_limit='{os.environ.get('DUCKDB_MEMORY', '7GB')}'")
con.execute(f"SET threads={os.environ.get('DUCKDB_THREADS', '4')}")
con.execute(f"SET temp_directory='{reduced / 'tmp'}'")
if not (buckets / "DONE").exists():
    con.execute(f"""
        COPY (SELECT user_id % {BUCKETS} AS bucket, user_id, mbid, listens
              FROM read_parquet('{reduced}/user_artist/*.parquet'))
        TO '{buckets}' (FORMAT parquet, PARTITION_BY (bucket), OVERWRITE_OR_IGNORE)
    """)
    (buckets / "DONE").touch()
for bucket in range(BUCKETS):
    target = top_dir / f"{bucket}.parquet"
    if target.exists():
        continue
    con.execute(f"""
        COPY (
            SELECT user_id, mbid, w, r FROM (
                SELECT user_id, mbid, w, row_number() OVER (PARTITION BY user_id ORDER BY w DESC, mbid) AS r
                FROM (SELECT user_id, mbid, sum(listens) AS w
                      FROM read_parquet('{buckets}/bucket={bucket}/*.parquet') GROUP BY ALL)
                WHERE w >= 3
            ) WHERE r <= {TOP}
        ) TO '{target}.part' (FORMAT parquet)
    """)
    Path(f"{target}.part").rename(target)
print("done", flush=True)
