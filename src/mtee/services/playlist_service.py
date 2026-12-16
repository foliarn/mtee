"""Playlist presentation and musical duplicate checks on local metadata."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mtee.domain.playlists import LIKED_PLAYLIST_ID, musical_identity, portable_snapshot
from mtee.domain.source_tracks import is_non_file_row, row_is_available
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.playlists_repository import PlaylistsRepository


class AmbiguousPlaylistAddError(ValueError):
    def __init__(self, track_ids: list[str]) -> None:
        super().__init__(
            "Some tracks have incomplete title or artist tags. Confirm distinct songs."
        )
        self.track_ids = track_ids


class PlaylistService:
    def __init__(self, repository: PlaylistsRepository, library: LibraryRepository) -> None:
        self.repository = repository
        self.library = library
        self.lock = threading.RLock()
        self._like_listeners: list[Callable[[], None]] = []

    def rows(self, identity: str) -> list[dict[str, Any]]:
        if identity == LIKED_PLAYLIST_ID:
            entries = [
                {"entry_id": "like:" + track_id, "track_id": track_id, "snapshot": {}}
                for track_id in self.repository.liked_ids()
            ]
        else:
            entries = self.repository.entries(identity)
        liked = set(self.repository.liked_ids())
        wanted = [entry["track_id"] for entry in entries if entry["track_id"]]
        by_id = {str(track["id"]): track for track in self.library.tracks_by_ids(wanted)}
        rows = []
        for entry in entries:
            track_id = entry["track_id"] or ""
            current = by_id.get(track_id, {}) if track_id else {}
            if current and is_non_file_row(current):
                # A track a plugin provides has no file: the plugin says whether it plays.
                available = row_is_available(current)
            else:
                available = bool(
                    current
                    and current.get("rootId")
                    and current.get("status") == "readable"
                    and Path(current["path"]).is_file()
                )
            row = dict(current or entry["snapshot"])
            row.update(
                {
                    "id": entry["entry_id"],
                    "entryId": entry["entry_id"],
                    "trackId": track_id,
                    "available": available,
                    "liked": track_id in liked,
                    "cover": row.get("cover", -1),
                    "artist": row.get("artist", ""),
                    "title": row.get("title", "Unavailable track"),
                    "key": row.get("key", ""),
                    "coverUrl": row.get("coverUrl", "") if available else "",
                }
            )
            rows.append(row)
        return rows

    def add(self, identity: str, track_ids: list[str], *, confirm_unknown: bool = False) -> int:
        with self.lock:
            playlist = self.repository.playlist(identity)
            existing = self.rows(identity)
            ids = {r["trackId"] for r in existing}
            musical = {key for r in existing if (key := musical_identity(r)) is not None}
            additions = []
            uncertain = []
            for track_id in dict.fromkeys(track_ids):
                track = self.library.track(track_id)
                if not track:
                    raise LookupError("A selected track is no longer in the library.")
                source = self.library.source_record(track_id)
                if source is not None and not source.snapshot.title:
                    track["identityUncertain"] = True
                key = musical_identity(track)
                if track_id in ids or (key is not None and key in musical):
                    continue
                if key is None and (existing or additions) and not confirm_unknown:
                    uncertain.append(track_id)
                additions.append({"track_id": track_id, "snapshot": portable_snapshot(track)})
                ids.add(track_id)
                if key is not None:
                    musical.add(key)
            if uncertain:
                raise AmbiguousPlaylistAddError(track_ids)
            if additions:
                self.repository.add_entries(identity, additions, playlist["version"])
            return len(additions)

    def create_playlist(self, name: str, track_ids: list[str] | tuple[str, ...] = ()) -> str:
        """Create a local playlist holding ``track_ids`` in order, and return its identity.

        A track listed twice is kept once (a playlist holds a track once). Unlike ``add``, no
        entry is merged by musical identity: the caller owns the list.
        """
        with self.lock:
            return self.repository.create(name, entries=self._entries_for(track_ids))

    def playlist_name(self, identity: str) -> str | None:
        """Return the name of a local playlist, or ``None`` when it does not exist."""
        try:
            return str(self.repository.playlist(identity)["name"])
        except LookupError:
            return None

    def replace_entries(
        self,
        identity: str,
        track_ids: list[str] | tuple[str, ...],
        expected_revision: int | None = None,
    ) -> int:
        """Replace all the entries of a playlist with ``track_ids``, in the order given.

        With ``expected_revision`` the replacement is refused with ``StaleRevisionError`` when the
        playlist is no longer at that revision; without it the replacement is unconditional.
        Returns the revision of the playlist after the change.
        """
        with self.lock:
            entries = self._entries_for(track_ids)
            if expected_revision is not None:
                return self.repository.replace_entries_at_revision(
                    identity, entries, expected_revision
                )
            playlist = self.repository.playlist(identity)
            self.repository.replace_entries(identity, entries, playlist["version"])
            return int(playlist["revision"]) + 1

    def summaries(self) -> list[tuple[str, str, int, int]]:
        """Return ``(identity, name, revision, entry count)`` of every local playlist, in order."""
        return [
            (
                str(row["playlist_id"]),
                str(row["name"]),
                int(row["revision"]),
                int(row["count"]),
            )
            for row in self.repository.playlists()
        ]

    def rename(self, identity: str, name: str, expected_revision: int | None = None) -> int:
        """Rename a playlist as the interface does; return the revision after the change.

        With ``expected_revision`` the rename is refused with ``StaleRevisionError`` when the
        playlist is no longer at that revision; without it the rename is unconditional.
        """
        with self.lock:
            if expected_revision is not None:
                return self.repository.rename_at_revision(identity, name, expected_revision)
            playlist = self.repository.playlist(identity)
            self.repository.update(
                identity,
                name=name,
                description=playlist["description"],
                cover=playlist["cover_ref"],
                version=playlist["version"],
            )
            return int(self.repository.playlist(identity)["revision"])

    def revision(self, identity: str) -> int | None:
        """Return the revision of a local playlist, or ``None`` when it does not exist."""
        try:
            return int(self.repository.playlist(identity)["revision"])
        except LookupError:
            return None

    def _entries_for(self, track_ids: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        entries = []
        for track_id in dict.fromkeys(track_ids):
            track = self.library.track(track_id)
            if not track:
                raise LookupError("A selected track is no longer in the library.")
            entries.append({"track_id": track_id, "snapshot": portable_snapshot(track)})
        return entries

    def memberships(
        self, rows_by_playlist: Mapping[str, list[dict[str, Any]]] | None = None
    ) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        music: dict[Any, set[str]] = {}
        for playlist in self.repository.playlists():
            identity = playlist["playlist_id"]
            given = rows_by_playlist.get(identity) if rows_by_playlist is not None else None
            rows = self.rows(identity) if given is None else given
            for row in rows:
                if row["trackId"]:
                    result.setdefault(row["trackId"], []).append(identity)
                key = musical_identity(row)
                if key is not None:
                    music.setdefault(key, set()).add(identity)
        for row in self.repository.database.connection().execute(
            "SELECT track_id,metadata_json FROM track_locations"
        ):
            tags = json.loads(row["metadata_json"])
            title = tags.get("title", [])
            artist = tags.get("artist", [])
            key = musical_identity(
                {"title": title[0] if title else "", "artist": ", ".join(artist)}
            )
            if key is not None and key in music:
                result[row["track_id"]] = sorted(set(result.get(row["track_id"], [])) | music[key])
        return result

    def toggle(self, identity: str, track_ids: list[str], *, confirm_unknown: bool = False) -> None:
        with self.lock:
            entries = self.rows(identity)
            selected = set(track_ids)
            keys = {
                key
                for track_id in selected
                if (key := musical_identity(self.library.track(track_id))) is not None
            }
            matching = [
                e
                for e in entries
                if e["trackId"] in selected
                or (musical_identity(e) is not None and musical_identity(e) in keys)
            ]
            represented = {e["trackId"] for e in matching}
            represented_keys = {musical_identity(e) for e in matching}
            if selected and all(
                track_id in represented
                or (
                    musical_identity(self.library.track(track_id)) is not None
                    and musical_identity(self.library.track(track_id)) in represented_keys
                )
                for track_id in selected
            ):
                self.repository.remove(identity, [e["entryId"] for e in matching])
            else:
                self.add(identity, track_ids, confirm_unknown=confirm_unknown)

    def liked_aliases(self) -> list[str]:
        liked = set(self.repository.liked_ids())
        keys = {
            key
            for identity in liked
            if (key := musical_identity(self.library.track(identity))) is not None
        }
        for row in self.repository.database.connection().execute(
            "SELECT track_id,metadata_json FROM track_locations"
        ):
            tags = json.loads(row["metadata_json"])
            title = tags.get("title", [])
            artist = tags.get("artist", [])
            key = musical_identity(
                {"title": title[0] if title else "", "artist": ", ".join(artist)}
            )
            if key is not None and key in keys:
                liked.add(row["track_id"])
        return sorted(liked)

    def toggle_like(self, track_id: str) -> None:
        with self.lock:
            matching = self._like_matches(track_id, self.repository.liked_ids())
            if matching:
                for identity in matching:
                    self.repository.like(identity, False)
            else:
                self.repository.like(track_id, True)
            self._notify_likes()

    def liked_ids(self) -> set[str]:
        """The liked tracks, source tracks included. Read only."""
        return set(self.repository.liked_ids())

    def set_liked(self, track_ids: Sequence[str], liked: bool) -> None:
        """Like or unlike tracks with the rules of ``toggle_like``; idempotent.

        Every track is checked before anything is written: an unknown one raises ``LookupError``.
        Listeners are told once, and only when a like changed.
        """
        with self.lock:
            ids = list(dict.fromkeys(track_ids))
            for track_id in ids:
                if not self.library.track(track_id):
                    raise LookupError("Choose a track from the local library.")
            current = self.repository.liked_ids()
            changed = False
            for track_id in ids:
                matching = self._like_matches(track_id, current)
                if liked and not matching:
                    self.repository.like(track_id, True)
                    current.append(track_id)
                    changed = True
                elif not liked and matching:
                    for identity in matching:
                        self.repository.like(identity, False)
                    current = [identity for identity in current if identity not in matching]
                    changed = True
            if changed:
                self._notify_likes()

    def add_like_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after each like change; return the function that removes it."""
        self._like_listeners.append(listener)

        def remove() -> None:
            if listener in self._like_listeners:
                self._like_listeners.remove(listener)

        return remove

    def _like_matches(self, track_id: str, liked: Sequence[str]) -> list[str]:
        """The liked tracks that stand for ``track_id``: itself, or one of its musical identity."""
        key = musical_identity(self.library.track(track_id))
        return [
            identity
            for identity in liked
            if identity == track_id
            or (key is not None and musical_identity(self.library.track(identity)) == key)
        ]

    def _notify_likes(self) -> None:
        for listener in list(self._like_listeners):
            listener()

    def resolve(self, identity: str, entry_id: str, track_id: str) -> None:
        with self.lock:
            track = self.library.track(track_id)
            if not track:
                raise LookupError("Choose a track from the local library.")
            key = musical_identity(track)
            for row in self.rows(identity):
                if row["entryId"] != entry_id and (
                    row["trackId"] == track_id or (key is not None and musical_identity(row) == key)
                ):
                    raise ValueError("This song is already in the playlist.")
            self.repository.resolve(
                identity,
                entry_id,
                track_id,
                portable_snapshot(track),
                self.repository.playlist(identity)["version"],
            )
