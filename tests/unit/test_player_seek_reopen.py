"""A seek in a plugin track whose stream cannot seek: the seekable source is loaded at the target.

The fake backend behaves like the libmpv stream of a transcode that is still being written: it is
not seekable and reports no duration (0) until it is loaded at a position with ``load_at``, which
gives a complete, seekable file. The fake opener counts the ``open_seekable`` calls.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from tests.unit.test_player_gapless import GaplessBackend

from mtee.domain.playback import PlaybackStatus
from mtee.domain.source_tracks import PlayableSource
from mtee.persistence.database import Database
from mtee.persistence.play_log_repository import PlayLogRepository
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.player_backend import GaplessPlayerBackend
from mtee.services.player_service import PlayerService
from mtee.services.track_sources import SourceOpenError

DEVICE = str(uuid4())
TRACK_ID = str(uuid4())
SOURCE_KEY = "item-1"
DURATION_US = 40_000_000
LIVE_URL = "https://media.example.test/track.flac?live"
COMPLETE_URL = "https://media.example.test/track.flac?complete"


class LiveBackend(GaplessBackend):
    """A stream that is not seekable until it is loaded at a position; mpv knows no duration."""

    def __init__(self) -> None:
        super().__init__()
        self.seekable = False
        self.reported_duration = 0
        self.load_ats: list[tuple[PlayableSource, int, int]] = []

    def load(self, source: Any, session_id: int) -> None:  # type: ignore[override]
        self.queued = None
        self.active_session_id = session_id
        self.loads.append((source, session_id))
        self.position = 0
        self.emit("duration", session_id, self.reported_duration)
        self.emit("seekable", session_id, self.seekable)
        self.emit("loaded", session_id)

    def load_at(self, source: PlayableSource, session_id: int, position_us: int) -> None:
        self.queued = None
        self.active_session_id = session_id
        self.load_ats.append((source, session_id, position_us))
        self.position = position_us
        self.emit("seekable", session_id, True)
        self.emit("loaded", session_id)


class Opener:
    def __init__(self) -> None:
        self.seek_calls: list[str] = []
        self.seek_gate: threading.Event | None = None
        self.seek_error = ""

    def open(self, plugin_id: str, source_key: str) -> PlayableSource:
        return PlayableSource(url=LIVE_URL)

    def open_seekable(self, plugin_id: str, source_key: str) -> PlayableSource:
        self.seek_calls.append(source_key)
        if self.seek_gate is not None:
            self.seek_gate.wait(5)
        if self.seek_error:
            raise SourceOpenError(self.seek_error)
        return PlayableSource(url=COMPLETE_URL)

    def plugin_title(self, plugin_id: str) -> str:
        return "Remote"


def _row() -> dict[str, object]:
    return {
        "id": TRACK_ID,
        "title": "Live",
        "artist": "Artist",
        "album": "Album",
        "path": "",
        "sourcePluginId": "remote",
        "sourceKey": SOURCE_KEY,
        "durationUs": DURATION_US,
        "status": "readable",
    }


def _service(qapp, tmp_path: Path):
    rows = {TRACK_ID: _row()}
    backend = LiveBackend()
    assert isinstance(backend, GaplessPlayerBackend)
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    service = PlayerService(
        lambda track_id: dict(rows.get(track_id, {})),
        FileAccessCoordinator(),
        backend,
        parent=qapp,
    )
    service.attach_play_log(PlayLogRepository(database), DEVICE)
    opener = Opener()
    service.attach_track_sources(opener)
    return service, backend, opener, database


def _start(qtbot, service: PlayerService) -> None:
    service.play_queue([TRACK_ID], 0)
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PLAYING)
    qtbot.waitUntil(lambda: service.state.duration_us is not None)


def _plays(database: Database) -> list[dict[str, object]]:
    cursor = database.connection().execute("SELECT * FROM play_events ORDER BY started_at_utc")
    return [dict(row) for row in cursor.fetchall()]


def test_a_seek_in_a_live_stream_reloads_the_seekable_source_at_the_position(
    qapp, qtbot, tmp_path: Path
) -> None:
    service, backend, opener, database = _service(qapp, tmp_path)
    _start(qtbot, service)
    assert service.state.seekable is False
    assert service.state.duration_us == DURATION_US  # mpv reports 0: the track's duration is used

    service.seek(10_000_000)
    qtbot.waitUntil(lambda: bool(backend.load_ats))

    assert opener.seek_calls == [SOURCE_KEY]
    source, session_id, position = backend.load_ats[0]
    assert source.url == COMPLETE_URL
    assert position == 10_000_000
    assert session_id == service.state.session_id
    assert service.state.status is PlaybackStatus.PLAYING
    qtbot.waitUntil(lambda: service.state.seekable)
    service.close()
    database.close()


def test_seeks_made_while_the_source_is_asked_for_coalesce_to_the_last_one(
    qapp, qtbot, tmp_path: Path
) -> None:
    service, backend, opener, database = _service(qapp, tmp_path)
    _start(qtbot, service)
    gate = threading.Event()
    opener.seek_gate = gate

    service.seek(5_000_000)
    qtbot.waitUntil(lambda: bool(opener.seek_calls))
    service.seek(8_000_000)
    service.seek(12_000_000)
    assert service.state.position_us == 12_000_000
    assert service.state.seeking is True  # the bar shows the target while the job runs
    gate.set()

    qtbot.waitUntil(lambda: bool(backend.load_ats))
    assert len(opener.seek_calls) == 1
    assert len(backend.load_ats) == 1
    assert backend.load_ats[0][2] == 12_000_000
    service.close()
    database.close()


def test_the_reload_is_not_a_new_listening(qapp, qtbot, tmp_path: Path) -> None:
    service, backend, _opener, database = _service(qapp, tmp_path)
    _start(qtbot, service)
    service.seek(10_000_000)
    qtbot.waitUntil(lambda: bool(backend.load_ats))

    service.close()
    rows = _plays(database)
    assert [row["track_id"] for row in rows] == [TRACK_ID]
    database.close()


def test_a_reload_keeps_a_paused_track_paused(qapp, qtbot, tmp_path: Path) -> None:
    service, backend, _opener, database = _service(qapp, tmp_path)
    _start(qtbot, service)
    service.pause()
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PAUSED)

    service.seek(20_000_000)
    qtbot.waitUntil(lambda: bool(backend.load_ats))
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PAUSED)
    assert backend.load_ats[0][2] == 20_000_000
    service.close()
    database.close()


def test_a_failed_seekable_source_is_a_notice_and_the_track_plays_on(
    qapp, qtbot, tmp_path: Path
) -> None:
    service, backend, opener, database = _service(qapp, tmp_path)
    _start(qtbot, service)
    notices: list[str] = []
    service.sourceFailed.connect(notices.append)
    opener.seek_error = "Remote is still preparing this track."

    service.seek(10_000_000)
    qtbot.waitUntil(lambda: bool(notices))

    assert notices == ["Remote is still preparing this track."]
    assert backend.load_ats == []
    assert service.state.status is PlaybackStatus.PLAYING
    qtbot.waitUntil(lambda: not service.state.seeking)
    service.close()
    database.close()


def test_a_seekable_stream_is_sought_directly_without_the_plugin(
    qapp, qtbot, tmp_path: Path
) -> None:
    service, backend, opener, database = _service(qapp, tmp_path)
    backend.seekable = True
    _start(qtbot, service)
    qtbot.waitUntil(lambda: service.state.seekable)

    service.seek(10_000_000)
    qtbot.waitUntil(lambda: backend.position == 10_000_000)
    assert opener.seek_calls == []
    assert backend.load_ats == []
    service.close()
    database.close()
