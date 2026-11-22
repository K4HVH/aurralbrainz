SELECT 'isrc:' || upper(isrc.isrc) AS key, recording.gid
  FROM isrc
         JOIN recording ON recording.id = isrc.recording
