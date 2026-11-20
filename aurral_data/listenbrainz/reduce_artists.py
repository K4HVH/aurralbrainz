import os
import shutil
import sys
import tarfile
from pathlib import Path

import duckdb

out_dir = Path(sys.argv[1])
sources = [Path(p) for p in sys.argv[2:]]
recent_from = "2023-11-01"
tmp = out_dir / "tmp"
for sub in ("user_artist", "names", "tmp"):
    (out_dir / sub).mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute(f"SET memory_limit='{os.environ.get('DUCKDB_MEMORY', '7GB')}'")
con.execute(f"SET threads={os.environ.get('DUCKDB_THREADS', '4')}")
con.execute(f"SET temp_directory='{tmp}'")


def reduce(file: Path, stem: str) -> bool:
    target = out_dir / "user_artist" / f"{stem}.parquet"
    if target.exists():
        return False
    con.execute(f"""
        COPY (
            SELECT user_id, mbid, count(*) AS listens,
                   count(*) FILTER (WHERE listened_at >= TIMESTAMP '{recent_from}') AS recent
            FROM (SELECT user_id, listened_at, unnest(artist_credit_mbids) AS mbid
                  FROM read_parquet('{file}')
                  WHERE artist_credit_mbids IS NOT NULL)
            GROUP BY ALL
        ) TO '{target}.part' (FORMAT parquet)
    """)
    con.execute(f"""
        COPY (
            SELECT artist_credit_mbids[1] AS mbid, artist_name AS name, count(*) AS n
            FROM read_parquet('{file}')
            WHERE len(artist_credit_mbids) = 1
            GROUP BY ALL
        ) TO '{out_dir / 'names' / f'{stem}.parquet'}' (FORMAT parquet)
    """)
    Path(f"{target}.part").rename(target)
    return True


for source in sources:
    if source.suffix == ".parquet":
        reduce(source, f"{source.parent.name}-{source.stem}")
        print(source, flush=True)
        continue
    with tarfile.open(source, "r:") as archive:
        for member in archive:
            if not member.name.endswith(".parquet"):
                continue
            stem = f"{Path(member.name).parent.name}-{Path(member.name).stem}"
            if (out_dir / "user_artist" / f"{stem}.parquet").exists():
                continue
            extracted = tmp / f"{stem}.parquet"
            with archive.extractfile(member) as reader, extracted.open("wb") as writer:
                shutil.copyfileobj(reader, writer, 16 << 20)
            reduce(extracted, stem)
            extracted.unlink()
            print(member.name, member.size, flush=True)
