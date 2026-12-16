"""Tracklists and playlist export (plan 147, A1): the contract types, their checks, the registry,
the ``ChaptersModel`` of the QML, the export targets and ``files.recycle_file``.

The providers are small functions, and the recycle bin is a fake: no audio file or real Recycle
Bin is touched. The database and the library are temporary.
"""

from __future__ import annotations

import dataclasses
import math
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from mtee.models.chapters_model import ChaptersModel, format_chapter_time
from mtee.models.plugin_ui_model import PluginUiModel
from mtee.persistence.database import Database
from mtee.persistence.settings_repository import SettingsRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.plugins.api import (
    CapabilityUnavailableError,
    Chapter,
    PlaylistExportTarget,
    PluginContext,
    PluginManifest,
    TrackChapters,
)
from mtee.plugins.chapters_registry import TrackChaptersRegistry
from mtee.plugins.context import PluginHost
from mtee.plugins.contributions import check_contributions
from mtee.plugins.loader import PluginStatus
from mtee.services.trash_service import TrashServiceError

_MANIFEST = PluginManifest("probe", "Probe", "", "1.0.0", 1, "mtee.plugins.probe:create")


class _Record:
    """Stands for a LoadedPlugin: the registry and the UI model read four attributes."""

    def __init__(self, plugin_id: str, status: PluginStatus, contributions: Sequence[Any]) -> None:
        self.plugin_id = plugin_id
        self.title = plugin_id.title()
        self.status = status
        self.contributions = tuple(contributions)


def _table_provider(
    table: Mapping[str, Sequence[Chapter]], asked: list[Sequence[str]] | None = None
) -> TrackChapters:
    """A provider that names the tracks of ``table`` which have entries."""

    def has_chapters(track_ids: Sequence[str]) -> set[str]:
        if asked is not None:
            asked.append(list(track_ids))
        return {track_id for track_id in track_ids if table.get(track_id)}

    def chapters(track_id: str) -> list[Chapter]:
        return list(table.get(track_id, []))

    return TrackChapters("fake_chapters", has_chapters, chapters)


def _registry(*records: _Record) -> TrackChaptersRegistry:
    registry = TrackChaptersRegistry()
    registry.register(cast(Any, list(records)))
    return registry


_SHOW = {
    "t1": [
        Chapter(3770.0, "Late", "Artist C", "lib-c"),
        Chapter(0.0, "Open", "Artist A", "lib-a"),
        Chapter(60.0, "Second", "Artist B"),
    ]
}


# --- the contract types -------------------------------------------------------------------


def test_chapter_and_its_contributions_hold_their_fields() -> None:
    chapter = Chapter(12.5, "Title")
    assert (chapter.start_seconds, chapter.title, chapter.artist, chapter.track_id) == (
        12.5,
        "Title",
        "",
        "",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        chapter.title = "other"  # type: ignore[misc]
    provider = _table_provider(_SHOW)
    assert provider.chapters_id == "fake_chapters"
    target = PlaylistExportTarget("rekordbox", "Rekordbox", lambda playlist_id: None)
    assert target.label == "Rekordbox"


# --- the checks ---------------------------------------------------------------------------


def test_the_tracklist_contributions_are_checked() -> None:
    provider = _table_provider(_SHOW)
    target = PlaylistExportTarget("rekordbox", "Rekordbox", lambda playlist_id: None)
    check_contributions("p", [provider, target])

    with pytest.raises(ValueError, match="lowercase snake_case"):
        check_contributions(
            "p", [TrackChapters("Bad-Id", provider.has_chapters, provider.chapters)]
        )
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("p", [TrackChapters("ok_id", "nope", provider.chapters)])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("p", [TrackChapters("ok_id", provider.has_chapters, None)])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at most once"):
        check_contributions("p", [provider, _table_provider({})])

    with pytest.raises(ValueError, match="has no label"):
        check_contributions("p", [PlaylistExportTarget("rekordbox", "  ", lambda _: None)])
    with pytest.raises(ValueError, match="lowercase snake_case"):
        check_contributions("p", [PlaylistExportTarget("Rekordbox", "Rekordbox", lambda _: None)])
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("p", [PlaylistExportTarget("rekordbox", "Rekordbox", "run")])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="declared twice"):
        check_contributions(
            "p",
            [
                PlaylistExportTarget("rekordbox", "Rekordbox", lambda _: None),
                PlaylistExportTarget("rekordbox", "Again", lambda _: None),
            ],
        )


# --- the registry -------------------------------------------------------------------------


def test_only_running_plugins_register_their_tracklists() -> None:
    running = _Record("alpha", PluginStatus.RUNNING, [_table_provider(_SHOW)])
    stopped = _Record("beta", PluginStatus.DISABLED, [_table_provider({"t9": _SHOW["t1"]})])
    registry = _registry(stopped, running)
    assert registry.provided is True
    assert registry.with_chapters(["t9"]) == frozenset()
    assert registry.with_chapters(["t1"]) == frozenset({"t1"})


