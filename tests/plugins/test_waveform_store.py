"""The waveform of a track without a file (plan 143 D): the core's store and the waveform model.

A plugin keeps the waveform of its source tracks through ``context.waveforms``; the waveform model
shows the stored one, and says "No waveform yet." for a source track that has none. Temporary
databases only; no audio file is read.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QObject, Signal

from mtee.domain.source_tracks import SourceTrack
from mtee.domain.waveform import WaveformPoints
from mtee.models.waveform_model import WaveformModel
from mtee.persistence.analysis_repository import AnalysisRepository
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.settings_repository import SettingsRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.plugins.api import TrackWaveform
from mtee.plugins.context import PluginHost
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.jobs import JobService

DURATION_US = 2_000_000


def _points(duration_us: int = DURATION_US) -> WaveformPoints:
    count = 1200
    return WaveformPoints(
        duration_us,
        tuple(-(index % 100) for index in range(count)),
        tuple(index % 100 for index in range(count)),
        tuple(10 + index % 50 for index in range(count)),
    )


class _Player(QObject):
    """The part of the player the waveform model listens to."""

    stateChanged = Signal()  # noqa: N815 - the name the waveform model connects to

    def __init__(self) -> None:
        super().__init__()
        self.state = SimpleNamespace(current_id="", duration_us=0)

    def play(self, track_id: str) -> None:
        self.state = SimpleNamespace(current_id=track_id, duration_us=0)
        self.stateChanged.emit()


@pytest.fixture
def core(tmp_path: Path) -> Any:
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    library = LibraryRepository(database)
    sources = SourceTrackRepository(database)
    analysis = AnalysisRepository(database)
    host = PluginHost(
        data_dir=tmp_path,
        database=database,
        settings=SettingsRepository(database),
        library=library,
        playlists=MagicMock(),
        jobs=MagicMock(),
        file_moves=MagicMock(),
        recycle=MagicMock(),
        roots=MagicMock(),
        refresh_playlists=lambda: None,
        analysis=analysis,
        credit_overrides=CreditOverrideRepository(database),
        source_tracks=sources,
    )
    context = host.context_for(cast(Any, SimpleNamespace(plugin_id="remote")))
    yield SimpleNamespace(
        database=database,
        library=library,
        sources=sources,
        analysis=analysis,
        context=context,
    )
    database.close()


def _source_track(core: Any, key: str = "k1") -> str:
    ids, _changed = core.sources.upsert(
        "remote", [SourceTrack(key, "Song", artists=("Ann",), duration_us=DURATION_US)]
    )
    return ids[key]


def test_a_stored_waveform_reads_back_in_the_core_format(core: Any) -> None:
    track_id = _source_track(core)
    assert core.context.waveforms.read(track_id) is None

    points = _points()
    core.context.waveforms.store(track_id, TrackWaveform(DURATION_US, points.to_bytes()))

    stored = core.context.waveforms.read(track_id)
    assert stored == TrackWaveform(DURATION_US, points.to_bytes())
    # Stored again, the waveform replaces the one kept before.
    other = _points(3_000_000)
    core.context.waveforms.store(track_id, TrackWaveform(3_000_000, other.to_bytes()))
    assert core.context.waveforms.read(track_id) == TrackWaveform(3_000_000, other.to_bytes())


def test_store_refuses_an_unknown_track_and_bytes_that_are_not_a_waveform(core: Any) -> None:
    track_id = _source_track(core)
    valid = _points().to_bytes()
    with pytest.raises(LookupError):
        core.context.waveforms.store("no-such-track", TrackWaveform(DURATION_US, valid))
    with pytest.raises(ValueError):
        core.context.waveforms.store(track_id, TrackWaveform(DURATION_US, b"not a waveform"))
    with pytest.raises(ValueError):
        core.context.waveforms.store(track_id, TrackWaveform(0, valid))
    assert core.context.waveforms.read(track_id) is None


def test_changed_since_lists_the_tracks_whose_waveform_was_stored(core: Any) -> None:
    track_id = _source_track(core)
    other = _source_track(core, "k2")
    core.context.waveforms.store(track_id, TrackWaveform(DURATION_US, _points().to_bytes()))

    tracks, cursor = core.context.waveforms.changed_since(None)
    assert tracks == [track_id]
    assert cursor is not None

    # Nothing is newer than the cursor the first call gave, but the row at the cursor comes again.
    again, same = core.context.waveforms.changed_since(cursor)
    assert again == [track_id]
    assert same == cursor

    core.context.waveforms.store(other, TrackWaveform(DURATION_US, _points().to_bytes()))
    later, _ = core.context.waveforms.changed_since(cursor)
    assert other in later


def test_a_source_track_with_a_stored_waveform_shows_it_at_once(qapp: Any, core: Any) -> None:
    track_id = _source_track(core)
    core.context.waveforms.store(track_id, TrackWaveform(DURATION_US, _points().to_bytes()))
    jobs = JobService(qapp, max_thread_count=1)
    player = _Player()
    model = WaveformModel(
        player,  # type: ignore[arg-type]
        core.library,
        jobs,
        FileAccessCoordinator(),
        core.analysis,
    )
    try:
        player.play(track_id)
        assert model.state == "ready"
        assert model.durationUs == DURATION_US
        assert model.error == ""
    finally:
        jobs.begin_shutdown()
        jobs.wait_for_done(5_000)


def test_a_source_track_without_a_waveform_says_so_until_one_is_stored(
    qapp: Any, core: Any
) -> None:
    track_id = _source_track(core)
    jobs = JobService(qapp, max_thread_count=1)
    player = _Player()
    model = WaveformModel(
        player,  # type: ignore[arg-type]
        core.library,
        jobs,
        FileAccessCoordinator(),
        core.analysis,
    )
    try:
        player.play(track_id)
        assert model.state == "unavailable"
        assert model.error == "No waveform yet."

        # The plugin stores it later; the model reads the store again and shows it.
        core.context.waveforms.store(track_id, TrackWaveform(DURATION_US, _points().to_bytes()))
        model.refresh()
        assert model.state == "ready"
        assert model.durationUs == DURATION_US
        assert model.error == ""
    finally:
        jobs.begin_shutdown()
        jobs.wait_for_done(5_000)


def test_a_track_with_no_file_and_no_source_keeps_the_audio_source_message(
    qapp: Any, core: Any
) -> None:
    jobs = JobService(qapp, max_thread_count=1)
    player = _Player()
    model = WaveformModel(
        player,  # type: ignore[arg-type]
        core.library,
        jobs,
        FileAccessCoordinator(),
        core.analysis,
    )
    try:
        player.play("unknown-track")
        assert model.state == "unavailable"
        assert model.error == "The playing audio source is unavailable."
    finally:
        jobs.begin_shutdown()
        jobs.wait_for_done(5_000)
