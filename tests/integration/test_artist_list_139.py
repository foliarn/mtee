"""The Artists list model of plan 139.4: plays, likes, covers, the sorts and the saved sort.

The library and the index are the ones of ``test_artist_index_service``. Plays are read from a
real play log in the same temporary database, and the profiles are stored in it too.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from tests.integration.test_artist_index_service import (  # noqa: F401  (fixture)
    _service,
    _settle,
    library_setup,
)

from mtee.domain.artist_index import ARTIST_SORT_KEYS
from mtee.domain.play_log import PlayedTrack, PlayEvent
from mtee.models.artist_index_model import ArtistListModel
from mtee.models.workspace_session import restore_session_groups
from mtee.persistence.artist_profile_repository import ArtistProfileRepository
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.play_log_repository import PlayLogRepository
from mtee.services.artist_index_service import ArtistIndexService
from mtee.services.artist_profile_service import ArtistProfileService
from mtee.services.jobs import JobService

DEVICE = str(uuid4())


class _NoTrash:
    """The profile service needs a trash only for images, which these tests never set."""

    def recycle(self, path: object) -> str:
        raise AssertionError(f"nothing should be recycled: {path}")


def _profiles(database, directory: Path) -> ArtistProfileService:
    return ArtistProfileService(
        ArtistProfileRepository(database), directory, trash=cast(Any, _NoTrash())
    )


@pytest.fixture
def indexed(qapp, request):
    """The library of the index tests with its index built; yields (database, jobs, service)."""
    database, library, _music = request.getfixturevalue("library_setup")
    jobs, service = _service(qapp, database, library)
    _settle(qapp, service)
    yield database, jobs, service
    jobs.shutdown()


def _rows(model: ArtistListModel) -> list[dict[str, Any]]:
    untyped = cast(Any, model)
    return [model.data(model.index(row, 0)) for row in range(untyped.count)]


def _names(model: ArtistListModel) -> list[str]:
    return [str(row["name"]) for row in _rows(model)]


def _by_key(model: ArtistListModel) -> dict[str, dict[str, Any]]:
    return {str(row["key"]): row for row in _rows(model)}


def _settle_extras(qapp, service: ArtistIndexService, expected: int, timeout: float = 10.0) -> None:
    """Wait until ``expected`` extras results (plays or covers) reach the graphical thread."""
    arrived: list[int] = []
    service.extrasChanged.connect(lambda: arrived.append(1))
    deadline = time.monotonic() + timeout
    while len(arrived) < expected and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        QTest.qWait(5)
    assert len(arrived) >= expected


def _event(track: str, artist: str, counted: bool) -> PlayEvent:
    started = datetime.now(UTC) - timedelta(hours=1)
    return PlayEvent(
        event_id=str(uuid4()),
        track=PlayedTrack(track_id=track, path=f"{track}.wav", artist=artist, title=track),
        started_at=started,
        ended_at=started + timedelta(seconds=30),
        heard_ms=30_000,
        counted=counted,
    )


def test_most_and_fewest_played_sort_the_list_with_ties_by_name(indexed) -> None:
    _database, _jobs, service = indexed
    model = ArtistListModel(service)
    model.set_play_counts({"chase": 5, "status": 2, "benga": 5})

    model.setSortMode("mostPlayed")
    rows = _rows(model)
    assert [row["key"] for row in rows[:3]] == ["benga", "chase", "status"]  # ties A-Z first
    plays = [int(row["plays"]) for row in rows]
    assert plays == sorted(plays, reverse=True)

    model.setSortMode("fewestPlayed")
    rows = _rows(model)
    plays = [int(row["plays"]) for row in rows]
    assert plays == sorted(plays)
    assert [row["key"] for row in rows[-3:]] == ["status", "benga", "chase"]


def test_a_new_row_has_the_profile_fields_and_an_unknown_sort_is_ignored(indexed) -> None:
    _database, _jobs, service = indexed
    model = ArtistListModel(service)
    assert {"mostPlayed", "fewestPlayed"} <= set(ARTIST_SORT_KEYS)
    rows = _rows(model)
    assert rows and all(row["plays"] == 0 and row["covers"] == [] for row in rows)
    assert all(row["liked"] is False and row["imageUrl"] == "" for row in rows)
    model.setSortMode("sideways")
    assert model.sortMode == "name"


def test_liked_only_filters_and_the_count_follows_the_search(indexed, tmp_path) -> None:
    database, _jobs, service = indexed
    profiles = _profiles(database, tmp_path)
    profiles.set_liked("chase", True)
    profiles.set_liked("benga", True)
    model = ArtistListModel(service, profiles=profiles)
    untyped = cast(Any, model)
    total = untyped.totalCount
    assert untyped.count == total
    assert untyped.likedOnly is False

    model.setLikedOnly(True)
    assert untyped.likedOnly is True
    assert _names(model) == ["Benga", "Chase"]
    assert untyped.count == 2
    assert untyped.totalCount == total
    assert all(row["liked"] for row in _rows(model))

    model.setFilterText("ch")
    assert untyped.count == 1
    assert untyped.totalCount == total

    model.setLikedOnly(False)
    assert untyped.count == 1  # the search still applies: only "Chase" has "ch"
    model.setFilterText("")
    assert untyped.count == total


def test_toggle_like_persists_in_the_profile_store(indexed, tmp_path) -> None:
    database, _jobs, service = indexed
    profiles = _profiles(database, tmp_path)
    model = ArtistListModel(service, profiles=profiles)

    model.toggleLike("status")
    assert _by_key(model)["status"]["liked"] is True

    reopened = _profiles(database, tmp_path)
    stored = reopened.profile("status")
    assert stored is not None and stored.liked is True
    assert _by_key(ArtistListModel(service, profiles=reopened))["status"]["liked"] is True

    model.toggleLike("status")
    assert _by_key(model)["status"]["liked"] is False
    stored = _profiles(database, tmp_path).profile("status")
    assert stored is None or stored.liked is False


def test_plays_count_the_split_texts_and_follow_a_new_listening(qapp, request) -> None:
    database, library, _music = request.getfixturevalue("library_setup")
    play_log = PlayLogRepository(database)
    play_log.insert_events(
        [
            _event("t1", "Chase & Status", True),
            _event("t2", "Chase & Status", True),
            _event("t3", "Chase", False),  # a play that is not counted does not count
            _event("t4", "Benga", True),
            _event("t5", "Benga", False),
        ],
        DEVICE,
    )
    jobs = JobService(qapp, max_thread_count=1)
    service = ArtistIndexService(
        library, CreditOverrideRepository(database), jobs, play_log=play_log
    )
    try:
        _settle(qapp, service)
        _settle_extras(qapp, service, expected=2)  # the plays, then the covers

        # "Chase" is solo (it is the whole Artist tag of a track), so "Chase & Status" is cut.
        assert service.play_counts() == {"chase": 2, "status": 2, "benga": 1}

        model = ArtistListModel(service)
        model.set_play_counts(service.play_counts())
        by_key = _by_key(model)
        assert by_key["chase"]["plays"] == 2
        assert by_key["benga"]["plays"] == 1
        assert by_key["wilkinson"]["plays"] == 0

        # Covers: the distinct track covers of each artist, at most four, in album order.
        covers = service.covers()
        assert len(covers["chase"]) == 3  # three tracks credit Chase
        assert all(url.startswith("image://artwork/") for url in covers["chase"])
        model.set_covers(covers)
        assert len(_by_key(model)["chase"]["covers"]) == 3

        # A new listening is counted again, from a background job.
        play_log.insert_events([_event("t6", "Benga", True)], DEVICE)
        service.refresh_plays()
        _settle_extras(qapp, service, expected=1)
        assert service.play_counts()["benga"] == 2
    finally:
        jobs.shutdown()


def test_the_artist_list_tab_is_restored_after_a_restart() -> None:
    raw = [
        {
            "id": "g1",
            "active": "artistList",
            "tabs": [
                {"id": "artistList", "kind": "artistList", "ref": "", "title": "Artists"},
                {"id": "unknown:x", "kind": "unknown", "ref": "x"},
            ],
        }
    ]
    groups, _tree, tab_states, _next = restore_session_groups(raw)
    assert groups["g1"]["tabs"] == ["artistList"]
    assert groups["g1"]["active"] == "artistList"
    assert tab_states["artistList"]["title"] == "Artists"
