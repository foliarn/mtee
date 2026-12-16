"""Playlist rows and memberships on a real library: file tracks, a plugin track, a missing track.

The expected rows come from a reference that reads every entry with ``LibraryRepository.track``
one at a time, as ``PlaylistService.rows`` did before its tracks were read in one batch (plan
150, M4). Everything runs on a temporary database and tiny files; the user's library is not
touched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mtee.domain.metadata import MetadataSnapshot, TechnicalInfo
from mtee.domain.playlists import LIKED_PLAYLIST_ID, musical_identity
from mtee.domain.source_tracks import SourceTrack, is_non_file_row, row_is_available
from mtee.domain.tracks import SourceRevision
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.playlists_repository import PlaylistsRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.services.playlist_service import PlaylistService

PLUGIN = "remote"


def _reference_rows(
    repository: PlaylistsRepository, library: LibraryRepository, identity: str
) -> list[dict[str, Any]]:
    """The rows as ``PlaylistService.rows`` built them before M4: one ``track()`` per entry."""
    if identity == LIKED_PLAYLIST_ID:
        entries = [
            {"entry_id": "like:" + track_id, "track_id": track_id, "snapshot": {}}
            for track_id in repository.liked_ids()
        ]
    else:
        entries = repository.entries(identity)
    liked = set(repository.liked_ids())
    rows = []
    for entry in entries:
        track_id = entry["track_id"] or ""
        current = library.track(track_id) if track_id else {}
        if current and is_non_file_row(current):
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


def _reference_memberships(
    repository: PlaylistsRepository, library: LibraryRepository, service: PlaylistService
) -> dict[str, list[str]]:
    """Expected memberships, built from the reference rows instead of ``service.rows``."""
    result: dict[str, list[str]] = {}
    music: dict[Any, set[str]] = {}
    for playlist in repository.playlists():
        identity = playlist["playlist_id"]
        for row in _reference_rows(repository, library, identity):
            if row["trackId"]:
                result.setdefault(row["trackId"], []).append(identity)
            key = musical_identity(row)
            if key is not None:
                music.setdefault(key, set()).add(identity)
    for row in repository.database.connection().execute(
        "SELECT track_id,metadata_json FROM track_locations"
    ):
        tags = json.loads(row["metadata_json"])
        title = tags.get("title", [])
        artist = tags.get("artist", [])
        key = musical_identity({"title": title[0] if title else "", "artist": ", ".join(artist)})
        if key is not None and key in music:
            result[row["track_id"]] = sorted(set(result.get(row["track_id"], [])) | music[key])
    return result


@pytest.fixture
def library_case(tmp_path: Path):
    database = Database(tmp_path / "test.sqlite3")
    database.migrate()
    library = LibraryRepository(database)
    music = tmp_path / "music"
    music.mkdir()
    root = library.add_root(music)
    generation = library.begin_scan(str(root["id"]))
    files = []
    for index, (title, artist) in enumerate(
        [("Alpha", "Ann"), ("Bravo", "Bob"), ("Charlie", "Cy")]
    ):
        path = music / f"{index}.wav"
        path.write_bytes(b"audio fixture" + bytes([index]))
        files.append(
            library.upsert_location(
                str(root["id"]),
                path.name,
                path,
                SourceRevision.observe(path),
                MetadataSnapshot(
                    title=(title,),
                    artist=(artist,),
                    technical=TechnicalInfo(duration_us=3_000_000),
                ),
                generation,
            )
        )
    library.finish_scan(str(root["id"]), generation, complete=True)
    sources = SourceTrackRepository(database)
    plugin_ids, _ = sources.upsert(
        PLUGIN,
        [
            SourceTrack(
                "stream-1", "Streamed", artists=("Dee",), album="Cloud", duration_us=2_000_000
            )
        ],
    )
    repository = PlaylistsRepository(database)
    service = PlaylistService(repository, library)
    yield {
        "database": database,
        "library": library,
        "repository": repository,
        "service": service,
        "files": files,
        "music": music,
        "plugin": plugin_ids["stream-1"],
    }
    database.close()


def _build(case: dict[str, Any]) -> tuple[str, str]:
    service: PlaylistService = case["service"]
    alpha, bravo, charlie = case["files"]
    plugin = case["plugin"]
    first = service.create_playlist("First", [alpha, plugin, bravo])
    second = service.create_playlist("Second", [charlie, bravo])
    service.set_liked([alpha, plugin], True)
    # The file of Charlie is deleted after the playlists are built: its track is missing.
    Path(case["music"], "2.wav").unlink()
    return first, second


def test_rows_and_memberships_match_the_per_entry_reference(library_case) -> None:
    case = library_case
    service: PlaylistService = case["service"]
    repository: PlaylistsRepository = case["repository"]
    library: LibraryRepository = case["library"]
    first, second = _build(case)

    expected_first = _reference_rows(repository, library, first)
    expected_second = _reference_rows(repository, library, second)
    expected_liked = _reference_rows(repository, library, LIKED_PLAYLIST_ID)
    assert service.rows(first) == expected_first
    assert service.rows(second) == expected_second
    assert service.rows(LIKED_PLAYLIST_ID) == expected_liked

    # Pinned values of the current behaviour, not only a comparison with the reference.
    assert [(r["trackId"], r["available"], r["liked"], r["title"]) for r in expected_first] == [
        (case["files"][0], True, True, "Alpha"),
        (case["plugin"], True, True, "Streamed"),
        (case["files"][1], True, False, "Bravo"),
    ]
    assert [(r["trackId"], r["available"], r["title"]) for r in expected_second] == [
        (case["files"][2], False, "Charlie"),
        (case["files"][1], True, "Bravo"),
    ]

    expected_memberships = _reference_memberships(repository, library, service)
    assert service.memberships() == expected_memberships
    rows_by_playlist = {first: expected_first, second: expected_second}
    assert service.memberships(rows_by_playlist) == expected_memberships
