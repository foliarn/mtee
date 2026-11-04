"""Qt models of the core Artists view: the artist list and the tracks of one artist.

Both read the ``ArtistIndexService``. The list is rebuilt on the graphical thread from the
finished index only; the tracks of an artist are read by a background job.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QByteArray,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
    Signal,
    Slot,
)

from mtee.domain.artist_index import (
    ARTIST_SORT_KEYS,
    DEFAULT_ARTIST_SORT,
    album_track_order,
)
from mtee.domain.job_summaries import fixed
from mtee.models.track_list_model import TrackListModel
from mtee.persistence.library_repository import LibraryRepository
from mtee.services.artist_index_service import ArtistIndexService
from mtee.services.artist_profile_service import ArtistProfileService
from mtee.services.jobs import JobContext, JobService

__all__ = ["ArtistListModel", "ArtistPageModel"]

_DATA_ROLE = int(Qt.ItemDataRole.UserRole) + 1
_ROOT_INDEX = QModelIndex()


class ArtistListModel(QAbstractListModel):
    """The artists of the library, filtered by a search text and by likes, one row per artist.

    A row is ``{"key", "name", "trackCount", "liked", "plays", "imageUrl", "covers"}``. ``key``
    is the stable identity used to open the artist page. ``plays`` is the all-time counted plays
    and ``covers`` the first track covers, both pushed by the owner with ``set_play_counts`` and
    ``set_covers``; ``liked`` and ``imageUrl`` come from the artist profiles. The order is one of
    ``ARTIST_SORT_KEYS``; the owner saves the choice when ``sortChanged`` is emitted.
    """

    countChanged = Signal()
    filterChanged = Signal()
    sortChanged = Signal()
    likedOnlyChanged = Signal()

    def __init__(
        self,
        service: ArtistIndexService,
        parent: QObject | None = None,
        sort_mode: str = DEFAULT_ARTIST_SORT,
        *,
        profiles: ArtistProfileService | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._profiles = profiles
        self._filter = ""
        self._liked_only = False
        self._sort = sort_mode if sort_mode in ARTIST_SORT_KEYS else DEFAULT_ARTIST_SORT
        self._rows: list[dict[str, Any]] = []
        self._play_counts: dict[str, int] = {}
        self._covers: dict[str, list[str]] = {}
        self._liked: set[str] = set()
        self._images: dict[str, str] = {}
        if profiles is not None:
            profiles.profilesChanged.connect(self._on_profiles_changed)
        self._load_profiles()
        service.indexChanged.connect(self._reload)
        self._reload()

    def set_play_counts(self, counts: dict[str, int]) -> None:
        """Take the all-time counted plays of each artist key (see ``artist_play_counts``)."""
        self._play_counts = dict(counts)
        self._reload()

    def set_covers(self, covers: dict[str, list[str]]) -> None:
        """Take the track covers of each artist key (at most four URLs each)."""
        self._covers = {key: list(urls) for key, urls in covers.items()}
        self._reload()

    def _on_profiles_changed(self) -> None:
        self._load_profiles()
        self._reload()

    def _load_profiles(self) -> None:
        """Read the liked artists and the image URLs of the profiles (not per row)."""
        self._liked = set()
        self._images = {}
        if self._profiles is None:
            return
        for key, profile in self._profiles.profiles().items():
            if profile.liked:
                self._liked.add(key)
            if profile.image_file:
                url = self._profiles.image_url(key)
                if url:
                    self._images[key] = url

    def roleNames(self) -> dict[int, QByteArray]:
        return {_DATA_ROLE: QByteArray(b"modelData")}

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        return (
            self._rows[index.row()]
            if role in (_DATA_ROLE, int(Qt.ItemDataRole.DisplayRole))
            else None
        )

    @Property(int, notify=countChanged)
    def count(self) -> int:
        """Artists shown with the current filter."""
        return len(self._rows)

    @Property(int, notify=countChanged)
    def totalCount(self) -> int:
        """Every artist of the library, whatever the filter."""
        return len(self._service.index.artists)

    @Property(str, notify=filterChanged)
    def filterText(self) -> str:
        return self._filter

    @Slot(str)
    def setFilterText(self, text: str) -> None:
        self._filter = " ".join(str(text).split())
        self.filterChanged.emit()
        self._reload()

    @Property(str, notify=sortChanged)
    def sortMode(self) -> str:
        """The order of the list: name, nameDesc, mostTracks or fewestTracks."""
        return self._sort

    @Slot(str)
    def setSortMode(self, key: str) -> None:
        """Choose the order; an unknown key is ignored."""
        if key not in ARTIST_SORT_KEYS or key == self._sort:
            return
        self._sort = key
        self.sortChanged.emit()
        self._reload()

    @Property(bool, notify=likedOnlyChanged)
    def likedOnly(self) -> bool:
        """Whether the list shows the liked artists only; the count follows, as for the search."""
        return self._liked_only

    @Slot(bool)
    def setLikedOnly(self, liked_only: bool) -> None:
        if bool(liked_only) == self._liked_only:
            return
        self._liked_only = bool(liked_only)
        self.likedOnlyChanged.emit()
        self._reload()

    @Slot(str)
    def toggleLike(self, key: str) -> None:
        """Like or unlike an artist; the profile service announces the change to this list."""
        if self._profiles is not None:
            self._profiles.toggle_liked(str(key))

    @Slot(str, result=int)
    def rowForKey(self, key: str) -> int:
        for row, item in enumerate(self._rows):
            if item["key"] == key:
                return row
        return -1

    def _reload(self) -> None:
        needle = self._filter.casefold()
        rows: list[dict[str, Any]] = []
        for artist in self._service.artists():
            if needle and needle not in artist.name.casefold():
                continue
            liked = artist.key in self._liked
            if self._liked_only and not liked:
                continue
            rows.append(
                {
                    "key": artist.key,
                    "name": artist.name,
                    "trackCount": artist.track_count,
                    "liked": liked,
                    "plays": self._play_counts.get(artist.key, 0),
                    "imageUrl": self._images.get(artist.key, ""),
                    "covers": list(self._covers.get(artist.key, [])),
                }
            )
        rows = _sorted_rows(rows, self._sort)
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()
        self.countChanged.emit()


def _sorted_rows(rows: list[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    """The rows in the order of ``mode``; names are compared without case, ties by key.

    The count sorts (tracks, plays) keep the A-Z order of equal counts.
    """
    by_name = sorted(rows, key=lambda row: (str(row["name"]).casefold(), str(row["key"])))
    if mode == "nameDesc":
        return list(reversed(by_name))
    if mode == "mostTracks":
        return sorted(by_name, key=lambda row: -int(row["trackCount"]))
    if mode == "fewestTracks":
        return sorted(by_name, key=lambda row: int(row["trackCount"]))
    if mode == "mostPlayed":
        return sorted(by_name, key=lambda row: -int(row["plays"]))
    if mode == "fewestPlayed":
        return sorted(by_name, key=lambda row: int(row["plays"]))
    return by_name


class ArtistPageModel(QObject):
    """The page of one artist: its tracks, name and track count."""

    changed = Signal()
    _loaded = Signal(object, int)

    def __init__(
        self,
        service: ArtistIndexService,
        library: LibraryRepository,
        jobs: JobService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._library = library
        self._jobs = jobs
        self._tracks = TrackListModel(self)
        self._key = ""
        self._generation = 0
        self._loaded.connect(self._on_loaded)
        service.indexChanged.connect(self._on_index_changed)

    @Property(QObject, constant=True)
    def tracks(self) -> QObject:
        return self._tracks

    @Property(str, notify=changed)
    def artistKey(self) -> str:
        return self._key

    @Property(str, notify=changed)
    def name(self) -> str:
        entry = self._service.index.entry(self._key) if self._key else None
        return entry.name if entry is not None else ""

    @Property(int, notify=changed)
    def trackCount(self) -> int:
        entry = self._service.index.entry(self._key) if self._key else None
        return entry.track_count if entry is not None else 0

    @Slot(str)
    def open(self, key: str) -> None:
        """Show the page of the artist ``key``; an unknown key clears the page."""
        self._key = key if self._service.index.entry(key) is not None else ""
        self._reload()
        self.changed.emit()

    @Slot()
    def close(self) -> None:
        self._key = ""
        self._generation += 1
        self._tracks.replace([])
        self.changed.emit()

    def _reload(self) -> None:
        self._generation += 1
        generation = self._generation
        identifiers = self._service.tracks_of(self._key) if self._key else []
        if not identifiers:
            self._tracks.replace([])
            return

        def load(_context: JobContext) -> None:
            rows = self._library.tracks_by_ids(identifiers)
            rows.sort(key=album_track_order)
            self._loaded.emit(rows, generation)

        with suppress(RuntimeError):
            self._jobs.submit(
                load,
                label="Load artist tracks",
                visible=False,
                summary=fixed("Artist tracks loaded"),
            )

    def _on_loaded(self, rows: object, generation: int) -> None:
        if generation == self._generation and isinstance(rows, list):
            self._tracks.replace(rows)

    def _on_index_changed(self) -> None:
        if self._key and self._service.index.entry(self._key) is None:
            self._key = ""
        self._reload()
        self.changed.emit()
