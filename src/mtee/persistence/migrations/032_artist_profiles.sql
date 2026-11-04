-- The table names avoid the "artist" prefix, which is reserved for plugin tables (see 026).
-- Core artist profiles (plan 139): the display image, the source links and the "liked" mark of
-- an artist. artist_key is the normalized artist name (domain.artists.normalize_key); a profile
-- survives an artist that has no track left, so a re-scan or a failed write loses nothing.
-- image_file is a file name inside <data dir>/artist-images; it is empty when the artist has no
-- image. Links keep their order in position (0, 1, 2, ...). No tag is ever written from these
-- tables.
CREATE TABLE profile_artists (
    artist_key TEXT PRIMARY KEY,
    image_file TEXT NOT NULL DEFAULT '',
    liked INTEGER NOT NULL DEFAULT 0,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE profile_artist_links (
    artist_key TEXT NOT NULL,
    position INTEGER NOT NULL,
    url TEXT NOT NULL,
    PRIMARY KEY (artist_key, position)
);
