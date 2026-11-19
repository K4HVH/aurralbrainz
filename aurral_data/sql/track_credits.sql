SELECT track.gid AS track,
       json_agg(json_build_object('id', artist.gid, 'name', artist_credit_name.name,
                                  'joinPhrase', artist_credit_name.join_phrase)
                ORDER BY artist_credit_name.position)::text AS credits
  FROM release_group
         JOIN release ON release.release_group = release_group.id
         JOIN medium ON medium.release = release.id
         JOIN track ON track.medium = medium.id
         JOIN artist_credit_name ON artist_credit_name.artist_credit = track.artist_credit
         JOIN artist ON artist.id = artist_credit_name.artist
 WHERE release_group.gid = ANY($1::uuid[])
 GROUP BY track.gid
