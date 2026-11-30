"""Likes for plugins (remote plan 143 F): ``context.likes`` over a real, temporary library.

A like goes through the playlist service, with the rules of the interface's Like. Each test uses
its own temporary database and folder; no file of the user is read or written.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from mtee.domain.metadata import MetadataSnapshot, TechnicalInfo
from mtee.domain.tracks import SourceRevision
from mtee.persistence.analysis_repository import AnalysisRepository
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.play_log_repository import PlayLogRepository
from mtee.persistence.playlists_repository import PlaylistsRepository
from mtee.persistence.settings_repository import SettingsRepository
from mtee.plugins.api import CapabilityUnavailableError, PluginContext, PluginManifest
from mtee.plugins.context import PluginHost
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.file_move_service import FileMoveService
from mtee.services.jobs import JobService
from mtee.services.playlist_service import PlaylistService

_MANIFEST = PluginManifest("sample", "Sample", "", "1.0.0", 1, "mtee.plugins.sample:create")


class _Roots:
    def addRoot(self, selected: str) -> str:  # noqa: N802
        return "root-new"

    def rescanRoot(self, root_id: str) -> str:  # noqa: N802
        return root_id


class _Trash:
    def request_recycle(self, raw_track_ids: list) -> None:
        del raw_track_ids


class _Setup:
    """A temporary library: ``first`` and ``second`` by Ann, and ``twin``, a copy of ``first``.

    ``twin`` has the same title and artist as ``first``, so both have one musical identity.
    """

    def __init__(self, base: Path) -> None:
        self.database = Database(base / "data" / "mtee.sqlite3")
        self.database.migrate()
        self.library = LibraryRepository(self.database)
        music = base / "music"
        music.mkdir()
        root = self.library.add_root(music)
        generation = self.library.begin_scan(str(root["id"]))
        tracks = [("first", "First"), ("second", "Second"), ("twin", "First")]
        ids: dict[str, str] = {}
        for index, (key, title) in enumerate(tracks):
            path = music / f"{key}.wav"
            path.write_bytes(b"audio" + bytes([index]))
            ids[key] = self.library.upsert_location(
                str(root["id"]),
                path.name,
                path,
                SourceRevision.observe(path),
                MetadataSnapshot(
                    title=(title,),
                    artist=("Ann",),
                    technical=TechnicalInfo(duration_us=3_000_000),
                ),
                generation,
            )
        self.library.finish_scan(str(root["id"]), generation, complete=True)
        self.first, self.second, self.twin = ids["first"], ids["second"], ids["twin"]
        self.playlists = PlaylistService(PlaylistsRepository(self.database), self.library)
        self.jobs = JobService(max_thread_count=2)
        self.refreshed = 0
        self.host = PluginHost(
            data_dir=base / "data",
            database=self.database,
            settings=SettingsRepository(self.database),
            library=self.library,
            playlists=self.playlists,
            jobs=self.jobs,
            file_moves=FileMoveService(self.database, self.library, FileAccessCoordinator()),
            recycle=_Trash(),
            roots=_Roots(),
            refresh_playlists=self._refreshed,
            play_log=PlayLogRepository(self.database),
            device_id="device",
            analysis=AnalysisRepository(self.database),
            credit_overrides=CreditOverrideRepository(self.database),
        )

    def _refreshed(self) -> None:
        self.refreshed += 1

    def context(self) -> PluginContext:
        return self.host.context_for(_MANIFEST)

    def close(self) -> None:
        self.jobs.shutdown(2_000)
        self.database.close()


@pytest.fixture
def setup(qapp: Any, tmp_path: Path) -> Iterator[_Setup]:
    created = _Setup(tmp_path)
    yield created
    created.close()


def _in_worker(call: Callable[[], Any]) -> Any:
    """Run ``call`` on another thread, as a plugin job would, and return or raise its result."""
    outcome: list[Any] = []

    def work() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # handed back to the test thread
            outcome.append((False, error))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(20)
    ok, value = outcome[0]
    if not ok:
        raise value
    return value


def _drain(qapp: Any, condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    """Process the queued calls of the graphical thread until ``condition`` holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_a_context_without_the_likes_refuses_each_call_readably(tmp_path: Path) -> None:
    bare = PluginContext(
        plugin_id="sample",
        database=None,  # type: ignore[arg-type]
        library=None,  # type: ignore[arg-type]
        playlists=None,  # type: ignore[arg-type]
        jobs=None,  # type: ignore[arg-type]
        files=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        base_dir=tmp_path,
        notify=print,
        log=None,  # type: ignore[arg-type]
    )
    with pytest.raises(CapabilityUnavailableError):
        bare.likes.liked_ids()
    with pytest.raises(CapabilityUnavailableError):
        bare.likes.set_liked(["x"], True)
    with pytest.raises(CapabilityUnavailableError):
        bare.likes.subscribe(lambda: None)


