-- Crease · player nicknames for search (docs/PRD.md, default list for player_aliases).
-- Run as the owner: db/load.py seed. Safe to run again.
-- Always map by player_id: some names belong to more than one player (two Rohit Sharmas).
INSERT INTO player_aliases (alias, player_id) VALUES
    ('SKY',           669),   -- Suryakumar Yadav
    ('King Kohli',    3374),  -- Virat Kohli
    ('Boom Boom',     216),   -- Shahid Afridi
    ('Mahi',          1323),  -- MS Dhoni
    ('Hitman',        2055),  -- Rohit Sharma (India, Mumbai Indians), not player 2676 (Jammu & Kashmir)
    ('ABD',           3570),  -- AB de Villiers
    ('Universe Boss', 3968)   -- Chris Gayle
ON CONFLICT (alias) DO UPDATE SET player_id = EXCLUDED.player_id;
