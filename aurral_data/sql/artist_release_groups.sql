SELECT artist.gid AS artist, release_group.gid AS gid
  FROM release_group
         JOIN artist_credit_name ON artist_credit_name.artist_credit = release_group.artist_credit
         JOIN artist ON artist_credit_name.artist = artist.id
 WHERE artist.gid = ANY($1::uuid[])
   AND artist_credit_name.position = 0