def test_liked_ids_start_empty_and_follow_set_liked(setup: _Setup, qapp: Any) -> None:
    likes = setup.context().likes
    assert likes.liked_ids() == set()

    _in_worker(lambda: likes.set_liked([setup.first, setup.second], True))
    assert likes.liked_ids() == {setup.first, setup.second}

    _in_worker(lambda: likes.set_liked([setup.first], False))
    assert likes.liked_ids() == {setup.second}
    # The playlist views are asked to read the likes again after each call (on the GUI thread).
    assert _drain(qapp, lambda: setup.refreshed >= 2)


def test_set_liked_is_idempotent_and_announces_only_real_changes(setup: _Setup, qapp: Any) -> None:
    likes = setup.context().likes
    heard: list[str] = []
    likes.subscribe(lambda: heard.append("changed"))

    likes.set_liked([setup.first], True)
    likes.set_liked([setup.first], True)  # already liked: nothing to do
    likes.set_liked([setup.second], False)  # not liked: nothing to do
    likes.set_liked([], True)  # nothing asked
    assert _drain(qapp, lambda: len(heard) >= 1)
    _drain(qapp, lambda: False, timeout=0.2)
    assert len(heard) == 1
    assert likes.liked_ids() == {setup.first}


def test_a_track_of_the_same_musical_identity_counts_as_liked_as_the_interface_does(
    setup: _Setup,
) -> None:
    likes = setup.context().likes
    likes.set_liked([setup.first], True)

    likes.set_liked([setup.twin], True)  # same title and artist: already liked, nothing added
    assert likes.liked_ids() == {setup.first}

    likes.set_liked([setup.twin], False)  # an unlike clears the whole identity
    assert likes.liked_ids() == set()


def test_an_unknown_track_is_refused_and_nothing_is_stored(setup: _Setup) -> None:
    likes = setup.context().likes
    with pytest.raises(LookupError):
        likes.set_liked([setup.first, "no-such-track"], True)
    assert likes.liked_ids() == set()


def test_a_single_string_is_refused_as_a_list_of_tracks(setup: _Setup) -> None:
    with pytest.raises(TypeError):
        setup.context().likes.set_liked(setup.first, True)  # type: ignore[arg-type]


def test_the_interface_like_and_a_plugin_like_both_reach_subscribers(
    setup: _Setup, qapp: Any
) -> None:
    likes = setup.context().likes
    heard: list[str] = []
    cancel = likes.subscribe(lambda: heard.append("changed"))

    setup.playlists.toggle_like(setup.first)  # the interface's Like
    assert _drain(qapp, lambda: len(heard) >= 1)

    _in_worker(lambda: likes.set_liked([setup.second], True))  # a plugin, on a job thread
    assert _drain(qapp, lambda: len(heard) >= 2)

    cancel()
    setup.playlists.toggle_like(setup.first)
    _drain(qapp, lambda: False, timeout=0.2)
    assert len(heard) == 2
