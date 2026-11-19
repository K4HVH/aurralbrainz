BEGIN READ ONLY;
\copy (SELECT a0.gid AS artist0, a1.gid AS artist1, lt.name AS relation FROM musicbrainz.l_artist_artist l JOIN musicbrainz.link k ON k.id = l.link JOIN musicbrainz.link_type lt ON lt.id = k.link_type JOIN musicbrainz.artist a0 ON a0.id = l.entity0 JOIN musicbrainz.artist a1 ON a1.id = l.entity1) TO '/tmp/mb-artist-artist.csv' WITH CSV HEADER
\copy (SELECT a.gid AS artist, t.name AS tag, at.count, (g.id IS NOT NULL) AS is_genre FROM musicbrainz.artist_tag at JOIN musicbrainz.tag t ON t.id = at.tag JOIN musicbrainz.artist a ON a.id = at.artist LEFT JOIN musicbrainz.genre g ON g.name = t.name WHERE at.count > 0) TO '/tmp/mb-artist-tag.csv' WITH CSV HEADER
\copy (SELECT a.gid AS artist, lb.gid AS label, lt.name AS relation FROM musicbrainz.l_artist_label l JOIN musicbrainz.link k ON k.id = l.link JOIN musicbrainz.link_type lt ON lt.id = k.link_type JOIN musicbrainz.artist a ON a.id = l.entity0 JOIN musicbrainz.label lb ON lb.id = l.entity1) TO '/tmp/mb-artist-label.csv' WITH CSV HEADER
\copy (SELECT a.gid AS artist, ar.gid AS area, a.begin_date_year AS begin_year, a.type FROM musicbrainz.artist a LEFT JOIN musicbrainz.area ar ON ar.id = a.area) TO '/tmp/mb-artist.csv' WITH CSV HEADER
\copy (SELECT gid AS artist, name FROM musicbrainz.artist) TO '/tmp/mb-artist-name.csv' WITH CSV HEADER
COMMIT;
