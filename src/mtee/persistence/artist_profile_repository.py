"""Core store of the artist profiles: display image, source links and the liked mark (plan 139).

Tables ``profile_artists`` and ``profile_artist_links`` (migration 032). Keys are already normalized
artist keys: the repository never normalizes them. A profile survives an artist with no track
left. No tag is written from these tables.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from mtee.persistence.database import Database

__all__ = ["ArtistProfile", "ArtistProfileRepository", "ArtistProfileSnapshot"]


@dataclass(frozen=True, slots=True)
class ArtistProfile:
    """What the user chose for one artist."""

    key: str
    image_file: str
    liked: bool
    links: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Stored:
    """One stored profile row with its links, kept as it is for a restore."""

    image_file: str
    liked: int
    updated_at_utc: str
    links: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArtistProfileSnapshot:
    """The stored rows of some keys, absent keys included, to restore them exactly."""

    entries: tuple[tuple[str, _Stored | None], ...]


class ArtistProfileRepository:
    """Read and write the profiles of the artists."""

    def __init__(self, database: Database) -> None:
        self._database = database

    # ------------------------------------------------------------------ reads

    def profile(self, key: str) -> ArtistProfile | None:
        """Return the profile of ``key``, or ``None`` when it has none."""
        stored = self._stored(key)
        if stored is None:
            return None
        return ArtistProfile(key, stored.image_file, bool(stored.liked), stored.links)

    def profiles(self) -> dict[str, ArtistProfile]:
        """Return every profile, keyed by the artist key."""
        connection = self._database.connection()
        rows = connection.execute(
            "SELECT artist_key,image_file,liked FROM profile_artists ORDER BY artist_key"
        ).fetchall()
        links: dict[str, list[str]] = {}
        for row in connection.execute(
            "SELECT artist_key,url FROM profile_artist_links ORDER BY artist_key,position"
        ).fetchall():
            links.setdefault(str(row["artist_key"]), []).append(str(row["url"]))
        return {
            str(row["artist_key"]): ArtistProfile(
                str(row["artist_key"]),
                str(row["image_file"]),
                bool(row["liked"]),
                tuple(links.get(str(row["artist_key"]), ())),
            )
            for row in rows
        }

    # ------------------------------------------------------------------ writes

    def set_liked(self, key: str, liked: bool) -> None:
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO profile_artists(artist_key,liked,updated_at_utc) VALUES(?,?,?) "
                "ON CONFLICT(artist_key) DO UPDATE SET liked=excluded.liked,"
                "updated_at_utc=excluded.updated_at_utc",
                (key, 1 if liked else 0, _now()),
            )

    def set_image(self, key: str, file_name: str) -> None:
        """Store the image file name of ``key``; an empty name removes the image."""
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO profile_artists(artist_key,image_file,updated_at_utc) VALUES(?,?,?) "
                "ON CONFLICT(artist_key) DO UPDATE SET image_file=excluded.image_file,"
                "updated_at_utc=excluded.updated_at_utc",
                (key, file_name, _now()),
            )

    def set_links(self, key: str, urls: list[str] | tuple[str, ...]) -> None:
        """Replace the links of ``key`` by ``urls``, kept in the given order."""
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO profile_artists(artist_key,updated_at_utc) VALUES(?,?) "
                "ON CONFLICT(artist_key) DO UPDATE SET updated_at_utc=excluded.updated_at_utc",
                (key, _now()),
            )
            connection.execute("DELETE FROM profile_artist_links WHERE artist_key=?", (key,))
            _insert_links(connection, key, urls)

    def move(self, old_key: str, new_key: str) -> None:
        """Move the profile of ``old_key`` to ``new_key`` (a rename or a merge).

        Without a profile on ``new_key`` the old row is re-keyed. With one, the target keeps its
        name and its image (the source image is used only when the target has none), its links
        come first followed by the source links not already present, and it is liked when either
        was. The source row is removed. Nothing happens when ``old_key`` has no profile.
        """
        if old_key == new_key:
            return
        source = self._stored(old_key)
        if source is None:
            return
        target = self._stored(new_key)
        with self._database.transaction() as connection:
            if target is None:
                connection.execute(
                    "UPDATE profile_artists SET artist_key=? WHERE artist_key=?",
                    (new_key, old_key),
                )
                connection.execute(
                    "UPDATE profile_artist_links SET artist_key=? WHERE artist_key=?",
                    (new_key, old_key),
                )
                return
            merged_links = list(target.links)
            merged_links.extend(url for url in source.links if url not in merged_links)
            merged = _Stored(
                image_file=target.image_file or source.image_file,
                liked=1 if (target.liked or source.liked) else 0,
                updated_at_utc=_now(),
                links=tuple(merged_links),
            )
            _delete_rows(connection, old_key)
            _delete_rows(connection, new_key)
            _insert_stored(connection, new_key, merged)

    def snapshot(self, keys: list[str] | tuple[str, ...]) -> ArtistProfileSnapshot:
        """Capture the stored rows of ``keys``, absent keys included."""
        entries: list[tuple[str, _Stored | None]] = []
        seen: set[str] = set()
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            entries.append((key, self._stored(key)))
        return ArtistProfileSnapshot(tuple(entries))

    def restore(self, snapshot: ArtistProfileSnapshot) -> None:
        """Put back the rows captured by ``snapshot``, exactly as they were."""
        with self._database.transaction() as connection:
            for key, stored in snapshot.entries:
                _delete_rows(connection, key)
                if stored is not None:
                    _insert_stored(connection, key, stored)

    # ------------------------------------------------------------------ helpers

    def _stored(self, key: str) -> _Stored | None:
        connection = self._database.connection()
        row = connection.execute(
            "SELECT image_file,liked,updated_at_utc FROM profile_artists WHERE artist_key=?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        links = connection.execute(
            "SELECT url FROM profile_artist_links WHERE artist_key=? ORDER BY position", (key,)
        ).fetchall()
        return _Stored(
            image_file=str(row["image_file"]),
            liked=int(row["liked"]),
            updated_at_utc=str(row["updated_at_utc"]),
            links=tuple(str(link["url"]) for link in links),
        )


def _delete_rows(connection: sqlite3.Connection, key: str) -> None:
    connection.execute("DELETE FROM profile_artist_links WHERE artist_key=?", (key,))
    connection.execute("DELETE FROM profile_artists WHERE artist_key=?", (key,))


def _insert_stored(connection: sqlite3.Connection, key: str, stored: _Stored) -> None:
    connection.execute(
        "INSERT INTO profile_artists(artist_key,image_file,liked,updated_at_utc) VALUES(?,?,?,?)",
        (key, stored.image_file, stored.liked, stored.updated_at_utc),
    )
    _insert_links(connection, key, stored.links)


def _insert_links(
    connection: sqlite3.Connection, key: str, urls: tuple[str, ...] | list[str]
) -> None:
    connection.executemany(
        "INSERT INTO profile_artist_links(artist_key,position,url) VALUES(?,?,?)",
        [(key, position, url) for position, url in enumerate(urls)],
    )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
