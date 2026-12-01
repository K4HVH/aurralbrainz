import json
import os
import sys
import time
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np

lab = Path(sys.argv[1])
target_file = Path(sys.argv[2])
model = Path(__file__).resolve().parent / "model"
out_dir = lab / "similar-batches"
out_dir.mkdir(parents=True, exist_ok=True)
MIN_USERS = 5
MIN_CO = 3
CANDIDATES = 200
TOP_N = 50
BATCH = 100
POPULARITY_PENALTY = 0.2
booster = lgb.Booster(model_file=str(model / "rerank.txt"))
columns = json.loads((model / "features.json").read_text())["features"]


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)


con = duckdb.connect()
con.execute(f"SET memory_limit='{os.environ.get('DUCKDB_MEMORY', '7GB')}'")
con.execute(f"SET threads={os.environ.get('DUCKDB_THREADS', '4')}")
con.execute(f"SET temp_directory='{os.environ.get('DUCKDB_TEMP', lab / 'tmp')}'")
con.execute("SET preserve_insertion_order=false")
con.execute(f"CREATE TABLE ua AS SELECT user_id, mbid, r, ln(1 + w) AS lw FROM read_parquet('{lab}/reduced/top_1000/*.parquet')")
con.execute("""
    CREATE TABLE pop AS
    SELECT mbid, count(*) AS n, sum(lw * lw) FILTER (WHERE r <= 300) AS q300, sum(lw * lw) AS q1000
    FROM ua GROUP BY mbid
""")
mb = lab / "mb"
con.execute(f"""
    CREATE TABLE rel AS
    SELECT artist0 AS x, artist1 AS y, relation FROM read_csv('{mb}/mb-artist-artist.csv')
    UNION ALL SELECT artist1, artist0, relation FROM read_csv('{mb}/mb-artist-artist.csv')
""")
con.execute(f"CREATE TABLE lbl AS SELECT DISTINCT artist, label FROM read_csv('{mb}/mb-artist-label.csv')")
con.execute(f"CREATE TABLE tags AS SELECT artist, tag, ln(1 + count) AS wt, is_genre FROM read_csv('{mb}/mb-artist-tag.csv')")
con.execute("CREATE TABLE tagnorm AS SELECT artist, sqrt(sum(wt * wt)) AS norm FROM tags GROUP BY artist")
con.execute(f"CREATE TABLE meta AS SELECT artist, area, begin_year FROM read_csv('{mb}/mb-artist.csv')")
seeds = [m for (m,) in con.execute(f"SELECT mbid FROM pop WHERE n >= {MIN_USERS} ORDER BY mbid").fetchall()]
log(f"loaded, {len(seeds)} seeds")

