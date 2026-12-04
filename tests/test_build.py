import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "aurral_data"))


def mbid(n: int) -> str:
    return str(UUID(int=n))


class BuildChurnTest(unittest.TestCase):
    def setUp(self):
        import build

        self.build = build
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(build, "work", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_shown_buckets_low_listener_counts(self):
        con = self.build.connect()
        try:
            cases = [
                (None, 0),
                (0, 0),
                (1, 0),
                (9, 0),
                (10, 10),
                (49, 10),
                (50, 50),
                (99, 50),
                (100, 100),
                (199, 100),
                (250, 200),
                (1234, 1000),
            ]
            for raw, expected in cases:
                actual = con.execute("SELECT shown(?)", [raw]).fetchone()[0]
                self.assertEqual(actual, expected, f"shown({raw})")
        finally:
            con.close()

    def test_publish_albums_skips_same_bucket_listener_changes(self):
        con = self.build.connect()
        try:
            con.execute(
                'CREATE TABLE album_docs (rg UUID, doc VARCHAR, aliases VARCHAR[], "listeners" BIGINT, "tracks_digest" VARCHAR, "dirty" BOOLEAN DEFAULT true)'
            )
            con.execute("CREATE TABLE album_stats (rg UUID, listeners BIGINT)")
            con.execute(
                "CREATE TABLE recordings (recording UUID, title VARCHAR, rg UUID, durationMs BIGINT, artist UUID, official BOOLEAN)"
            )
            con.execute("CREATE TABLE recording_stats (recording UUID, listeners BIGINT)")
            empty_doc = json.dumps({"id": "", "releases": []})
            rows = [
                (mbid(1), empty_doc, [], 2, None, False),
                (mbid(2), empty_doc, [], 20, None, False),
                (mbid(3), empty_doc, [], 9, None, False),
                (mbid(4), empty_doc, [], 40, None, False),
                (mbid(5), empty_doc, [], 2, None, True),
            ]
            for row in rows:
                con.execute("INSERT INTO album_docs VALUES (?, ?, ?, ?, ?, ?)", list(row))
            stats_rows = [
                (mbid(1), 8),
                (mbid(2), 40),
                (mbid(3), 10),
                (mbid(4), 50),
                (mbid(5), 3),
            ]
            for row in stats_rows:
                con.execute("INSERT INTO album_stats VALUES (?, ?)", list(row))
        finally:
            con.close()

        published = []
        publisher = self.build.Publisher(dry_run=True)
        self.addCleanup(publisher.state.close)
        self.addCleanup(publisher.sample.close)
        self.addCleanup(publisher.pool.shutdown)
        orig_add = publisher.add

        def capture(path, document, aliases=(), cache_control=self.build.CACHE_CONTROL):
            published.append((path, document["listeners"]))
            return orig_add(path, document, aliases, cache_control)

        publisher.add = capture
        self.build.publish_albums(publisher, None)
        self.assertEqual(
            sorted(published),
            sorted([
                (f"album/{mbid(3)}", 10),
                (f"album/{mbid(4)}", 50),
                (f"album/{mbid(5)}", 0),
            ]),
        )

    def test_changed_album_classifications_finds_additions_removals_and_status_changes(self):
        con = self.build.connect()
        self.addCleanup(con.close)
        con.execute("CREATE TABLE summaries (rg UUID, type VARCHAR, secondaryTypes VARCHAR[], releaseStatuses VARCHAR[])")
        con.executemany("INSERT INTO summaries VALUES (?, ?, ?, ?)", [
            (mbid(1), "Album", [], ["Official"]),
            (mbid(2), "Album", ["Live"], ["Official"]),
            (mbid(3), "Album", [], ["Promotion"]),
            (mbid(4), "Album", ["Compilation", "Live"], ["Bootleg", "Official"]),
            (mbid(5), "EP", [], ["Official"]),
        ])
        snapshot = Path(self.tmp.name) / "classifications.csv"
        with snapshot.open("w", newline="") as file:
            csv.writer(file).writerows([
                (mbid(1), "Album", '["Live"]', '["Official"]'),
                (mbid(2), "Album", '[]', '["Official"]'),
                (mbid(3), "Album", '[]', '["Official", "Promotion"]'),
                (mbid(4), "Album", '["Compilation", "Live"]', '["Bootleg", "Official"]'),
                (mbid(5), "Single", '[]', '["Official"]'),
                (mbid(6), "Album", '[]', '[]'),
            ])
        self.assertEqual(self.build.changed_album_classifications(con, snapshot), {mbid(n) for n in (1, 2, 3, 5, 6)})

    def test_artist_discography_hides_groups_with_only_unofficial_releases(self):
        con = self.build.connect()
        self.addCleanup(con.close)
        for name in ("core", "artist_albums", "summaries", "credits", "recordings"):
            _, columns = self.build.SCHEMAS[name]
            spec = ", ".join(f'"{col}" {kind}' for col, kind in columns.items())
            con.execute(f"CREATE TABLE {name} ({spec})")
        con.execute("CREATE TABLE album_stats (rg UUID, listeners BIGINT)")
        con.execute("CREATE TABLE recording_stats (recording UUID, listeners BIGINT)")
        con.execute('CREATE TABLE neighbours (artist UUID, rank BIGINT, "similar" UUID, name VARCHAR, score DOUBLE)')
        artist = mbid(10)
        cases = [
            (1, [], ["Official"]),
            (2, ["Live"], []),
            (3, [], ["Promotion"]),
            (4, [], ["Bootleg", "Pseudo-Release"]),
            (5, [], ["Official", "Promotion"]),
        ]
        con.executemany("INSERT INTO artist_albums VALUES (?, ?)", [(artist, mbid(n)) for n, _, _ in cases])
        con.executemany("""
            INSERT INTO summaries (rg, type, secondaryTypes, releaseStatuses, bootlegOnly)
            VALUES (?, 'Album', ?, ?, false)
        """, [(mbid(n), types, statuses) for n, types, statuses in cases])
        self.build.artist_pieces(con)
        albums = json.loads(con.execute("SELECT albums FROM piece_albums WHERE artist = ?", [artist]).fetchone()[0])
        self.assertEqual({album["id"]: album["secondaryTypes"] for album in albums}, {
            mbid(1): [], mbid(2): ["Live"], mbid(5): [],
        })

    def test_piece_similar_rounds_score_to_one_decimal(self):
        con = self.build.connect()
        try:
            for name in ("core", "artist_albums", "summaries", "credits", "recordings"):
                _, columns = self.build.SCHEMAS[name]
                spec = ", ".join(f'"{col}" {kind}' for col, kind in columns.items())
                con.execute(f"CREATE TABLE {name} ({spec})")
            con.execute("CREATE TABLE album_stats (rg UUID, listeners BIGINT)")
            con.execute("CREATE TABLE recording_stats (recording UUID, listeners BIGINT)")
            con.execute('CREATE TABLE neighbours (artist UUID, rank BIGINT, "similar" UUID, name VARCHAR, score DOUBLE)')
            con.execute("INSERT INTO core VALUES (?, 'Seed', NULL, [], '{}')", [mbid(1)])
            con.execute("INSERT INTO core VALUES (?, 'Match', NULL, ['rock'], '{}')", [mbid(2)])
            con.execute("INSERT INTO neighbours VALUES (?, 1, ?, 'Match', 1.26)", [mbid(1), mbid(2)])
            self.build.artist_pieces(con)
            similar = json.loads(con.execute('SELECT "similar" FROM piece_similar').fetchone()[0])
            self.assertEqual(similar[0]["score"], 1.3)
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
