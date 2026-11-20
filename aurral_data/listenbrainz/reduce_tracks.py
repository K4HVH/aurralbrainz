import os
import shutil
import sys
import tarfile
from pathlib import Path

import duckdb

out_dir = Path(sys.argv[1])
source = Path(sys.argv[2])
tmp = out_dir / "tmp"
for sub in ("recording", "release", "tmp"):
    (out_dir / sub).mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute(f"SET memory_limit='{os.environ.get('DUCKDB_MEMORY', '7GB')}'")
con.execute(f"SET threads={os.environ.get('DUCKDB_THREADS', '4')}")
con.execute(f"SET temp_directory='{tmp}'")


def reduce(file: Path, stem: str) -> None:
    for kind in ("recording", "release"):
        target = out_dir / kind / f"{stem}.parquet"
        if target.exists():
            continue
        con.execute(f"""
            COPY (
                SELECT {kind}_mbid AS mbid, user_id, count(*) AS n
                FROM read_parquet('{file}')
                WHERE {kind}_mbid IS NOT NULL
                GROUP BY ALL
            ) TO '{target}.part' (FORMAT parquet)
        """)
        Path(f"{target}.part").rename(target)


with tarfile.open(source, "r:") as archive:
    for member in archive:
        if not member.name.endswith(".parquet"):
            continue
        stem = f"{Path(member.name).parent.name}-{Path(member.name).stem}"
        if all((out_dir / kind / f"{stem}.parquet").exists() for kind in ("recording", "release")):
            continue
        extracted = tmp / f"{stem}.parquet"
        with archive.extractfile(member) as reader, extracted.open("wb") as writer:
            shutil.copyfileobj(reader, writer)
        reduce(extracted, stem)
        extracted.unlink()
        print(stem, flush=True)
print("DONE", flush=True)