for start in range(0, len(seeds), BATCH):
    target = out_dir / f"{start // BATCH:05d}.parquet"
    if target.exists():
        continue
    con.execute("CREATE OR REPLACE TEMP TABLE seeds (mbid VARCHAR)")
    con.executemany("INSERT INTO seeds VALUES (?)", [[m] for m in seeds[start:start + BATCH]])
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE c AS
        WITH pairs AS (
            SELECT s.mbid AS a, o.mbid AS b,
                   count(*) FILTER (WHERE s.r <= 300 AND o.r <= 300) AS c300, count(*) AS c1000,
                   sum(s.lw * o.lw) FILTER (WHERE s.r <= 300 AND o.r <= 300) AS w300, sum(s.lw * o.lw) AS w1000
            FROM (SELECT ua.* FROM ua JOIN seeds USING (mbid)) s
            JOIN ua o ON o.user_id = s.user_id AND o.mbid <> s.mbid
            GROUP BY ALL HAVING count(*) >= {MIN_CO}
        ), scored AS (
            SELECT p.*,
                   (w1000 / pow(pb.q1000, 0.65)) * (c1000 / (c1000 + 60.0)) AS sa,
                   CASE WHEN c300 >= {MIN_CO} THEN (w300 / pow(pb.q300, 0.75)) * (c300 / (c300 + 30.0)) END AS sb
            FROM pairs p JOIN pop pb ON pb.mbid = p.b
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY a ORDER BY sa DESC) AS ra,
                      row_number() OVER (PARTITION BY a ORDER BY sb DESC NULLS LAST) AS rb
            FROM scored
        ), cand AS (
            SELECT a, b, c300, c1000, w300, w1000 FROM ranked WHERE ra <= {CANDIDATES} OR rb <= {CANDIDATES}
            UNION ALL
            SELECT DISTINCT s.mbid, o.y, 0, 0, 0.0, 0.0 FROM seeds s JOIN rel o ON o.x = s.mbid WHERE o.y <> s.mbid
            UNION ALL
            SELECT DISTINCT s.mbid, r2.x, 0, 0, 0.0, 0.0
            FROM seeds s JOIN rel r1 ON r1.x = s.mbid AND r1.relation = 'member of band'
            JOIN rel r2 ON r2.y = r1.y AND r2.relation = 'member of band' AND r2.x <> s.mbid
        )
        SELECT a, b, max(c300) AS c300, max(c1000) AS c1000, max(w300) AS w300, max(w1000) AS w1000
        FROM cand GROUP BY a, b
    """)
    df = con.execute("""
        WITH f AS (
            SELECT c.a, c.b,
                ln(1 + c.c300) AS lc300, ln(1 + c.c1000) AS lc1000, ln(1 + c.w300) AS lw300, ln(1 + c.w1000) AS lw1000,
                ln(1 + coalesce(pa.n, 0)) AS lna, ln(1 + coalesce(pb.n, 0)) AS lnb,
                coalesce(c.c1000 / nullif(pb.n, 0), 0) AS share_b, coalesce(c.c1000 / nullif(pa.n, 0), 0) AS share_a,
                coalesce(ln(1 + (c.w1000 / pow(pb.q1000, 0.65)) * (c.c1000 / (c.c1000 + 60.0))), 0) AS sa,
                coalesce(ln(1 + (c.w300 / pow(pb.q300, 0.75)) * (c.c300 / (c.c300 + 30.0))), 0) AS sb,
                (pa.n < 600)::INT AS tail
            FROM c LEFT JOIN pop pa ON pa.mbid = c.a LEFT JOIN pop pb ON pb.mbid = c.b
        ), fr AS (
            SELECT f.*,
                (EXISTS (SELECT 1 FROM rel r WHERE r.x = f.a AND r.y = f.b))::INT AS rel_direct,
                (EXISTS (SELECT 1 FROM rel r WHERE r.x = f.a AND r.y = f.b AND r.relation IN ('member of band', 'subgroup')))::INT AS rel_member,
                (EXISTS (SELECT 1 FROM rel r WHERE r.x = f.a AND r.y = f.b AND r.relation = 'collaboration'))::INT AS rel_collab,
                (EXISTS (SELECT 1 FROM rel r1 JOIN rel r2 ON r2.y = r1.y AND r2.x = f.b
                         WHERE r1.x = f.a AND r1.relation = 'member of band' AND r2.relation = 'member of band'))::INT AS rel_shared_group,
                (EXISTS (SELECT 1 FROM lbl l1 JOIN lbl l2 ON l2.label = l1.label AND l2.artist = f.b WHERE l1.artist = f.a))::INT AS same_label
            FROM f
        ), tagsim AS (
            SELECT c.a, c.b,
                sum(t1.wt * t2.wt) / max(n1.norm * n2.norm) AS tag_cos,
                sum(t1.wt * t2.wt) FILTER (WHERE t1.is_genre) / max(n1.norm * n2.norm) AS genre_cos
            FROM c JOIN tags t1 ON t1.artist = c.a JOIN tags t2 ON t2.artist = c.b AND t2.tag = t1.tag
            JOIN tagnorm n1 ON n1.artist = c.a JOIN tagnorm n2 ON n2.artist = c.b
            GROUP BY c.a, c.b
        )
        SELECT fr.*, coalesce(ts.tag_cos, 0) AS tag_cos, coalesce(ts.genre_cos, 0) AS genre_cos,
            (ma.area IS NOT NULL AND ma.area = mb.area)::INT AS same_area,
            coalesce(least(abs(ma.begin_year - mb.begin_year), 40), 40) / 40.0 AS year_gap,
            (ma.begin_year IS NULL OR mb.begin_year IS NULL)::INT AS year_missing
        FROM fr LEFT JOIN tagsim ts USING (a, b)
        LEFT JOIN meta ma ON ma.artist = fr.a LEFT JOIN meta mb ON mb.artist = fr.b
    """).df().fillna(0)
    df["no_co"] = (df["lc1000"] == 0).astype(int)
    for col in ["sa", "sb", "lc1000", "tag_cos"]:
        df[f"rank_{col}"] = np.log1p(df.groupby("a")[col].rank(ascending=False, method="first"))
        df[f"rel_{col}"] = df[col] / df.groupby("a")[col].transform("max").replace(0, 1)
    df["pop_gap"] = df["lnb"] - df["lna"]
    df["score"] = booster.predict(df[columns])
    df = df.sort_values(["a", "score", "b"], ascending=[True, False, True])
    df["rank"] = df.groupby("a").cumcount() + 1
    out = df[df["rank"] <= TOP_N][["a", "rank", "b", "score"]].rename(columns={"a": "artist", "b": "similar"})
    con.from_df(out).write_parquet(f"{target}.part")
    Path(f"{target}.part").rename(target)
    if (start // BATCH) % 100 == 0:
        log(f"{start + BATCH}/{len(seeds)}")
log("scored, combining")
con.execute(f"""
    CREATE TABLE names AS SELECT mbid, arg_max(name, n) AS name FROM (
        SELECT mbid, name, sum(n) AS n FROM read_parquet('{lab}/reduced/names/*.parquet') GROUP BY ALL
    ) GROUP BY mbid
""")
con.execute(f"CREATE TABLE mbnames AS SELECT artist, name FROM read_csv('{mb}/mb-artist-name.csv')")
con.execute(f"""
    COPY (
        SELECT artist, row_number() OVER (PARTITION BY artist ORDER BY adjusted DESC, "similar") AS rank, "similar", name,
               round(adjusted, 1) AS score
        FROM (
            SELECT t.artist, t.similar, coalesce(m.name, n.name) AS name,
                   t.score - {POPULARITY_PENALTY} * ln(coalesce(p.n, 1)) AS adjusted
            FROM read_parquet('{out_dir}/*.parquet') t
            LEFT JOIN mbnames m ON m.artist = t.similar LEFT JOIN names n ON n.mbid = t.similar
            LEFT JOIN pop p ON p.mbid = t.similar
        )
    ) TO '{target_file}' (FORMAT parquet, COMPRESSION zstd)
""")
log("done")
