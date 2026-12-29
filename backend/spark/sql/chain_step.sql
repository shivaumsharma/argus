-- Every unfinished pointer jumps to where its ancestor points, so its reach doubles each round.

SELECT
    c.user_id,
    COALESCE(up.ancestor, c.ancestor)   AS ancestor,
    c.depth + COALESCE(up.depth, 0)     AS depth,
    COALESCE(up.finished, c.finished)   AS finished
FROM chain c
LEFT JOIN chain up ON up.user_id = c.ancestor AND NOT c.finished
