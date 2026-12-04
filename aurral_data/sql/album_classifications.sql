SELECT rg.gid, coalesce(pt.name, 'Other'),
       array_to_json(coalesce(secondary.types, ARRAY[]::text[])),
       array_to_json(coalesce(statuses.names, ARRAY[]::text[]))
FROM release_group rg
LEFT JOIN release_group_primary_type pt ON pt.id = rg.type
LEFT JOIN (
    SELECT j.release_group, array_agg(st.name::text) AS types
    FROM release_group_secondary_type_join j
    JOIN release_group_secondary_type st ON st.id = j.secondary_type
    GROUP BY j.release_group
) secondary ON secondary.release_group = rg.id
LEFT JOIN (
    SELECT r.release_group, array_agg(DISTINCT s.name::text) AS names
    FROM release r
    JOIN release_status s ON s.id = r.status
    GROUP BY r.release_group
) statuses ON statuses.release_group = rg.id