def test_a_registry_without_a_provider_asks_nothing() -> None:
    asked: list[Sequence[str]] = []
    stopped = _Record("beta", PluginStatus.DISABLED, [_table_provider(_SHOW, asked)])
    registry = _registry(stopped)
    assert registry.provided is False
    assert registry.with_chapters(["t1"]) == frozenset()
    assert registry.chapters("t1") == []
    assert asked == []


def test_with_chapters_is_the_union_and_the_first_provider_owns_a_track() -> None:
    first_asked: list[Sequence[str]] = []
    second_asked: list[Sequence[str]] = []
    first = _table_provider(
        {"t1": [Chapter(0.0, "from first")], "t2": [Chapter(0.0, "from first")]}, first_asked
    )
    second = _table_provider(
        {"t2": [Chapter(0.0, "from second")], "t3": [Chapter(0.0, "from second")]}, second_asked
    )
    registry = _registry(
        _Record("first", PluginStatus.RUNNING, [first]),
        _Record("second", PluginStatus.RUNNING, [second]),
    )

    assert registry.with_chapters(["t1", "t2", "t3", "t4", "t1", ""]) == frozenset(
        {"t1", "t2", "t3"}
    )
    # The second provider is asked only about what the first did not name.
    assert second_asked == [["t3", "t4"]]
    assert [entry.title for entry in registry.chapters("t2")] == ["from first"]
    assert [entry.title for entry in registry.chapters("t3")] == ["from second"]


def test_chapters_are_sorted_and_the_odd_starts_are_dropped() -> None:
    entries = [
        Chapter(60.0, "b"),
        Chapter(-1.0, "negative"),
        Chapter(math.nan, "not a number"),
        Chapter(0.0, "a"),
    ]
    registry = _registry(_Record("alpha", PluginStatus.RUNNING, [_table_provider({"t1": entries})]))
    assert [entry.title for entry in registry.chapters("t1")] == ["a", "b"]
    assert registry.chapters("unknown") == []


def test_a_provider_that_raises_counts_as_naming_nothing(caplog: pytest.LogCaptureFixture) -> None:
    def broken_has(track_ids: Sequence[str]) -> set[str]:
        raise RuntimeError("database is locked")

    def broken_read(track_id: str) -> list[Chapter]:
        raise RuntimeError("read failed")

    broken = TrackChapters("broken", broken_has, lambda track_id: [])
    unreadable = TrackChapters("unreadable", lambda ids: set(ids), broken_read)
    healthy = _table_provider({"t2": [Chapter(0.0, "ok")]})
    registry = _registry(
        _Record("broken", PluginStatus.RUNNING, [broken]),
        _Record("unreadable", PluginStatus.RUNNING, [unreadable]),
        _Record("healthy", PluginStatus.RUNNING, [healthy]),
    )

    # The broken provider names nothing; the next one still answers.
    assert registry.with_chapters(["t1", "t2"]) == frozenset({"t1", "t2"})
    # The reading failure of the owner gives no entries, the other provider is not asked.
    assert registry.chapters("t1") == []
    assert "could not give the tracklist" in caplog.text
    assert "could not tell which tracks" in caplog.text
    assert _registry(_Record("broken", PluginStatus.RUNNING, [broken])).with_chapters(["t1"]) == (
        frozenset()
    )


# --- the times and the current entry ------------------------------------------------------


def test_the_times_read_as_m_ss_or_h_mm_ss() -> None:
    assert format_chapter_time(0) == "0:00"
    assert format_chapter_time(75.9) == "1:15"
    assert format_chapter_time(3770) == "1:02:50"
    assert format_chapter_time(3599.9) == "59:59"


def test_the_current_entry_is_the_last_one_that_started(
    qtbot: Any,
) -> None:
    model = ChaptersModel(_registry())
    entries = [
        {"start": 0.0, "title": "a"},
        {"start": 60.0, "title": "b"},
        {"start": 3770.0, "title": "c"},
    ]
    assert model.currentIndex(entries, 0.0) == 0
    assert model.currentIndex(entries, 59.9) == 0
    assert model.currentIndex(entries, 60.0) == 1
    assert model.currentIndex(entries, 5000.0) == 2
    assert model.currentIndex(entries, -1.0) == -1
    assert model.currentIndex([], 10.0) == -1
    assert model.currentIndex([{"start": "x"}, "junk", {"start": 5.0}], 6.0) == 2


# --- ChaptersModel, the QML side ----------------------------------------------------------


