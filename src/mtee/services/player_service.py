"""Single playback queue and native-player lifetime for every presentation."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot

from mtee.domain.loudness import NormalizationSettings, playback_gain_db
from mtee.domain.play_log import ClockReading, PlayedTrack, PlayEvent, PlayTracker
from mtee.domain.playback import PlaybackState, PlaybackStatus
from mtee.domain.playback_history import HistoryEntry, PlaybackHistory
from mtee.domain.playback_queue import QueueEntry, QueueState
from mtee.domain.source_tracks import PlayableSource, is_non_file_row
from mtee.domain.tracks import TrackId
from mtee.persistence.play_log_repository import PlayLogRepository
from mtee.persistence.playback_repository import PlaybackRepository, PlaybackSession
from mtee.persistence.settings_repository import SettingsRepository
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.player_backend import (
    BackendEvent,
    GaplessPlayerBackend,
    PlayerBackend,
    SeekReloadBackend,
)
from mtee.services.track_sources import TrackSourceOpener

__all__ = ["PlayerService"]

TrackResolver = Callable[[str], dict[str, Any]]
_LOGGER = logging.getLogger(__name__)
_VOLUME_KEY = "player.volume"
_MUTED_KEY = "player.muted"
# Slider drags write once, after the last move.
_SETTINGS_SAVE_DELAY_MS = 500
# The next track is handed to the backend when this much of the current one is left. The
# backend opens the file at once and the track stays read-locked until it is played, so the
# window stays short. It is 30 s so that a server track's transcode starts while the current
# track still plays (the server streams it as it is made).
_PREFETCH_LEAD_US = 30_000_000
# A refused prefetch (the next track is busy or missing) is not retried before this delay.
_PREFETCH_RETRY_SECONDS = 2.0


@dataclass(frozen=True, slots=True)
class _Prefetch:
    """The entry the backend will play right after the current one, with no gap."""

    session_id: int
    base_queue: QueueState
    next_queue: QueueState


@dataclass(frozen=True, slots=True)
class _SourceRequest:
    """A track without a file whose audio source a plugin is resolving, off the graphical thread.

    ``prefetch`` tells the early preparation of the next track (``base_queue`` and ``next_queue``
    then say which queue change it belongs to) from the load of the track the user asked for
    (``restore`` is true while the saved session is reopened in pause).
    """

    session_id: int
    track_id: str
    plugin_id: str
    source_key: str
    row: dict[str, Any]
    prefetch: bool = False
    restore: bool = False
    base_queue: QueueState | None = None
    next_queue: QueueState | None = None
    # A seek in a live stream: the plugin's seekable source is asked for, then loaded at the
    # target (see ``PlayerService._finish_reopen``).
    reopen: bool = False


class _SourceTask(QRunnable):
    """Runs the plugin's ``open`` on a thread of Qt's pool, so its signal is a Qt-thread signal."""

    def __init__(self, work: Callable[[], None]) -> None:
        super().__init__()
        self._work = work

    def run(self) -> None:
        self._work()


class _BackendEventBridge(QObject):
    eventReceived = Signal(object)
    sourceResolved = Signal(object)


class PlayerService(QObject):
    """Own the immutable queue, file read lease and state transitions."""

    stateChanged = Signal()
    positionChanged = Signal()
    queueChanged = Signal()
    trackAccessReleased = Signal(str)
    sessionSaveFailed = Signal(str)
    # Emitted on the graphical thread after a listening was stored in the play log.
    playLogWritten = Signal()
    _playLogStored = Signal()
    # A track from a plugin could not be opened; the text names the plugin. The interface shows
    # it as a notice, because playback has already gone on to the next track when it arrives.
    sourceFailed = Signal(str)

    def __init__(
        self,
        resolver: TrackResolver,
        file_access: FileAccessCoordinator,
        backend: PlayerBackend | None,
        *,
        backend_error: str = "",
        parent: QObject | None = None,
        clock: Callable[[], ClockReading] | None = None,
    ) -> None:
        super().__init__(parent)
        self._resolver = resolver
        self._file_access = file_access
        self._backend = backend
        self._backend_error = backend_error
        self._clock = clock or _system_clock
        self._state = PlaybackState()
        self._queue = QueueState()
        self._track_rows: dict[str, dict[str, Any]] = {}
        self._read_contexts: dict[int, AbstractContextManager] = {}
        self._read_track_ids: dict[int, str] = {}
        self._history = PlaybackHistory()
        self._history_recorded_entry: str | None = None
        self._play_tracker = PlayTracker()
        self._play_log_repository: PlayLogRepository | None = None
        self._device_id = ""
        self._play_log_futures: list[Future[int]] = []
        self._unmuted_volume = self._state.volume
        self._normalization = NormalizationSettings()
        self._transient_silence = False
        self._pending_seek_us: int | None = None
        self._pending_seek_started = 0.0
        self._pause_requested_session_id: int | None = None
        self._expected_pause_state: bool | None = None
        self._closed = False
        self._session_counter = 0
        self._prefetch: _Prefetch | None = None
        self._prefetch_refused: tuple[QueueState, float] | None = None
        # Tracks without a file (plan 125.2): the opener of the plugins, the requests being
        # resolved by session, and the load postponed until the plugins are loaded.
        self._sources: TrackSourceOpener | None = None
        self._source_requests: dict[int, _SourceRequest] = {}
        self._deferred_open: dict[str, Any] | None = None
        # A seek in a stream that cannot seek: the session whose seekable source is being asked
        # for, and the last target asked for meanwhile (seeks coalesce to it).
        self._reopen_session_id: int | None = None
        self._reopen_target_us = 0
        self._source_pool = QThreadPool(self)
        self._source_pool.setMaxThreadCount(4)
        self._session_repository: PlaybackRepository | None = None
        self._save_executor: ThreadPoolExecutor | None = None
        self._save_futures: list[Future[bool]] = []
        self._save_sequence = 0
        self._last_checkpoint = time.monotonic()
        self._restore_seek: tuple[int, int] | None = None
        self._settings_repository: SettingsRepository | None = None
        self._settings_timer = QTimer(self)
        self._settings_timer.setSingleShot(True)
        self._settings_timer.setInterval(_SETTINGS_SAVE_DELAY_MS)
        self._settings_timer.timeout.connect(self._save_settings)
        self.sessionSaveFailed.connect(self._on_session_save_failed)
        self._playLogStored.connect(self._on_play_log_stored)
        self._bridge = _BackendEventBridge(self)
        self._bridge.eventReceived.connect(
            self._handle_backend_event, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.sourceResolved.connect(
            self._on_source_resolved, Qt.ConnectionType.QueuedConnection
        )
        if backend is not None:
            backend.set_event_handler(self._bridge.eventReceived.emit)
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(100)
        self._position_timer.timeout.connect(self._poll_position)

    @property
    def state(self) -> PlaybackState:
        return self._state

    @property
    def queue_state(self) -> QueueState:
        return self._queue

    def attach_session(
        self, repository: PlaybackRepository, session: PlaybackSession | None
    ) -> None:
        """Begin ordered saves and restore the optional last session in pause."""
        if self._session_repository is not None:
            raise RuntimeError("A playback repository is already attached")
        self._session_repository = repository
        self._ensure_save_executor()
        if session is None:
            return
        self._save_sequence = session.write_sequence
        self._queue = session.queue
        self._history = PlaybackHistory(session.history)
        for item in session.history:
            if item.snapshot and item.track_id not in self._track_rows:
                self._track_rows[item.track_id] = dict(item.snapshot)
        for entry in (
            *session.queue.past,
            *((session.queue.current,) if session.queue.current else ()),
            *session.queue.upcoming,
        ):
            if entry.snapshot and entry.track_id not in self._track_rows:
                self._track_rows[entry.track_id] = dict(entry.snapshot)
        self._sync_queue_projection()
        if self._queue.current is not None:
            self._open_queue_current(initially_paused=True, restore_position_us=session.position_us)

    def attach_track_sources(self, opener: TrackSourceOpener) -> None:
        """Let the player play the tracks that plugins provide without a file.

        The opener runs off the graphical thread. A restored session whose track comes from a
        plugin waits here, in pause, until the plugins are loaded.
        """
        self._sources = opener
        deferred, self._deferred_open = self._deferred_open, None
        if deferred is not None and not self._closed:
            self._open_index(**deferred)

    def attach_play_log(self, repository: PlayLogRepository, device_id: str) -> None:
        """Append every closed listening to the permanent log, in the playback saver thread."""
        if self._play_log_repository is not None:
            raise RuntimeError("A play log repository is already attached")
        UUID(device_id)
        self._play_log_repository = repository
        self._device_id = device_id
        self._ensure_save_executor()

    def _ensure_save_executor(self) -> ThreadPoolExecutor:
        if self._save_executor is None:
            self._save_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="mtee-playback"
            )
        return self._save_executor

    def attach_settings(self, repository: SettingsRepository) -> None:
        """Restore the saved volume and mute without starting playback."""
        if self._settings_repository is not None:
            raise RuntimeError("A settings repository is already attached")
        self._settings_repository = repository
        stored_volume = repository.get_json(_VOLUME_KEY)
        stored_muted = repository.get_json(_MUTED_KEY)
        # bool is an int subclass, so the exact type is checked.
        volume = self._state.volume
        if type(stored_volume) is int and 0 <= stored_volume <= 100:
            volume = stored_volume
        muted = stored_muted if type(stored_muted) is bool else self._state.muted
        if volume:
            self._unmuted_volume = volume
        self._publish(volume=volume, muted=muted)
        if self._backend is not None:
            try:
                self._backend.set_volume(0 if muted else volume)
            except Exception as error:
                _LOGGER.warning("Could not apply the saved volume: %s", error)

    def set_normalization(self, settings: NormalizationSettings) -> None:
        """Use these loudness normalization choices from the next track on.

        The track that is playing takes its new gain at once: that change is one the user
        asked for. Nothing is loaded here, so the gain of a track is always set before its
        first sample, in ``_open_index``.
        """
        self._normalization = settings.normalized()
        if self._backend is None or self._closed or not self._state.current_id:
            return
        try:
            self._backend.set_gain_db(self._gain_db(self._resolver(self._state.current_id)))
        except Exception as error:
            _LOGGER.warning("Could not apply the loudness normalization: %s", error)
        # The queued entry carries the gain it was prepared with.
        self._cancel_prefetch()
        self._sync_prefetch()

    def _gain_db(self, track: dict[str, Any]) -> float:
        """Return the gain of a track row under the current normalization choices."""
        return playback_gain_db(
            track.get("loudnessLufs"), track.get("samplePeakDbfs"), self._normalization
        )

    def _schedule_settings_save(self) -> None:
        if self._settings_repository is None or self._closed:
            return
        self._settings_timer.start()

    @Slot()
    def _save_settings(self) -> None:
        """Write the volume and mute now. A failure is logged, never raised to the UI."""
        self._settings_timer.stop()
        repository = self._settings_repository
        if repository is None:
            return
        try:
            repository.set_json(_VOLUME_KEY, self._state.volume)
            repository.set_json(_MUTED_KEY, self._state.muted)
        except Exception:
            _LOGGER.exception("Could not save the player volume and mute")

    def _schedule_session_save(self) -> None:
        if self._session_repository is None or self._save_executor is None or self._closed:
            return
        self._save_sequence += 1
        snapshot = PlaybackSession(
            self._queue,
            max(0, self._state.position_us),
            self._save_sequence,
            self._history.entries,
        )
        future = self._save_executor.submit(self._session_repository.save, snapshot)
        self._save_futures.append(future)
        future.add_done_callback(self._report_save_result)

    def _report_save_result(self, future: Future[bool]) -> None:
        error = future.exception()
        if error is not None:
            self.sessionSaveFailed.emit(str(error))

    @Slot(str)
    def _on_session_save_failed(self, message: str) -> None:
        self._publish(error_message=f"Could not save playback session: {message}")

    def flush_session(self) -> None:
        """Persist the effective final position before native player teardown."""
        self._save_settings()
        if self._session_repository is not None and self._save_executor is not None:
            if self._state.current_id and self._backend is not None:
                try:
                    position = self._backend.position_us()
                except Exception:
                    # Expected when the native player is already tearing down.
                    _LOGGER.debug("Could not read the final playback position", exc_info=True)
                else:
                    if position is not None:
                        self._publish(position_us=max(0, int(position)))
            self._schedule_session_save()
        futures = self._save_futures
        self._save_futures = []
        for future in futures:
            future.result()
        play_log_futures = self._play_log_futures
        self._play_log_futures = []
        wait(play_log_futures)

    def _submit_play_events(self, event: PlayEvent | None) -> None:
        """Append a closed listening in the saver thread; a failure is logged, not raised."""
        repository = self._play_log_repository
        executor = self._save_executor
        if event is None or repository is None or executor is None:
            return
        future = executor.submit(repository.insert_events, [event], self._device_id)
        self._play_log_futures.append(future)
        future.add_done_callback(_log_play_log_failure)
        # The callback runs on the saver thread; the signal is queued to the graphical thread.
        future.add_done_callback(self._on_play_log_done)

    def _on_play_log_done(self, future: Future[int]) -> None:
        if future.exception() is None:
            self._playLogStored.emit()

    @Slot()
    def _on_play_log_stored(self) -> None:
        """Runs on the graphical thread, so the listeners of playLogWritten do too."""
        self.playLogWritten.emit()

    def _open_play_event(self, track_id: str, track: dict[str, Any], *, playing: bool) -> None:
        played = PlayedTrack(
            track_id=track_id,
            path=str(track.get("path", "")),
            artist=str(track.get("artist", "")),
            title=str(track.get("title", "")),
            album=str(track.get("album", "")),
            duration_us=_duration_us(track) or 0,
        )
        self._submit_play_events(self._play_tracker.open(played, self._clock(), playing=playing))

    def _end_play_event(self, *, completed: bool) -> None:
        """Close the open listening, if any, so it reaches the log."""
        if self._play_tracker.is_open:
            self._submit_play_events(self._play_tracker.close(self._clock(), completed=completed))

    def _set_play_clock(self, playing: bool) -> None:
        if self._play_tracker.is_open:
            self._play_tracker.set_playing(playing, self._clock())

    def _checkpoint_play_clock(self) -> None:
        if self._play_tracker.is_open:
            self._play_tracker.checkpoint(self._clock())

    @property
    def current_track(self) -> dict[str, Any]:
        return dict(self._track_rows.get(self._state.current_id, {}))

    @property
    def pause_pending(self) -> bool:
        """Whether the current loading session should start in a paused state."""
        return self._pause_requested_session_id == self._state.session_id

    def refresh_track(self, track_id: str) -> None:
        """Refresh queue labels after a verified source metadata edit."""
        if track_id not in self._track_rows:
            return
        try:
            row = self._resolver(track_id)
        except Exception:
            # The resolver is an injected callable; keep the previous row.
            _LOGGER.warning("Could not refresh the queue row for track %s", track_id, exc_info=True)
        else:
            if row:
                self._track_rows[track_id] = dict(row)
        self.queueChanged.emit()
        if track_id == self._state.current_id:
            self.stateChanged.emit()

    def queue_rows(self) -> list[dict[str, Any]]:
        rows = []
        entries = (
            *self._queue.past,
            *((self._queue.current,) if self._queue.current else ()),
            *self._queue.upcoming,
        )
        for index, entry in enumerate(entries):
            track_id = entry.track_id
            track = dict(self._track_rows.get(track_id, {}))
            rows.append(
                {
                    **track,
                    "id": track_id,
                    "trackId": track_id,
                    "entryId": entry.entry_id,
                    "origin": entry.origin,
                    "source": entry.source,
                    "sourceTitle": entry.source_title,
                    "revision": self._queue.revision,
                    "current": self._queue.current is entry,
                    "available": _available(track),
                    "index": index,
                }
            )
        return rows

    def up_next(self) -> list[dict[str, Any]]:
        start = len(self._queue.past) + (1 if self._queue.current else 0)
        return [dict(row) for row in self.queue_rows()[start:]]

    def clear_history(self) -> int:
        """Forget the remembered listenings of the History panel and return how many.

        The queue, the current track and the permanent listening log are kept.
        """
        removed = len(self._history.entries)
        if removed == 0:
            return 0
        self._history = PlaybackHistory()
        self._trim_track_rows()
        self._schedule_session_save()
        self.stateChanged.emit()
        return removed

    def history_rows(self) -> list[dict[str, Any]]:
        """The listenings, most recent first, each merged with the freshest track row."""
        rows = []
        for entry in self._history.entries:
            track = {**entry.snapshot, **self._track_rows.get(entry.track_id, {})}
            rows.append(
                {
                    **track,
                    "id": entry.track_id,
                    "trackId": entry.track_id,
                    "historyId": entry.history_id,
                    "playedAt": entry.played_at_utc,
                    "source": entry.source,
                    "sourceTitle": entry.source_title,
                    "available": _available(track),
                }
            )
        return rows

    def play_history_entry(self, history_id: str) -> bool:
        """Play a past listening now as a new occurrence, leaving the queue as it is."""
        entry = self._history.find(history_id)
        if entry is None:
            return False
        track = {**entry.snapshot, **self._track_rows.get(entry.track_id, {})}
        if not _available(track):
            return False
        self._track_rows[entry.track_id] = dict(track)
        occurrence = QueueEntry.create(
            entry.track_id,
            "manual",
            source=entry.source,
            source_title=entry.source_title,
            snapshot=track,
        )
        self._queue = self._queue.insert_current(occurrence)
        self._open_queue_current()
        return True

    def enqueue_history_entry(self, history_id: str) -> tuple[str, ...]:
        """Append a past listening to the manual part of the queue."""
        entry = self._history.find(history_id)
        if entry is None:
            return ()
        track = {**entry.snapshot, **self._track_rows.get(entry.track_id, {})}
        return self.enqueue_tracks(
            [entry.track_id],
            source=entry.source,
            source_title=entry.source_title,
            tracks=[{**track, "id": entry.track_id}],
        )

    def _record_history(self) -> None:
        """Remember the track being left, once per occurrence."""
        track_id = self._state.current_id
        entry_id = self._state.current_entry_id
        if not track_id or entry_id == self._history_recorded_entry:
            return
        self._history_recorded_entry = entry_id
        self._history = self._history.record(
            HistoryEntry(
                history_id=str(uuid4()),
                track_id=track_id,
                snapshot=dict(self._track_rows.get(track_id, {})),
                source=self._state.source,
                source_title=self._state.source_title,
                played_at_utc=datetime.now(UTC).isoformat(timespec="seconds"),
            )
        )

    def play_queue(
        self,
        track_ids: list[str] | tuple[str, ...],
        start_index: int = 0,
        *,
        source: str = "",
        source_title: str = "",
        tracks: list[dict[str, Any]] | None = None,
        start_position_us: int = 0,
    ) -> None:
        """Copy the visible order now; later view changes cannot mutate this queue.

        ``start_position_us`` starts the chosen track playing at that position, once it can seek
        (a chapter of a tracklist, plan 147); 0 starts it at the beginning.
        """
        ids = tuple(str(track_id) for track_id in track_ids)
        if not ids or not 0 <= start_index < len(ids):
            return
        if tracks is not None:
            for track in tracks:
                track_id = str(track.get("id", ""))
                if track_id in ids:
                    self._track_rows[track_id] = dict(track)
        for track_id in ids:
            if track_id not in self._track_rows:
                try:
                    row = self._resolver(track_id)
                except Exception:
                    # The resolver is an injected callable; the entry keeps no snapshot.
                    _LOGGER.warning("Could not resolve queue track %s", track_id, exc_info=True)
                else:
                    if row:
                        self._track_rows[track_id] = dict(row)
        entries = [
            QueueEntry.create(
                track_id,
                "context",
                source=source,
                source_title=source_title,
                snapshot=self._track_rows.get(track_id),
            )
            for track_id in ids
        ]
        self._queue = self._queue.start_context(
            entries, start_index, source=source, source_title=source_title
        )
        self._open_queue_current(restore_position_us=max(0, int(start_position_us)))
        self._trim_track_rows()

    def enqueue_tracks(
        self,
        track_ids: list[str] | tuple[str, ...],
        *,
        source: str = "",
        source_title: str = "",
        tracks: list[dict[str, Any]] | None = None,
    ) -> tuple[str, ...]:
        rows = {str(row.get("id", "")): dict(row) for row in tracks or []}
        entries = []
        for track_id in track_ids:
            identity = str(track_id)
            snapshot = rows.get(identity) or self._track_rows.get(identity)
            if snapshot is None:
                try:
                    snapshot = self._resolver(identity)
                except Exception:
                    # The resolver is an injected callable; the entry keeps no snapshot.
                    _LOGGER.warning("Could not resolve queued track %s", identity, exc_info=True)
            if snapshot:
                self._track_rows[identity] = dict(snapshot)
            entries.append(
                QueueEntry.create(
                    identity,
                    "manual",
                    source=source,
                    source_title=source_title,
                    snapshot=dict(snapshot) if snapshot else None,
                )
            )
        if entries:
            self._queue = self._queue.enqueue(entries)
            self._sync_queue_projection()
            self._schedule_session_save()
        return tuple(entry.entry_id for entry in entries)

    def remove_queue_entry(self, entry_id: str) -> bool:
        changed = self._queue.remove(entry_id)
        if changed is self._queue:
            return False
        self._queue = changed
        self._sync_queue_projection()
        self._schedule_session_save()
        return True

    def move_queue_entry(self, entry_id: str, before_entry_id: str | None) -> bool:
        changed = self._queue.move(entry_id, before_entry_id)
        if changed is self._queue:
            return False
        self._queue = changed
        self._sync_queue_projection()
        self._schedule_session_save()
        return True

    def play_entry(self, entry_id: str) -> bool:
        changed = self._queue.play_entry(entry_id)
        if changed is self._queue:
            return False
        self._queue = changed
        self._open_queue_current()
        return True

    def _queue_track_ids(self) -> tuple[str, ...]:
        entries = (
            *self._queue.past,
            *((self._queue.current,) if self._queue.current else ()),
            *self._queue.upcoming,
        )
        return tuple(entry.track_id for entry in entries)

    def _sync_queue_projection(self) -> None:
        self._publish(
            track_ids=self._queue_track_ids(),
            current_index=len(self._queue.past) if self._queue.current else -1,
            shuffle=self._queue.shuffle,
            repeat=self._queue.repeat,
        )
        self.queueChanged.emit()
        self._sync_prefetch()

    def _open_queue_current(
        self, *, initially_paused: bool = False, restore_position_us: int = 0
    ) -> None:
        if self._queue.current is None:
            return
        self._open_index(
            len(self._queue.past),
            track_ids=self._queue_track_ids(),
            source=self._queue.current.source or self._queue.source,
            source_title=self._queue.current.source_title or self._queue.source_title,
            initially_paused=initially_paused,
            restore_position_us=restore_position_us,
        )

    @Slot()
    def toggle_play(self) -> None:
        if self._state.status is PlaybackStatus.PLAYING:
            self.pause()
        elif self._state.status is PlaybackStatus.PAUSED:
            self.resume()
        elif self._state.status is PlaybackStatus.LOADING:
            if self.pause_pending:
                self.resume()
            else:
                self.pause()
        elif self._state.status in (PlaybackStatus.ERROR, PlaybackStatus.ENDED):
            self.retry()
        elif self._queue.current is None and self._queue.upcoming:
            self._queue = self._queue.next()
            self._open_queue_current()

    @Slot()
    def pause(self) -> None:
        if self._state.status is PlaybackStatus.LOADING and self._state.current_id:
            if not self.pause_pending:
                self._pause_requested_session_id = self._state.session_id
                self._expected_pause_state = True
                try:
                    if self._backend is not None:
                        self._backend.set_paused(True)
                except Exception as error:
                    self._fail(str(error))
                    return
                self.stateChanged.emit()
            return
        if self._backend is None or self._state.status is not PlaybackStatus.PLAYING:
            return
        try:
            self._expected_pause_state = True
            self._backend.set_paused(True)
            self._publish(status=PlaybackStatus.PAUSED)
            self._set_play_clock(False)
            self._poll_position()
            self._schedule_session_save()
        except Exception as error:
            self._fail(str(error))

    @Slot()
    def resume(self) -> None:
        if self._state.status is PlaybackStatus.LOADING:
            if self.pause_pending:
                self._pause_requested_session_id = None
                self._expected_pause_state = False
                self.stateChanged.emit()
            return
        if self._backend is None or self._state.status is not PlaybackStatus.PAUSED:
            return
        try:
            self._expected_pause_state = False
            self._backend.set_paused(False)
            self._publish(status=PlaybackStatus.PLAYING)
            self._set_play_clock(True)
            self._schedule_session_save()
        except Exception as error:
            self._fail(str(error))

    @Slot()
    def next(self) -> None:
        if self._queue.current is None and not self._queue.upcoming:
            return
        if self._queue.repeat == "one" and self._queue.current is not None:
            # Repeat one: Next restarts the same track, like a natural end.
            self._open_index(self._state.current_index)
        elif self._queue.upcoming:
            self._queue = self._queue.next()
            self._open_queue_current()
        elif self._queue.repeat == "all":
            self._queue = self._queue.repeat_all()
            self._open_queue_current()
        else:
            self._finish(stop_backend=True)

    @Slot(int)
    def play_index(self, index: int) -> None:
        """Play an existing row without capturing or rebuilding the queue."""
        target = int(index)
        current_index = len(self._queue.past)
        if target == current_index and self._queue.current:
            self._open_queue_current()
        elif target > current_index:
            offset = target - current_index - (1 if self._queue.current else 0)
            if 0 <= offset < len(self._queue.upcoming):
                self.play_entry(self._queue.upcoming[offset].entry_id)
        elif 0 <= target < current_index:
            while len(self._queue.past) > target:
                self._queue = self._queue.previous()
            self._open_queue_current()

    @Slot()
    def previous(self) -> None:
        if self._queue.current is None:
            return
        position = self._effective_previous_position()
        if position >= 3_000_000:
            self._restart_current()
        elif self._queue.past:
            self._queue = self._queue.previous()
            self._open_queue_current()
        elif self._queue.repeat == "all" and self._queue.context_order:
            self._queue = self._queue.previous_wrap()
            self._open_queue_current()
        else:
            self._restart_current()

    def _effective_previous_position(self) -> int:
        if self._pending_seek_us is not None:
            return self._pending_seek_us
        if self._backend is not None:
            try:
                position = self._backend.position_us()
            except Exception:
                # Expected when the native player is already tearing down.
                _LOGGER.debug("Could not read the playback position", exc_info=True)
            else:
                if position is not None:
                    return max(0, int(position))
        return self._state.position_us

    def _restart_current(self) -> None:
        if self._can_seek():
            # A restart is a new listening: the current one ends, a new one begins.
            track_id = self._state.current_id
            self._end_play_event(completed=False)
            self._open_play_event(
                track_id,
                dict(self._track_rows.get(track_id, {})),
                playing=self._state.status is PlaybackStatus.PLAYING,
            )
        self.seek(0)
        if self._state.status is PlaybackStatus.PAUSED:
            self.resume()

    def _can_seek(self) -> bool:
        return (
            self._backend is not None
            and bool(self._state.current_id)
            and self._state.seekable
            and self._state.duration_us is not None
        )

    def _can_reopen_for_seek(self) -> bool:
        """Whether a seek can be made by reloading a plugin's seekable source (a live stream)."""
        row = self._track_rows.get(self._state.current_id, {})
        return (
            isinstance(self._backend, SeekReloadBackend)
            and self._sources is not None
            and bool(self._state.current_id)
            and self._state.status in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED)
            and not self._state.seekable
            and is_non_file_row(row)
        )

    def _seek_by_reopen(self, target: int) -> None:
        """Show the target at once and ask the plugin for a seekable source (on a job thread).

        Seeks made while the source is being asked for only move the target; one request runs.
        """
        self._reopen_target_us = target
        self._publish(position_us=target, seeking=True)
        session_id = self._state.session_id
        if self._reopen_session_id == session_id or self._sources is None:
            return
        row = dict(self._track_rows.get(self._state.current_id, {}))
        self._reopen_session_id = session_id
        self._start_source_resolve(
            _SourceRequest(
                session_id=session_id,
                track_id=self._state.current_id,
                plugin_id=str(row["sourcePluginId"]),
                source_key=str(row["sourceKey"]),
                row=row,
                reopen=True,
            )
        )

    def _finish_reopen(
        self, request: _SourceRequest, source: PlayableSource | None, error: str
    ) -> None:
        """Load the seekable source at the target, in the same play, unless the seek is stale."""
        if self._reopen_session_id == request.session_id:
            self._reopen_session_id = None
        backend = self._backend
        current = request.session_id == self._state.session_id
        playing = self._state.status in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED)
        if not current or not playing or backend is None:
            return
        if source is None:
            # The track plays on as it was; the position is read from it again.
            self._publish(seeking=False)
            self.sourceFailed.emit(error or "This track cannot be moved within yet.")
            return
        if not isinstance(backend, SeekReloadBackend):
            return
        target = min(self._reopen_target_us, self._state.duration_us or self._reopen_target_us)
        paused = self._state.status is PlaybackStatus.PAUSED
        new_session = self._next_session_id()
        reload_request = replace(request, session_id=new_session, reopen=False)
        try:
            self._acquire_source_lease(reload_request, source)
            # The queued entry is part of the playlist that the reload replaces: forget it now,
            # the prefetch is prepared again once the seek is done (see _poll_position).
            self._cancel_prefetch()
            self._checkpoint_play_clock()
            self._expected_pause_state = paused
            self._pause_requested_session_id = new_session if paused else None
            backend.set_paused(paused)
            self._pending_seek_us = target
            self._pending_seek_started = time.monotonic()
            self._publish(session_id=new_session, position_us=target, seeking=True)
            backend.load_at(source, new_session, target)
        except Exception as problem:
            self._release_read_lease(new_session)
            self._fail(str(problem))
            return
        _LOGGER.debug("Playback reopened for a seek session=%s at=%s", new_session, target)

    @Slot(int)
    def seek(self, position_us: int) -> None:
        duration_us = self._state.duration_us
        if self._backend is None or duration_us is None:
            return
        target = max(0, min(int(position_us), duration_us))
        if not self._can_seek():
            if self._can_reopen_for_seek():
                self._seek_by_reopen(target)
            return
        try:
            self._backend.seek(target)
            self._checkpoint_play_clock()
            self._pending_seek_us = target
            self._pending_seek_started = time.monotonic()
            self._publish(position_us=target, seeking=True)
        except Exception as error:
            self._fail(str(error))

    @Slot(int)
    def set_volume(self, volume: int) -> None:
        value = max(0, min(100, int(volume)))
        muted = self._state.muted
        try:
            if self._backend is not None:
                self._backend.set_volume(0 if muted or self._transient_silence else value)
            if value:
                self._unmuted_volume = value
            self._publish(volume=value)
            self._schedule_settings_save()
        except Exception as error:
            self._fail(str(error))

    @Slot()
    def toggle_mute(self) -> None:
        muted = not self._state.muted
        try:
            if self._backend is not None:
                self._backend.set_volume(
                    0 if muted or self._transient_silence else self._state.volume
                )
            if not muted:
                self._unmuted_volume = max(1, self._state.volume)
            self._publish(muted=muted)
            self._schedule_settings_save()
        except Exception as error:
            self._fail(str(error))

    def set_transient_silence(self, silent: bool) -> None:
        """Cut the sound, or restore it, without changing the volume the user chose.

        Used while scrubbing fast. It publishes neither ``muted`` nor ``volume``, so no
        control moves, and it follows the user's mute: restoring never unmutes. Loading a
        track, an error, the end of a track and closing all lift it.
        """
        if self._backend is None or self._closed or silent == self._transient_silence:
            return
        self._transient_silence = silent
        try:
            self._backend.set_volume(0 if silent or self._state.muted else self._state.volume)
        except Exception as error:
            self._transient_silence = False
            self._fail(str(error))

    @Slot()
    def toggle_shuffle(self) -> None:
        self._queue = self._queue.set_shuffle(not self._queue.shuffle)
        self._sync_queue_projection()
        self._schedule_session_save()

    @Slot()
    def cycle_repeat(self) -> None:
        value = cast(
            Literal["off", "one", "all"],
            {"off": "all", "all": "one", "one": "off"}[self._state.repeat],
        )
        self._queue = self._queue.set_repeat(value)
        self._sync_queue_projection()
        self._schedule_session_save()

    @Slot()
    def retry(self) -> None:
        if self._state.current_index >= 0:
            self._open_index(self._state.current_index)

    @Slot(str)
    def stop_and_release(self, track_id: str = "") -> bool:
        """Stop the currently played UUID and explicitly release its read lease."""
        if not self._state.current_id or (track_id and track_id != self._state.current_id):
            return False
        self._end_play_event(completed=False)
        self._cancel_prefetch()
        self._source_requests.clear()
        self._deferred_open = None
        next_session = self._next_session_id()
        self._pause_requested_session_id = None
        self._expected_pause_state = None
        self._publish(
            status=PlaybackStatus.IDLE,
            session_id=next_session,
            current_id="",
            current_entry_id="",
            current_index=-1,
            position_us=0,
            duration_us=None,
            seekable=False,
            error_message="",
            seeking=False,
        )
        self._position_timer.stop()
        if self._backend is not None:
            try:
                self._backend.stop()
            except Exception as error:
                self._publish(status=PlaybackStatus.ERROR, error_message=str(error))
        else:
            self._release_read_lease(self._state.session_id - 1)
        return True

    def close(self) -> None:
        if self._closed:
            return
        flush_error: Exception | None = None
        try:
            # Shutdown flushes the open listening: its heard time so far is kept.
            self._end_play_event(completed=False)
            self.flush_session()
        except Exception as error:
            flush_error = error
        self._closed = True
        self._source_requests.clear()
        self._source_pool.clear()
        # A plugin's open() that is still running is given a moment; its answer is dropped.
        self._source_pool.waitForDone(2000)
        self._transient_silence = False
        if self._save_executor is not None:
            self._save_executor.shutdown(wait=True)
        self._position_timer.stop()
        self.stop_and_release()
        if self._backend is not None:
            self._backend.set_event_handler(None)
            self._backend.close()
        # A successful backend close is the confirmation that native file handles
        # are gone. On failure, retain every lease rather than report a false release.
        self._release_read_lease()
        if flush_error is not None:
            raise flush_error

    def _open_index(
        self,
        index: int,
        *,
        track_ids: tuple[str, ...] | None = None,
        source: str | None = None,
        source_title: str | None = None,
        initially_paused: bool = False,
        restore_position_us: int = 0,
    ) -> None:
        ids = track_ids or self._state.track_ids
        if not 0 <= index < len(ids):
            return
        # Any change of track, including repeat one and replay, ends the open listening.
        self._end_play_event(completed=False)
        self._cancel_prefetch()
        self._source_requests.clear()
        self._deferred_open = None
        self._pause_requested_session_id = None
        self._expected_pause_state = initially_paused
        self._restore_seek = None
        track_id = ids[index]
        previous_id = self._state.current_id
        next_entry_id = self._queue.current.entry_id if self._queue.current else ""
        if previous_id and self._state.current_entry_id != next_entry_id:
            self._record_history()
        session_id = self._next_session_id()
        if initially_paused:
            self._pause_requested_session_id = session_id
            self._restore_seek = (session_id, max(0, restore_position_us))
        elif restore_position_us > 0:
            # The track plays on from here; the seek waits until the file can seek (plan 147).
            self._restore_seek = (session_id, restore_position_us)
        _LOGGER.debug("Playback request session=%s track=%s", session_id, track_id)
        current_source = self._state.source if source is None else source
        current_title = self._state.source_title if source_title is None else source_title
        self._publish_new_track(
            status=PlaybackStatus.LOADING,
            track_ids=tuple(ids),
            index=index,
            track_id=track_id,
            entry_id=next_entry_id,
            session_id=session_id,
            source=current_source,
            source_title=current_title,
        )
        if not initially_paused:
            self._schedule_session_save()
        if self._backend is not None and previous_id:
            try:
                self._backend.stop()
            except Exception as error:
                self._fail(str(error))
                return
        self._position_timer.start()
        if self._backend is None:
            self._fail(self._backend_error or "The audio runtime is unavailable.")
            return
        try:
            # Resolve again at load time so a moved or replaced file does not rely
            # on a path captured when the queue was created.
            track = self._resolver(track_id)
            self._track_rows[track_id] = dict(track)
            if is_non_file_row(track):
                # A plugin provides this track: its audio source is resolved off this thread,
                # and the load goes on in ``_finish_source_load``.
                self._begin_source_load(
                    session_id,
                    track,
                    restore=initially_paused,
                    postponed={
                        "index": index,
                        "track_ids": tuple(ids),
                        "source": source,
                        "source_title": source_title,
                        "initially_paused": initially_paused,
                        "restore_position_us": restore_position_us,
                    },
                )
                return
            path = Path(str(track.get("path", "")))
            if not path.is_file():
                raise FileNotFoundError(f"The audio file is unavailable: {path}")
            context = self._file_access.acquire_read(
                TrackId.parse(track_id), "playback", timeout_seconds=0
            )
            context.__enter__()
            self._read_contexts[session_id] = context
            self._read_track_ids[session_id] = track_id
            self._start_backend_load(path, session_id, track_id, track, initially_paused)
        except Exception as error:
            self._release_read_lease(session_id)
            self._fail(str(error))

    def _start_backend_load(
        self,
        target: Path | PlayableSource,
        session_id: int,
        track_id: str,
        track: dict[str, Any],
        paused: bool,
    ) -> None:
        """Set the volume, the gain and the pause of a new session, then load ``target``."""
        backend = self._backend
        if backend is None:
            raise RuntimeError(self._backend_error or "The audio runtime is unavailable.")
        self._transient_silence = False
        backend.set_volume(0 if self._state.muted else self._state.volume)
        # The gain of this track is set before the load, so its first sample is heard
        # at the normalized level. Nothing is preloaded: each track is loaded here.
        backend.set_gain_db(self._gain_db(track))
        # An explicit activation means "play this track". Reset the native
        # pause property here, once, before load so a previous track's pause
        # cannot leak into the new session.
        backend.set_paused(paused)
        self._open_play_event(track_id, track, playing=False)
        backend.load(target, session_id)
        _LOGGER.debug("Playback load command sent session=%s track=%s", session_id, track_id)

    # ------------------------------------------------------------ tracks without a file

    def _begin_source_load(
        self,
        session_id: int,
        track: dict[str, Any],
        *,
        restore: bool,
        postponed: dict[str, Any],
    ) -> None:
        """Start resolving the audio source of a plugin track for the session just published."""
        plugin_id = str(track["sourcePluginId"])
        track_id = str(track.get("id", ""))
        opener = self._sources
        if opener is None:
            if restore:
                self._deferred_open = postponed  # reopened by attach_track_sources, in pause
                return
            raise RuntimeError("No plugin provides the audio of this track.")
        if str(track.get("status", "")) != "readable":
            self._source_failed(
                f"{opener.plugin_title(plugin_id)} no longer provides this track.",
                skip=not restore,
            )
            return
        self._start_source_resolve(
            _SourceRequest(
                session_id=session_id,
                track_id=track_id,
                plugin_id=plugin_id,
                source_key=str(track["sourceKey"]),
                row=dict(track),
                restore=restore,
            )
        )

    def _start_source_resolve(self, request: _SourceRequest) -> None:
        """Call the plugin's ``open`` on a worker thread; the answer comes back by signal."""
        opener = self._sources
        if opener is None:
            return
        self._source_requests[request.session_id] = request
        bridge = self._bridge

        def work() -> None:
            outcome: tuple[_SourceRequest, PlayableSource | None, str]
            try:
                resolve = opener.open_seekable if request.reopen else opener.open
                outcome = (request, resolve(request.plugin_id, request.source_key), "")
            except Exception as error:
                # The opener is the plugin boundary: whatever it raises is reported, not raised.
                outcome = (request, None, str(error) or type(error).__name__)
            try:
                bridge.sourceResolved.emit(outcome)
            except RuntimeError:
                _LOGGER.debug("The player closed before a track source was resolved")

        self._source_pool.start(_SourceTask(work))

    @Slot(object)
    def _on_source_resolved(self, outcome: object) -> None:
        if self._closed or not isinstance(outcome, tuple):
            return
        request, source, error = outcome
        if self._source_requests.get(request.session_id) is not request:
            return  # cancelled: another track was chosen, or the queue changed
        del self._source_requests[request.session_id]
        if request.reopen:
            self._finish_reopen(request, source, error)
        elif request.prefetch:
            self._finish_source_prefetch(request, source, error)
        else:
            self._finish_source_load(request, source, error)

    def _acquire_source_lease(self, request: _SourceRequest, source: PlayableSource) -> None:
        """Hold a read lease on a local file source; a URL source is never locked."""
        if source.path is None:
            return
        if not source.path.is_file():
            raise FileNotFoundError(f"The audio file is unavailable: {source.path.name}")
        context = self._file_access.acquire_read(
            TrackId.parse(request.track_id), "playback", timeout_seconds=0
        )
        context.__enter__()
        self._read_contexts[request.session_id] = context
        self._read_track_ids[request.session_id] = request.track_id

    def _finish_source_load(
        self, request: _SourceRequest, source: PlayableSource | None, error: str
    ) -> None:
        if request.session_id != self._state.session_id or self._backend is None:
            return
        if source is None:
            self._source_failed(error, skip=not request.restore)
            return
        try:
            self._acquire_source_lease(request, source)
            self._track_rows[request.track_id] = dict(request.row)
            self._start_backend_load(
                source, request.session_id, request.track_id, request.row, self.pause_pending
            )
        except Exception as problem:
            self._release_read_lease(request.session_id)
            title = self._sources.plugin_title(request.plugin_id) if self._sources else ""
            self._source_failed(
                f"{title} could not play this track: {problem}", skip=not request.restore
            )

    def _finish_source_prefetch(
        self, request: _SourceRequest, source: PlayableSource | None, error: str
    ) -> None:
        backend = self._backend
        if (
            not isinstance(backend, GaplessPlayerBackend)
            or request.base_queue is None
            or request.base_queue is not self._queue
            or request.next_queue is None
        ):
            return
        if source is None:
            # Not fatal: the track is opened again when the current one ends, and a failure is
            # then reported with the usual error.
            _LOGGER.debug("Could not prepare the next plugin track %s: %s", request.track_id, error)
            self._prefetch_refused = (self._queue, time.monotonic() + _PREFETCH_RETRY_SECONDS)
            return
        try:
            self._acquire_source_lease(request, source)
            backend.queue_next(source, request.session_id, self._gain_db(request.row))
        except Exception as problem:
            _LOGGER.debug("Could not prepare the next track %s: %s", request.track_id, problem)
            self._release_read_lease(request.session_id)
            self._prefetch_refused = (self._queue, time.monotonic() + _PREFETCH_RETRY_SECONDS)
            return
        self._track_rows[request.track_id] = dict(request.row)
        self._prefetch = _Prefetch(request.session_id, request.base_queue, request.next_queue)
        _LOGGER.debug(
            "Playback next prepared session=%s track=%s", request.session_id, request.track_id
        )

    def _source_failed(self, message: str, *, skip: bool, source_closed: bool = False) -> None:
        """Report a plugin track that cannot be played, then go on with the next one.

        The message names the plugin. It is announced as a notice, because the next track
        replaces the error state at once; with no next track the player stays in the error
        state and shows it.
        """
        _LOGGER.warning("Playback of a plugin track failed: %s", message)
        self.sourceFailed.emit(message)
        self._fail(message, source_closed=source_closed)
        if skip and self._queue.upcoming:
            self._queue = self._queue.next()
            self._open_queue_current()

    def _next_session_id(self) -> int:
        """A session number never used before, so a cancelled entry cannot be mistaken."""
        self._session_counter = max(self._session_counter, self._state.session_id) + 1
        return self._session_counter

    def _plan_next(self) -> tuple[QueueState, QueueState] | None:
        """The queue after the natural end of the current track, without applying it."""
        queue = self._queue
        if queue.current is None:
            return None
        if queue.repeat == "one":
            return queue, queue
        if queue.upcoming:
            return queue, queue.next()
        if queue.repeat == "all":
            return queue, queue.repeat_all()
        return None

    def _sync_prefetch(self) -> None:
        """Keep the backend's queued entry equal to the track that naturally follows."""
        backend = self._backend
        if self._closed or not isinstance(backend, GaplessPlayerBackend):
            return
        if self._prefetch is not None:
            if self._prefetch.base_queue is self._queue:
                return
            # The queue, shuffle or repeat changed: the queued entry is not the next one.
            self._cancel_prefetch()
        resolving = self._prefetch_request()
        if resolving is not None:
            if resolving.base_queue is self._queue:
                return  # the plugin is still resolving the next track
            self._cancel_prefetch()
        state = self._state
        if (
            not state.current_id
            or state.status not in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED)
            or state.duration_us is None
            or state.seeking
            or state.duration_us - state.position_us > _PREFETCH_LEAD_US
        ):
            return
        refused = self._prefetch_refused
        if refused is not None and refused[0] is self._queue and time.monotonic() < refused[1]:
            return
        plan = self._plan_next()
        if plan is None or plan[1].current is None:
            return
        base_queue, next_queue = plan
        track_id = plan[1].current.track_id
        session_id = self._next_session_id()
        context: AbstractContextManager | None = None
        try:
            track = self._resolver(track_id)
            if is_non_file_row(track):
                self._prefetch_source(session_id, track, base_queue, next_queue)
                return
            path = Path(str(track.get("path", "")))
            if not path.is_file():
                raise FileNotFoundError(f"The audio file is unavailable: {path}")
            context = self._file_access.acquire_read(
                TrackId.parse(track_id), "playback", timeout_seconds=0
            )
            context.__enter__()
            backend.queue_next(path, session_id, self._gain_db(track))
        except Exception as error:
            # Not fatal: the track is then loaded when the current one ends, as before.
            _LOGGER.debug("Could not prepare the next track %s: %s", track_id, error)
            if context is not None:
                with suppress(Exception):
                    context.__exit__(None, None, None)
            self._prefetch_refused = (self._queue, time.monotonic() + _PREFETCH_RETRY_SECONDS)
            return
        self._track_rows[track_id] = dict(track)
        self._read_contexts[session_id] = context
        self._read_track_ids[session_id] = track_id
        self._prefetch = _Prefetch(session_id, base_queue, next_queue)
        _LOGGER.debug("Playback next prepared session=%s track=%s", session_id, track_id)

    def _prefetch_request(self) -> _SourceRequest | None:
        """The plugin track whose source is being resolved for the early preparation, if any."""
        return next((item for item in self._source_requests.values() if item.prefetch), None)

    def _prefetch_source(
        self,
        session_id: int,
        track: dict[str, Any],
        base_queue: QueueState,
        next_queue: QueueState,
    ) -> None:
        """Resolve the next plugin track off this thread; ``_finish_source_prefetch`` queues it."""
        if self._sources is None or str(track.get("status", "")) != "readable":
            raise RuntimeError("The next track comes from a plugin that cannot open it.")
        self._start_source_resolve(
            _SourceRequest(
                session_id=session_id,
                track_id=str(track.get("id", "")),
                plugin_id=str(track["sourcePluginId"]),
                source_key=str(track["sourceKey"]),
                row=dict(track),
                prefetch=True,
                base_queue=base_queue,
                next_queue=next_queue,
            )
        )

    def _cancel_prefetch(self) -> None:
        """Remove the queued entry from the backend and release its file."""
        for session, item in tuple(self._source_requests.items()):
            if item.prefetch:
                del self._source_requests[session]
        prefetch = self._prefetch
        if prefetch is None:
            return
        self._prefetch = None
        if isinstance(self._backend, GaplessPlayerBackend):
            try:
                self._backend.clear_next()
            except Exception as error:
                _LOGGER.warning("Could not remove the queued track: %s", error)
        self._release_read_lease(prefetch.session_id)

    def _enter_prefetched(self, prefetch: _Prefetch) -> None:
        """Become the entry the backend just switched to, exactly as a track change does."""
        self._prefetch = None
        self._queue = prefetch.next_queue
        entry = self._queue.current
        if entry is None:
            return
        self._pause_requested_session_id = None
        self._expected_pause_state = False
        self._restore_seek = None
        if self._state.current_entry_id != entry.entry_id:
            self._record_history()
        track = self._track_rows.get(entry.track_id, {})
        self._publish_new_track(
            status=PlaybackStatus.PLAYING,
            track_ids=self._queue_track_ids(),
            index=len(self._queue.past),
            track_id=entry.track_id,
            entry_id=entry.entry_id,
            session_id=prefetch.session_id,
            source=entry.source or self._queue.source,
            source_title=entry.source_title or self._queue.source_title,
        )
        self._open_play_event(entry.track_id, dict(track), playing=True)
        self._schedule_session_save()
        _LOGGER.debug(
            "Playback gapless switch session=%s track=%s", prefetch.session_id, entry.track_id
        )

    def _publish_new_track(
        self,
        *,
        status: PlaybackStatus,
        track_ids: tuple[str, ...],
        index: int,
        track_id: str,
        entry_id: str,
        session_id: int,
        source: str,
        source_title: str,
    ) -> None:
        self._publish(
            status=status,
            track_ids=tuple(track_ids),
            current_id=track_id,
            current_entry_id=entry_id,
            current_index=index,
            position_us=0,
            duration_us=_duration_us(self._track_rows.get(track_id, {})),
            seekable=False,
            error_message="",
            session_id=session_id,
            source=source,
            source_title=source_title,
            codec="",
            sample_rate=None,
            channels="",
            seeking=False,
            history=tuple(entry.track_id for entry in self._history.entries),
        )
        self.queueChanged.emit()
        self._pending_seek_us = None

    def _handle_backend_event(self, event: object) -> None:
        if not isinstance(event, BackendEvent):
            return
        _LOGGER.debug(
            "Playback native event session=%s current_session=%s event=%s",
            event.session_id,
            self._state.session_id,
            event.name,
        )
        if event.name == "stopped":
            _LOGGER.debug("Playback stop confirmed session=%s", event.session_id)
            self._release_read_lease(event.session_id)
            if event.session_id == self._state.session_id:
                self._position_timer.stop()
            return
        if event.name == "error":
            self._release_read_lease(event.session_id)
            if event.session_id == self._state.session_id:
                message = str(event.value or "The audio file could not be played.")
                row = self._track_rows.get(self._state.current_id, {})
                if is_non_file_row(row) and self._sources is not None:
                    title = self._sources.plugin_title(str(row["sourcePluginId"]))
                    self._source_failed(
                        f"{title} could not play this track: {message}",
                        skip=True,
                        source_closed=True,
                    )
                else:
                    self._fail(message, source_closed=True)
            return
        if event.session_id != self._state.session_id:
            return
        if event.name == "start-file":
            return
        if event.name == "loaded":
            for previous_session in tuple(self._read_contexts):
                if previous_session != event.session_id:
                    self._release_read_lease(previous_session)
            pause_when_loaded = self.pause_pending
            self._pause_requested_session_id = None
            self._publish(
                status=(PlaybackStatus.PAUSED if pause_when_loaded else PlaybackStatus.PLAYING),
                error_message="",
            )
            self._set_play_clock(not pause_when_loaded)
            self._position_timer.start()
            self._apply_restore_seek()
            self._sync_prefetch()
        elif event.name == "eof":
            self._release_read_lease(event.session_id)
            self._on_eof()
        elif event.name == "pause":
            if self._state.status in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED):
                paused = bool(event.value)
                if self._expected_pause_state is not None and paused != self._expected_pause_state:
                    _LOGGER.debug(
                        "Ignoring stale pause notification session=%s paused=%s expected=%s",
                        event.session_id,
                        paused,
                        self._expected_pause_state,
                    )
                    return
                status = PlaybackStatus.PAUSED if paused else PlaybackStatus.PLAYING
                self._publish(status=status)
                self._set_play_clock(not paused)
        elif event.name == "duration":
            # mpv does not know the length of a stream that is still being written: the length
            # the track has (a source track's ``durationUs``) keeps the seek bar at its size.
            value = event.value if isinstance(event.value, int) else 0
            known = (
                value
                if value > 0
                else _duration_us(self._track_rows.get(self._state.current_id, {}))
            )
            self._publish(duration_us=known)
            self._apply_restore_seek()
        elif event.name == "seekable":
            self._publish(seekable=bool(event.value))
            self._apply_restore_seek()
        elif event.name == "codec":
            self._publish(codec=str(event.value or ""))
        elif event.name == "sample-rate":
            value = event.value if isinstance(event.value, int) else 0
            self._publish(sample_rate=value if value > 0 else None)
        elif event.name == "channels":
            self._publish(channels=str(event.value or ""))

    def _poll_position(self) -> None:
        if self._backend is None or not self._state.current_id:
            return
        if self._state.status not in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED):
            return
        if self._reopen_session_id == self._state.session_id:
            # A seek waits for its seekable source: the bar keeps showing the target.
            return
        try:
            position = self._backend.position_us()
        except Exception as error:
            self._fail(str(error))
            return
        if position is None:
            return
        if self._state.duration_us is not None:
            position = min(position, self._state.duration_us)
        seeking = self._state.seeking
        if self._pending_seek_us is not None:
            if abs(position - self._pending_seek_us) <= 300_000:
                self._pending_seek_us = None
                seeking = False
            elif time.monotonic() - self._pending_seek_started < 2:
                return
            else:
                self._pending_seek_us = None
                seeking = False
        self._publish(position_us=max(0, position), seeking=seeking)
        self._sync_prefetch()
        if (
            self._state.status is PlaybackStatus.PLAYING
            and time.monotonic() - self._last_checkpoint >= 5
        ):
            self._last_checkpoint = time.monotonic()
            self._schedule_session_save()

    def _apply_restore_seek(self) -> None:
        pending = self._restore_seek
        if pending is None or pending[0] != self._state.session_id:
            return
        # A paused restore waits in PAUSED; a start position (plan 147) is applied while it plays.
        if self._state.status not in (PlaybackStatus.PLAYING, PlaybackStatus.PAUSED):
            return
        if not self._state.seekable:
            return
        duration = self._state.duration_us
        if duration is None or self._backend is None:
            return
        target = min(pending[1], duration)
        try:
            self._backend.seek(target)
            self._pending_seek_us = target
            self._pending_seek_started = time.monotonic()
            self._restore_seek = None
            self._publish(position_us=target, seeking=True)
        except Exception as error:
            self._fail(str(error))

    def _on_eof(self) -> None:
        self._end_play_event(completed=True)
        prefetch = self._prefetch
        if prefetch is not None and prefetch.base_queue is self._queue:
            # The backend is already playing the next entry, with no gap.
            self._enter_prefetched(prefetch)
            return
        self._cancel_prefetch()
        if self._queue.repeat == "one":
            self._open_index(self._state.current_index)
        elif self._queue.upcoming:
            self._queue = self._queue.next()
            self._open_queue_current()
        elif self._queue.repeat == "all":
            self._queue = self._queue.repeat_all()
            self._open_queue_current()
        else:
            self._finish()

    def _finish(self, *, stop_backend: bool = False) -> None:
        self._end_play_event(completed=False)
        self._cancel_prefetch()
        self._record_history()
        self._transient_silence = False
        self._position_timer.stop()
        self._publish(
            status=PlaybackStatus.ENDED,
            position_us=self._state.duration_us or self._state.position_us,
            seekable=False,
            seeking=False,
        )
        if stop_backend and self._backend is not None:
            try:
                self._backend.stop()
            except Exception as error:
                self._publish(status=PlaybackStatus.ERROR, error_message=str(error))
        else:
            self._release_read_lease(self._state.session_id)
        self.queueChanged.emit()
        self._schedule_session_save()
        self._trim_track_rows()

    def _fail(self, message: str, *, source_closed: bool = False) -> None:
        self._end_play_event(completed=False)
        self._cancel_prefetch()
        self._transient_silence = False
        self._position_timer.stop()
        self._pending_seek_us = None
        self._restore_seek = None
        self._pause_requested_session_id = None
        self._expected_pause_state = None
        self._publish(
            status=PlaybackStatus.ERROR,
            error_message=message,
            seekable=False,
            seeking=False,
        )
        if source_closed:
            self._release_read_lease(self._state.session_id)
        elif self._backend is not None:
            # Best-effort stop of a native backend that is already failing.
            with suppress(Exception):
                self._backend.stop()
        else:
            self._release_read_lease(self._state.session_id)

    def _publish(self, **changes: Any) -> None:
        previous = self._state
        self._state = replace(previous, **changes)
        if (
            previous.position_us != self._state.position_us
            or previous.seeking != self._state.seeking
        ):
            self.positionChanged.emit()
        if any(key not in {"position_us", "seeking"} for key in changes):
            self.stateChanged.emit()

    def _trim_track_rows(self) -> None:
        retained = set(self._state.track_ids) | {e.track_id for e in self._history.entries}
        if self._state.current_id:
            retained.add(self._state.current_id)
        self._track_rows = {
            track_id: row for track_id, row in self._track_rows.items() if track_id in retained
        }

    def _release_read_lease(self, session_id: int | None = None) -> None:
        if session_id is None:
            sessions = tuple(self._read_contexts)
            contexts = tuple(self._read_contexts.values())
            self._read_contexts.clear()
            released = tuple((key, self._read_track_ids.pop(key, "")) for key in sessions)
        else:
            context = self._read_contexts.pop(session_id, None)
            contexts = (context,) if context is not None else ()
            track_id = self._read_track_ids.pop(session_id, "")
            released = ((session_id, track_id),) if context is not None else ()
        for context in contexts:
            if context is not None:
                context.__exit__(None, None, None)
        for released_session, track_id in released:
            if track_id:
                _LOGGER.debug(
                    "Playback read lease released session=%s track=%s",
                    released_session,
                    track_id,
                )
                self.trackAccessReleased.emit(track_id)


def _system_clock() -> ClockReading:
    return ClockReading(time.monotonic_ns() // 1000, datetime.now(UTC))


def _log_play_log_failure(future: Future[int]) -> None:
    error = future.exception()
    if error is not None:
        _LOGGER.error("Could not append a listening to the play log: %s", error)


def _available(track: dict[str, Any]) -> bool:
    return str(track.get("status", "")) == "readable"


def _duration_us(track: dict[str, Any]) -> int | None:
    value = track.get("durationUs")
    if isinstance(value, int) and value > 0:
        return value
    seconds = track.get("seconds")
    return (
        max(0, int(seconds) * 1_000_000)
        if isinstance(seconds, (int, float)) and seconds > 0
        else None
    )
