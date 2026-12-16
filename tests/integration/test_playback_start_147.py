"""A queue can start its first track at a position, once the track can seek (plan 147, A2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.integration.test_playback_session import SessionBackend

from mtee.domain.playback import PlaybackStatus
from mtee.domain.tracks import TrackId
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.player_service import PlayerService


def _service(
    tmp_path: Path, backend: SessionBackend, qapp: object
) -> tuple[PlayerService, list[str]]:
    tracks: dict[str, dict[str, object]] = {}
    ids: list[str] = []
    for index in range(2):
        identity = str(TrackId.new())
        path = tmp_path / f"start-{index}.wav"
        path.write_bytes(b"service fixture")
        ids.append(identity)
        tracks[identity] = {
            "id": identity,
            "path": str(path),
            "title": f"Track {index}",
            "status": "readable",
            "durationUs": 12_000_000,
        }

    def resolver(identity: str) -> dict[str, object]:
        return dict(tracks[identity])

    service = PlayerService(resolver, FileAccessCoordinator(), backend, parent=qapp)  # type: ignore[arg-type]
    return service, ids


def test_a_start_position_seeks_the_chosen_track_once_it_plays(
    qapp: object, qtbot: Any, tmp_path: Path
) -> None:
    backend = SessionBackend()
    service, ids = _service(tmp_path, backend, qapp)
    service.play_queue(ids, start_index=0, start_position_us=5_000_000)
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PLAYING)
    assert backend.seeks == [5_000_000]
    qtbot.waitUntil(lambda: service.state.position_us == 5_000_000)
    service.close()


def test_without_a_start_position_nothing_is_sought(
    qapp: object, qtbot: Any, tmp_path: Path
) -> None:
    backend = SessionBackend()
    service, ids = _service(tmp_path, backend, qapp)
    service.play_queue(ids, start_index=0)
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PLAYING)
    assert backend.seeks == []
    service.close()


def test_the_start_position_is_not_applied_to_the_next_track(
    qapp: object, qtbot: Any, tmp_path: Path
) -> None:
    backend = SessionBackend()
    service, ids = _service(tmp_path, backend, qapp)
    service.play_queue(ids, start_index=0, start_position_us=3_000_000)
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PLAYING)
    assert backend.seeks == [3_000_000]
    service.next()
    qtbot.waitUntil(lambda: service.state.current_id == ids[1])
    qtbot.waitUntil(lambda: service.state.status is PlaybackStatus.PLAYING)
    assert backend.seeks == [3_000_000]
    service.close()
