SELECT DISTINCT 'deezer-album:' || substring(url.url from 'deezer\.com/(?:[a-z]{2}/)?album/(\d+)') AS key, release_group.gid
  FROM l_release_url
         JOIN url ON url.id = l_release_url.entity1
         JOIN release ON release.id = l_release_url.entity0
         JOIN release_group ON release_group.id = release.release_group
 WHERE url.url LIKE '%deezer.com/%'
   AND substring(url.url from 'deezer\.com/(?:[a-z]{2}/)?album/(\d+)') IS NOT NULL
