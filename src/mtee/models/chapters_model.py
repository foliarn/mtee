"""The tracklists of the library tracks, as the track lists and the fullscreen player read them.

``ChaptersModel`` answers the QML from a cache. A question about a track that is not cached yet
is queued, and the queue is read in one batch on a thread of the pool, never on the graphical
thread (plan 147). The results come back through a queued signal, so the cache is only touched on
the graphical thread. With no plugin that provides tracklists, every answer is empty and no work
starts.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Property, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot

from mtee.plugins.api import Chapter
from mtee.plugins.chapters_registry import TrackChaptersRegistry

__all__ = ["ChaptersModel", "format_chapter_time"]

_LOGGER = logging.getLogger(__name__)


def format_chapter_time(seconds: float) -> str:
    """Return ``h:mm:ss`` from an hour on, ``m:ss`` before (the seconds are rounded down)."""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def chapter_row(chapter: Chapter) -> dict[str, Any]:
    """Return the dictionary the QML reads for one entry of a tracklist."""
    start = float(chapter.start_seconds)
    return {
        "start": start,
        "title": str(chapter.title),
        "artist": str(chapter.artist),
        "trackId": str(chapter.track_id),
        "time": format_chapter_time(start),
        "ref": str(chapter.ref),
    }


class _Bridge(QObject):
    """Carries the results of the background reads back to the graphical thread."""

    # generation, the track identifiers read, the ones that have a tracklist
    hasResolved = Signal(int, object, object)
    # generation, the track identifier, its entries as dictionaries
    loadResolved = Signal(int, str, object)


class _HasRead(QRunnable):
    def __init__(
        self,
        generation: int,
        track_ids: list[str],
        registry: TrackChaptersRegistry,
        bridge: _Bridge,
    ) -> None:
        super().__init__()
        self._generation = generation
        self._track_ids = track_ids
        self._registry = registry
        self._bridge = bridge

    def run(self) -> None:
        try:
            found = self._registry.with_chapters(self._track_ids)
        except Exception:
            _LOGGER.exception("Reading which tracks have a tracklist failed.")
            found = frozenset()
        self._bridge.hasResolved.emit(self._generation, self._track_ids, found)


class _LoadRead(QRunnable):
    def __init__(
        self,
        generation: int,
        track_id: str,
        registry: TrackChaptersRegistry,
        bridge: _Bridge,
    ) -> None:
        super().__init__()
        self._generation = generation
        self._track_id = track_id
        self._registry = registry
        self._bridge = bridge

    def run(self) -> None:
        try:
            rows = [chapter_row(item) for item in self._registry.chapters(self._track_id)]
        except Exception:
            _LOGGER.exception("Reading the tracklist of %s failed.", self._track_id)
            rows = []
        self._bridge.loadResolved.emit(self._generation, self._track_id, rows)


class ChaptersModel(QObject):
    """The tracklists of the tracks for the QML: ``has``, ``load``, ``entries``, ``currentIndex``.

    ``loaded(trackId, entries)`` is emitted when ``load`` has its entries. ``revision`` changes
    each time an answer of ``has`` or ``load`` is stored, so a binding that reads it asks again.
    ``invalidate`` drops every answer; the core calls it when a library scan completes.
    """

    changed = Signal()
    loaded = Signal(str, list)
    # Every answer was dropped: an open tracklist asks for its entries again.
    invalidated = Signal()

    def __init__(self, registry: TrackChaptersRegistry, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._registry = registry
        self._bridge = _Bridge(self)
        self._bridge.hasResolved.connect(self._on_has_resolved, Qt.ConnectionType.QueuedConnection)
        self._bridge.loadResolved.connect(
            self._on_load_resolved, Qt.ConnectionType.QueuedConnection
        )
        # Bumped by invalidate(): a read started before it is dropped when it comes back.
        self._generation = 0
        self._revision = 0
        self._has: dict[str, bool] = {}
        self._entries: dict[str, list[dict[str, Any]]] = {}
        self._wanted_has: set[str] = set()
        self._wanted_load: deque[str] = deque()
        self._loading: set[str] = set()
        self._busy = False
        self._pump_scheduled = False

    @Property(int, notify=changed)
    def revision(self) -> int:
        return self._revision

    @Property(bool)
    def provided(self) -> bool:
        """Whether a running plugin provides tracklists."""
        return self._registry.provided

    @Slot(str, result=bool)
    def has(self, track_id: str) -> bool:
        """Whether the track has a tracklist; a question not answered yet gives False and queues."""
        if not track_id or not self._registry.provided:
            return False
        if track_id in self._has:
            return self._has[track_id]
        self._wanted_has.add(track_id)
        self._schedule()
        return False

    @Slot(str)
    def load(self, track_id: str) -> None:
        """Fetch the entries of the track; ``loaded`` is emitted when they are there."""
        if not track_id or not self._registry.provided:
            return
        if track_id in self._entries:
            self.loaded.emit(track_id, self._entries[track_id])
            return
        if track_id in self._loading:
            return
        self._loading.add(track_id)
        self._wanted_load.append(track_id)
        self._schedule()

    @Slot(str, result=list)
    def entries(self, track_id: str) -> list[dict[str, Any]]:
        """The entries of a track already loaded (empty until ``loaded`` says otherwise)."""
        return list(self._entries.get(track_id, []))

    @Slot(list, float, result=int)
    def currentIndex(self, chapter_list: Sequence[Any], position_seconds: float) -> int:
        """The index of the last entry that starts at or before the position; -1 when none."""
        best = -1
        best_start = -math.inf
        for index, chapter in enumerate(chapter_list):
            start = chapter.get("start") if isinstance(chapter, dict) else None
            if not isinstance(start, (int, float)) or isinstance(start, bool):
                continue
            if start <= position_seconds and start >= best_start:
                best, best_start = index, float(start)
        return best

    @Slot()
    def invalidate(self) -> None:
        """Drop every answer, for example when the library was scanned again."""
        self._generation += 1
        self._has.clear()
        self._entries.clear()
        self._wanted_has.clear()
        self._wanted_load.clear()
        self._loading.clear()
        self._revision += 1
        self.changed.emit()
        self.invalidated.emit()

    def _schedule(self) -> None:
        """Read the queue soon, so the questions asked in one turn of the event loop batch up."""
        if not self._pump_scheduled:
            self._pump_scheduled = True
            QTimer.singleShot(0, self._pump)

    def _pump(self) -> None:
        self._pump_scheduled = False
        if self._busy:
            return
        pool = QThreadPool.globalInstance()
        if self._wanted_has:
            track_ids = sorted(self._wanted_has)
            self._wanted_has.clear()
            self._busy = True
            pool.start(_HasRead(self._generation, track_ids, self._registry, self._bridge))
        elif self._wanted_load:
            track_id = self._wanted_load.popleft()
            self._busy = True
            pool.start(_LoadRead(self._generation, track_id, self._registry, self._bridge))

    def _after_read(self) -> None:
        self._busy = False
        if self._wanted_has or self._wanted_load:
            self._schedule()

    @Slot(int, object, object)
    def _on_has_resolved(self, generation: int, track_ids: object, found: object) -> None:
        if generation == self._generation and isinstance(track_ids, list):
            named = found if isinstance(found, frozenset) else frozenset()
            for track_id in track_ids:
                self._has[track_id] = track_id in named
            self._revision += 1
            self.changed.emit()
        self._after_read()

    @Slot(int, str, object)
    def _on_load_resolved(self, generation: int, track_id: str, rows: object) -> None:
        if generation == self._generation:
            entries = rows if isinstance(rows, list) else []
            self._loading.discard(track_id)
            self._entries[track_id] = entries
            self._has[track_id] = bool(entries)
            self.loaded.emit(track_id, entries)
            self._revision += 1
            self.changed.emit()
        self._after_read()
