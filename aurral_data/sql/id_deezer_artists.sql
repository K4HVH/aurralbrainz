SELECT DISTINCT 'deezer-artist:' || substring(url.url from 'deezer\.com/(?:[a-z]{2}/)?artist/(\d+)') AS key, artist.gid
  FROM l_artist_url
         JOIN url ON url.id = l_artist_url.entity1
         JOIN artist ON artist.id = l_artist_url.entity0
 WHERE url.url LIKE '%deezer.com/%'
   AND substring(url.url from 'deezer\.com/(?:[a-z]{2}/)?artist/(\d+)') IS NOT NULL
