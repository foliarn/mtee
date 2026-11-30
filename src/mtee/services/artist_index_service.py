"""Core artist index: built off the graphical thread, shared by the Artists view and the tag editor.

The service keeps the last finished index and the user's overrides. ``refresh`` asks for a
new index; a request made while one is being built marks it stale, so one more build runs
when it ends. Only the graphical thread reads or changes this object. The tag editor uses it
as its ``ArtistCreditRules``: it splits typed credits with the same rules and records the
"One artist" / "Several artists" answers in the same store.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from mtee.domain.artist_index import (
    MODE_ONE_ARTIST,
    MODE_SPLIT,
    ArtistEntry,
    ArtistIndex,
    CreditRules,
    album_track_order,
    build_artist_index,
    has_separator,
)
from mtee.domain.artist_rename import rename_in_credit
from mtee.domain.artists import clean_name, normalize_key
from mtee.domain.job_summaries import fixed
from mtee.models.statistics_model import artist_play_counts
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.play_log_repository import ALL_TIME, PlayLogRepository
from mtee.services.jobs import JobContext, JobService

__all__ = ["COVER_LIMIT", "ArtistIndexService"]

# The covers of an artist without a picture: the first distinct track covers, in album order.
COVER_LIMIT = 4
# A scan reports many library changes in a row; the refreshes that arrive within this time of a
# build request are folded into one more build.
REFRESH_SETTLE_MS = 400


class ArtistIndexService(QObject):
    """Owns the artist index of the library, the credit overrides, and the plays and covers.

    The play counts (all-time counted plays of each artist, split with the index rules) and the
    covers (the first ``COVER_LIMIT`` track covers of each artist) are read by background jobs:
    after each finished index build, and when ``refresh_plays`` is called after a listening.
    ``extrasChanged`` is emitted when either result reaches the graphical thread.
    """

    indexChanged = Signal()  # noqa: N815 - Qt signal name, read from QML
    extrasChanged = Signal()  # noqa: N815 - Qt signal name, read from QML
    _built = Signal(object, int)
    _playsRead = Signal(object, int)  # noqa: N815 - emitted from a job thread, read here
    _coversRead = Signal(object, object)  # noqa: N815 - emitted from a job thread, read here

    def __init__(
        self,
        library: LibraryRepository,
        overrides: CreditOverrideRepository,
        jobs: JobService,
        parent: QObject | None = None,
        *,
        play_log: PlayLogRepository | None = None,
    ) -> None:
        super().__init__(parent)
        self._library = library
        self._store = overrides
        self._jobs = jobs
        self._play_log = play_log
        self._index = ArtistIndex()
        self._overrides: dict[str, tuple[str, str]] = overrides.modes()
        self._generation = 0
        self._running = False
        self._submitting = False
        self._last_error = ""
        self._play_counts: dict[str, int] = {}
        self._plays_generation = 0
        self._covers: dict[str, list[str]] = {}
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(REFRESH_SETTLE_MS)
        self._settle.timeout.connect(self._on_settled)
        self._refresh_waiting = False
        self._built.connect(self._on_built)
        self._playsRead.connect(self._on_plays_read)
        self._coversRead.connect(self._on_covers_read)

    # ------------------------------------------------------------------ index

    @property
    def index(self) -> ArtistIndex:
        return self._index

    @property
    def last_error(self) -> str:
        """The message of the last failed build; empty after a successful one."""
        return self._last_error

    def artists(self) -> list[ArtistEntry]:
        return list(self._index.artists)

    def tracks_of(self, key: str) -> list[str]:
        return list(self._index.tracks_by_artist.get(key, ()))

    def refresh(self) -> None:
        """Ask for an index that matches the library and the overrides as they are now."""
        # Submitting a build emits the job service's jobSubmitted, which the conversion queue
        # reports as a library change. Our own submission is not one: counting it would start
        # another build, forever.
        if self._submitting:
            return
        if self._settle.isActive():
            self._refresh_waiting = True
            return
        self._settle.start()
        self._request_build()

    def _on_settled(self) -> None:
        if self._refresh_waiting:
            self._refresh_waiting = False
            self._settle.start()
            self._request_build()

    def _request_build(self) -> None:
        self._generation += 1
        if not self._running:
            self._start()

    def _start(self) -> None:
        generation = self._generation
        self._running = True

        def build(_context: JobContext) -> None:
            try:
                index = build_artist_index(self._library.artist_credit_rows(), self._store.modes())
            except Exception as error:
                self._built.emit(str(error) or type(error).__name__, generation)
                return
            self._built.emit(index, generation)

        self._submitting = True
        try:
            self._jobs.submit(
                build,
                label="Index artists",
                visible=False,
                summary=fixed("Artists indexed"),
            )
        except RuntimeError:
            self._running = False  # the application is shutting down
        finally:
            self._submitting = False

    def _on_built(self, result: object, generation: int) -> None:
        self._running = False
        if generation != self._generation:
            self._start()
            return
        if isinstance(result, ArtistIndex):
            self._index = result
            self._last_error = ""
            self.indexChanged.emit()
            # The split rules may have changed, and the covers follow the tracks: read both again.
            self.refresh_plays()
            self._start_covers(result)
        else:
            self._last_error = str(result)

    # ------------------------------------------------------------------ plays and covers

    def play_counts(self) -> dict[str, int]:
        """All-time counted plays of each artist key (see ``artist_play_counts``); a copy."""
        return dict(self._play_counts)

    def covers(self) -> dict[str, list[str]]:
        """The track covers (``image://`` URLs, at most ``COVER_LIMIT``) of each artist key.

        Empty until the covers of the current index are read.
        """
        return {key: list(urls) for key, urls in self._covers.items()}

    def refresh_plays(self) -> None:
        """Count the plays of each artist again, in a background job.

        Called after a finished index build and after each stored listening. The newest request
        wins: a result of an older request is dropped when it arrives.
        """
        if self._play_log is None or not self._jobs.accepting:
            return
        self._plays_generation += 1
        generation = self._plays_generation
        rules = self.rules()
        play_log = self._play_log

        def count(_context: JobContext) -> None:
            counts = artist_play_counts(play_log.artist_texts(ALL_TIME), rules)
            self._playsRead.emit(counts, generation)

        self._submit_read(count, "Count artist plays", "Artist plays counted")

    def _on_plays_read(self, counts: object, generation: int) -> None:
        if generation != self._plays_generation or not isinstance(counts, dict):
            return
        self._play_counts = counts
        self.extrasChanged.emit()

    def _start_covers(self, index: ArtistIndex) -> None:
        """Read the covers of ``index`` in a background job: the first tracks in album order.

        The result is kept only if ``index`` is still the current one when it arrives.
        """
        track_ids = sorted({track for ids in index.tracks_by_artist.values() for track in ids})
        library = self._library

        def read(_context: JobContext) -> None:
            rows = {str(row["id"]): row for row in library.cover_sort_rows(track_ids)}
            covers: dict[str, list[str]] = {}
            for key, ids in index.tracks_by_artist.items():
                ordered = sorted(
                    (rows[track] for track in ids if track in rows), key=album_track_order
                )
                urls: list[str] = []
                for row in ordered:
                    url = str(row.get("coverUrl", ""))
                    if url and url not in urls:
                        urls.append(url)
                        if len(urls) == COVER_LIMIT:
                            break
                covers[key] = urls
            self._coversRead.emit(index, covers)

        self._submit_read(read, "Read artist covers", "Artist covers read")

    def _submit_read(self, task: Any, label: str, summary: str) -> None:
        """Submit a read of the index, its plays or its covers, as a hidden job.

        Like the build, the submission is not a library change: a ``jobSubmitted`` listener that
        refreshes the index must not start a new build because of it (see ``refresh``).
        """
        self._submitting = True
        try:
            self._jobs.submit(task, label=label, visible=False, summary=fixed(summary))
        except RuntimeError:
            pass  # the application is shutting down
        finally:
            self._submitting = False

    def _on_covers_read(self, index: object, covers: object) -> None:
        if index is not self._index or not isinstance(covers, dict):
            return
        self._covers = covers
        self.extrasChanged.emit()

    # ------------------------------------------------------------------ overrides

    def rules(self) -> CreditRules:
        """The splitting rules as they are now: the solo names of the index and the choices."""
        one_names = tuple(
            text for text, mode in self._overrides.values() if mode == MODE_ONE_ARTIST
        )
        split_keys = frozenset(
            key for key, (_text, mode) in self._overrides.items() if mode == MODE_SPLIT
        )
        return CreditRules(self._index.solo_keys, one_names, split_keys)

    def overrides(self) -> list[dict[str, str]]:
        """Every choice made by the user, as ``{"key", "text", "mode"}``, sorted by text."""
        return sorted(
            (
                {"key": key, "text": text, "mode": mode}
                for key, (text, mode) in self._overrides.items()
            ),
            key=lambda item: item["text"].casefold(),
        )

    def remove_override(self, credit_key: str) -> bool:
        """Forget a choice; the next index build cuts that credit by the default rules."""
        key = normalize_key(credit_key)
        removed = self._store.remove(key)
        self._overrides.pop(key, None)
        if removed:
            self.refresh()
        return removed

    def record_credit_choice(self, text: str, *, one_artist: bool) -> None:
        """Keep a credit whole ("This is one artist") or always cut it."""
        self._record([text], one_artist=one_artist)

    def _record(self, texts: list[str], *, one_artist: bool) -> int:
        mode = MODE_ONE_ARTIST if one_artist else MODE_SPLIT
        written = 0
        for text in texts:
            cleaned = clean_name(text)
            if not cleaned:
                continue
            self._store.set_mode(cleaned, mode)
            self._overrides[normalize_key(cleaned)] = (cleaned, mode)
            written += 1
        if written:
            self.refresh()
        return written

    def rename_credit_overrides(self, old_key: str, new_name: str) -> dict[str, Any]:
        """Rewrite the choices whose credit text names the artist ``old_key``.

        Returns the choices as they were before, for every key touched (``None`` for a key that
        had no choice), so ``restore_credit_overrides`` can put them back on undo.
        """
        rules = self.rules()
        changes: list[tuple[str, str, str, str]] = []
        for key, (text, mode) in list(self._overrides.items()):
            renamed = rename_in_credit(text, old_key, new_name, rules)
            if renamed != text:
                changes.append((key, renamed, mode, normalize_key(renamed)))
        before: dict[str, Any] = {}
        for key, _renamed, _mode, new_key in changes:
            before.setdefault(key, self._overrides.get(key))
            before.setdefault(new_key, self._overrides.get(new_key))
        for key, renamed, mode, new_key in changes:
            self._store.remove(key)
            self._store.set_mode(renamed, mode)
            self._overrides.pop(key, None)
            self._overrides[new_key] = (renamed, mode)
        if changes:
            self.refresh()
        return before

    def restore_credit_overrides(self, before: dict[str, Any]) -> None:
        """Put back the choices of a snapshot taken by ``rename_credit_overrides``."""
        for key, value in before.items():
            self._store.remove(key)
            self._overrides.pop(key, None)
            if value is not None:
                text, mode = value
                self._store.set_mode(text, mode)
                self._overrides[key] = (text, mode)
        if before:
            self.refresh()

    # ------------------------------------------------------------------ ArtistCreditRules

    def split(self, text: str) -> list[str]:
        """The artists a typed or tagged credit gives under the rules and the overrides."""
        return self.rules().split(text)

    def needs_choice(self, text: str) -> bool:
        """Whether a typed credit holds a separator that the user has not answered yet."""
        cleaned = clean_name(text)
        return has_separator(cleaned) and normalize_key(cleaned) not in self._overrides

    def suggestions(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Known artists whose name contains ``query``, as ``{"id", "name"}``."""
        needle = normalize_key(query)
        if not needle:
            return []
        found = [
            {"id": artist.key, "name": artist.name}
            for artist in self._index.artists
            if needle in artist.key
        ]
        return found[:limit]