def test_has_answers_from_a_batch_read_off_the_graphical_thread(qtbot: Any) -> None:
    gui_thread = threading.get_ident()
    threads: list[int] = []
    asked: list[Sequence[str]] = []

    def has_chapters(track_ids: Sequence[str]) -> set[str]:
        threads.append(threading.get_ident())
        asked.append(list(track_ids))
        return {track_id for track_id in track_ids if track_id == "t1"}

    provider = TrackChapters("fake", has_chapters, lambda track_id: [])
    model = ChaptersModel(_registry(_Record("alpha", PluginStatus.RUNNING, [provider])))
    assert model.provided is True

    revision = model.revision
    with qtbot.waitSignal(model.changed, timeout=5000):
        assert model.has("t1") is False  # queued: the answer is not known yet
        assert model.has("t2") is False  # the same turn: one batch
    assert model.revision != revision
    assert model.has("t1") is True
    assert model.has("t2") is False
    assert asked == [["t1", "t2"]]
    assert threads and threads[0] != gui_thread


def test_load_fills_the_cache_and_emits_loaded(qtbot: Any) -> None:
    gui_thread = threading.get_ident()
    threads: list[int] = []
    provider = _table_provider(_SHOW)
    original = provider.chapters

    def chapters(track_id: str) -> Sequence[Chapter]:
        threads.append(threading.get_ident())
        return original(track_id)

    model = ChaptersModel(
        _registry(
            _Record(
                "alpha",
                PluginStatus.RUNNING,
                [TrackChapters("fake", provider.has_chapters, chapters)],
            )
        )
    )
    received: list[tuple[str, list[Any]]] = []
    model.loaded.connect(lambda track_id, entries: received.append((track_id, entries)))

    assert model.entries("t1") == []
    with qtbot.waitSignal(model.loaded, timeout=5000):
        model.load("t1")
    assert threads and threads[0] != gui_thread

    track_id, entries = received[0]
    assert track_id == "t1"
    assert [entry["time"] for entry in entries] == ["0:00", "1:00", "1:02:50"]
    assert entries[1] == {
        "start": 60.0,
        "title": "Second",
        "artist": "Artist B",
        "trackId": "",
        "time": "1:00",
        "ref": "",
    }
    assert entries[0]["trackId"] == "lib-a"
    assert model.entries("t1") == entries
    assert model.has("t1") is True

    # A loaded track is answered from the cache, at once.
    model.load("t1")
    assert len(received) == 2

    # Nothing is cached for a track without a tracklist.
    with qtbot.waitSignal(model.loaded, timeout=5000):
        model.load("t9")
    assert model.entries("t9") == []
    assert model.has("t9") is False


def test_invalidate_drops_every_answer(qtbot: Any) -> None:
    model = ChaptersModel(
        _registry(_Record("alpha", PluginStatus.RUNNING, [_table_provider(_SHOW)]))
    )
    with qtbot.waitSignal(model.loaded, timeout=5000):
        model.load("t1")
    assert model.has("t1") is True  # the load answered it already
    revision = model.revision

    model.invalidate()

    assert model.revision != revision
    assert model.entries("t1") == []
    with qtbot.waitSignal(model.changed, timeout=5000):
        assert model.has("t1") is False  # queued again
    assert model.has("t1") is True


def test_without_a_provider_nothing_is_answered_or_started(qtbot: Any) -> None:
    model = ChaptersModel(TrackChaptersRegistry())
    assert model.provided is False
    received: list[Any] = []
    model.loaded.connect(lambda *args: received.append(args))
    with qtbot.assertNotEmitted(model.changed):
        assert model.has("t1") is False
        model.load("t1")
        qtbot.wait(20)
    assert received == []
    assert model.entries("t1") == []


# --- the export targets of the plugins ----------------------------------------------------


def test_export_targets_are_listed_and_run_with_the_playlist(qtbot: Any) -> None:
    runs: list[str] = []
    target = PlaylistExportTarget("rekordbox", "Rekordbox", runs.append)
    shown = PluginUiModel()
    shown.register(cast(Any, [_Record("writer", PluginStatus.RUNNING, [target])]))

    assert shown.active is True
    assert shown.exportTargets == [{"id": "writer.rekordbox", "label": "Rekordbox"}]
    shown.runExportTarget("writer.rekordbox", "playlist-7")
    assert runs == ["playlist-7"]
    shown.runExportTarget("writer.unknown", "playlist-7")
    assert runs == ["playlist-7"]


def test_a_stopped_plugin_offers_no_export_target() -> None:
    target = PlaylistExportTarget("rekordbox", "Rekordbox", lambda playlist_id: None)
    shown = PluginUiModel()
    shown.register(cast(Any, [_Record("writer", PluginStatus.DISABLED, [target])]))
    assert shown.exportTargets == []


def test_a_failing_export_target_is_announced_and_does_not_raise(qtbot: Any) -> None:
    def fail(playlist_id: str) -> None:
        raise RuntimeError("the XML is locked")

    shown = PluginUiModel()
    shown.register(
        cast(
            Any,
            [_Record("writer", PluginStatus.RUNNING, [PlaylistExportTarget("x_out", "X", fail)])],
        )
    )
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)

    shown.runExportTarget("writer.x_out", "playlist-1")

    assert len(notices) == 1
    assert "exporting a playlist" in notices[0]
    assert "the XML is locked" in notices[0]


# --- files.recycle_file -------------------------------------------------------------------


class _FakeTrash:
    """Stands for the TrashService: it records the files and can be told to fail."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.recycled: list[Path] = []

    def recycle(self, path: Path | str) -> str:
        if self.error is not None:
            raise self.error
        self.recycled.append(Path(path))
        return "item"


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    created = Database(tmp_path / "data" / "mtee.sqlite3")
    created.migrate()
    yield created
    created.close()


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    root.mkdir()
    return root


def _host(
    database: Database, base: Path, library_root: Path, trash: _FakeTrash | None
) -> PluginHost:
    library = MagicMock()
    library.roots.return_value = [{"path": str(library_root)}]
    return PluginHost(
        data_dir=base / "data",
        database=database,
        settings=SettingsRepository(database),
        library=library,
        playlists=cast(Any, MagicMock()),
        jobs=cast(Any, MagicMock()),
        file_moves=cast(Any, MagicMock()),
        recycle=cast(Any, MagicMock()),
        roots=cast(Any, MagicMock()),
        refresh_playlists=lambda: None,
        source_tracks=SourceTrackRepository(database),
        trash=cast(Any, trash),
    )


def _in_worker(call: Callable[[], None]) -> BaseException | None:
    """Run ``call`` on a thread of its own; return what it raised, or None."""
    outcome: list[BaseException | None] = []

    def run() -> None:
        try:
            call()
        except BaseException as error:
            outcome.append(error)
        else:
            outcome.append(None)

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(10)
    return outcome[0] if outcome else None


def _context(host: PluginHost) -> PluginContext:
    return host.context_for(_MANIFEST)


def test_recycle_file_refuses_a_file_of_the_library(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash()
    context = _context(_host(database, tmp_path, library_root, trash))
    inside = library_root / "album" / "song.wav"
    inside.parent.mkdir()
    inside.write_bytes(b"audio")

    error = _in_worker(lambda: context.files.recycle_file(inside))

    assert isinstance(error, ValueError)
    assert "library" in str(error)
    assert trash.recycled == []
    assert inside.exists()


def test_recycle_file_refuses_a_folder(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash()
    context = _context(_host(database, tmp_path, library_root, trash))
    folder = tmp_path / "outside"
    folder.mkdir()

    error = _in_worker(lambda: context.files.recycle_file(folder))

    assert isinstance(error, ValueError)
    assert trash.recycled == []
    assert folder.is_dir()


def test_recycle_file_reports_a_missing_file(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash()
    context = _context(_host(database, tmp_path, library_root, trash))

    error = _in_worker(lambda: context.files.recycle_file(tmp_path / "gone.wav"))

    assert isinstance(error, FileNotFoundError)
    assert trash.recycled == []


def test_recycle_file_sends_an_outside_file_to_the_recycle_bin(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash()
    context = _context(_host(database, tmp_path, library_root, trash))
    outside = tmp_path / "exports" / "recording.wav"
    outside.parent.mkdir()
    outside.write_bytes(b"audio")

    error = _in_worker(lambda: context.files.recycle_file(outside))

    assert error is None
    assert trash.recycled == [outside]


def test_recycle_file_raises_oserror_when_the_bin_fails_and_keeps_the_file(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash(TrashServiceError("the bin is unavailable"))
    context = _context(_host(database, tmp_path, library_root, trash))
    outside = tmp_path / "exports" / "recording.wav"
    outside.parent.mkdir()
    outside.write_bytes(b"audio")

    error = _in_worker(lambda: context.files.recycle_file(outside))

    assert isinstance(error, OSError)
    assert "Recycle Bin" in str(error)
    assert outside.exists()


def test_recycle_file_refuses_the_graphical_thread(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _FakeTrash()
    context = _context(_host(database, tmp_path, library_root, trash))
    outside = tmp_path / "recording.wav"
    outside.write_bytes(b"audio")

    with pytest.raises(RuntimeError, match="graphical thread"):
        context.files.recycle_file(outside)
    assert trash.recycled == []


def test_recycle_file_is_unavailable_in_a_context_built_without_it(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    context = _context(_host(database, tmp_path, library_root, None))
    outside = tmp_path / "recording.wav"
    outside.write_bytes(b"audio")

    error = _in_worker(lambda: context.files.recycle_file(outside))

    assert isinstance(error, CapabilityUnavailableError)
