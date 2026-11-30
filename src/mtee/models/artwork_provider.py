"""Lazy asynchronous thumbnail provider with a bounded per-session LRU cache."""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickAsyncImageProvider, QQuickImageResponse, QQuickTextureFactory

from mtee.domain.tracks import SourceRevision
from mtee.persistence.library_repository import LibraryRepository
from mtee.services.artwork_service import ArtworkService, placeholder_image

__all__ = ["ARTWORK_CACHE_LIMIT", "ARTWORK_PROVIDER_ID", "ARTWORK_WORKERS", "ArtworkProvider"]

_LOGGER = logging.getLogger(__name__)

ARTWORK_PROVIDER_ID = "artwork"
ARTWORK_CACHE_LIMIT = 128 * 1024 * 1024
# Requests decoded at once from the files of this computer.
ARTWORK_WORKERS = 4
# Covers a plugin gives (each one may wait on the network), on threads of their own, so a slow
# server never holds up the covers of local files.
PLUGIN_COVER_WORKERS = 4


class _ImageResponse(QQuickImageResponse):
    """The answer to one request: the texture once a worker has it, or nothing if cancelled."""

    def __init__(self) -> None:
        super().__init__()
        self._texture: QQuickTextureFactory | None = None
        self._lock = threading.Lock()
        self._cancelled = False
        self._future: Future[None] | None = None
        # Set once the request is answered or dropped: tests wait on it, Qt does not.
        self.settled = threading.Event()

    def attach(self, future: Future[None]) -> None:
        """Keep the queued work, so that a cancel can take it off the queue."""
        with self._lock:
            self._future = future
            cancelled = self._cancelled
        if cancelled:
            future.cancel()

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def deliver(self, texture: QQuickTextureFactory | None) -> None:
        with self._lock:
            if self._cancelled:
                self.settled.set()
                return
            self._texture = texture
        self.settled.set()
        self.finished.emit()

    def drop(self) -> None:
        self.settled.set()

    def textureFactory(self) -> QQuickTextureFactory:
        """The texture; None (a null factory) when the request was cancelled or never answered."""
        with self._lock:
            return self._texture  # type: ignore[return-value]

    def cancel(self) -> None:
        """Qt calls this when the item asking for the image is gone: the queued work is skipped."""
        with self._lock:
            self._cancelled = True
            future = self._future
        if future is not None:
            future.cancel()
        self.settled.set()


class ArtworkProvider(QQuickAsyncImageProvider):
    """Decode and resize artwork on worker threads, never in QML.

    Qt asks for an image with ``requestImageResponse``, on the graphical thread. The request goes
    to a first-in first-out queue served by ``ARTWORK_WORKERS`` threads, so the rows that Qt asks
    for first (the top of a list) are served first. A request whose item went away (scrolled out
    of a list) is cancelled: if it is still queued it is never decoded.
    """

    def __init__(
        self,
        library: LibraryRepository,
        artwork: ArtworkService | None = None,
        *,
        cache_limit: int = ARTWORK_CACHE_LIMIT,
        source_cover: Callable[[str, str], bytes | None] | None = None,
        workers: int = ARTWORK_WORKERS,
    ) -> None:
        super().__init__()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, workers), thread_name_prefix="artwork"
        )
        self._plugin_executor = ThreadPoolExecutor(
            max_workers=PLUGIN_COVER_WORKERS, thread_name_prefix="artwork-plugin"
        )
        self._library = library
        # The cover of a track a plugin provides without a file: (plugin id, key) -> image bytes.
        self._source_cover = source_cover
        self._artwork = artwork or ArtworkService()
        self._cache_limit = max(0, cache_limit)
        self._cache: OrderedDict[tuple[str, int, int], QImage] = OrderedDict()
        self._cache_bytes = 0
        self._lock = threading.RLock()
        # Qt answers the requests on its own threads. A library read holds this lock, and close()
        # takes it, so that the database is never closed under a read in progress.
        self._source_lock = threading.Lock()
        self._closed = False

    def close(self) -> None:
        """Stop reading the library: a read in progress ends, later requests get a placeholder.

        The application calls this before it closes the database.
        """
        with self._source_lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._plugin_executor.shutdown(wait=False, cancel_futures=True)

    def requestImageResponse(self, image_id: str, requested_size: QSize) -> QQuickImageResponse:
        """Queue the request; a worker answers it through the response (see ``_ImageResponse``)."""
        response = _ImageResponse()
        try:
            future = self._executor.submit(self._answer, response, image_id, requested_size)
        except RuntimeError:
            # Closed: the application is shutting down. The placeholder is answered at once.
            response.deliver(self._placeholder_texture(image_id))
            return response
        response.attach(future)
        return response

    def _answer(
        self,
        response: _ImageResponse,
        image_id: str,
        requested_size: QSize,
        *,
        on_plugin_pool: bool = False,
    ) -> None:
        if response.is_cancelled():
            response.drop()
            return
        if not on_plugin_pool and self._is_plugin_track(image_id):
            # The plugin's cover may wait on the network: it moves to the plugin pool, in order.
            try:
                self._plugin_executor.submit(
                    self._answer, response, image_id, requested_size, on_plugin_pool=True
                )
            except RuntimeError:
                response.deliver(self._placeholder_texture(image_id))
            return
        try:
            image = self.requestImage(image_id, QSize(), requested_size)
            texture = QQuickTextureFactory.textureFactoryForImage(image)
        except Exception:
            _LOGGER.debug("The artwork request %s failed", image_id, exc_info=True)
            texture = self._placeholder_texture(image_id)
        response.deliver(texture)

    def _is_plugin_track(self, image_id: str) -> bool:
        """Whether the request is for a track a plugin provides without a file (cheap read)."""
        if self._source_cover is None:
            return False
        track_id = image_id.split("/", 1)[0]
        with self._source_lock:
            if self._closed:
                return False
            if self._library.artwork_source(track_id) is not None:
                return False
            return self._library.source_origin(track_id) is not None

    def _placeholder_texture(self, image_id: str) -> QQuickTextureFactory:
        return QQuickTextureFactory.textureFactoryForImage(placeholder_image(image_id, 64))

    def requestImage(self, image_id: str, size: QSize, requested_size: QSize) -> QImage:
        """Return ``track-id/generation/size`` after checking the source revision."""
        try:
            parts = image_id.split("/")
            if len(parts) not in {2, 3}:
                raise ValueError("invalid artwork request")
            track_id, generation_text = parts[:2]
            generation = int(generation_text)
            target_size = min(1024, max(1, int(parts[2]))) if len(parts) == 3 else 1024
            if requested_size.isValid():
                target_size = min(target_size, max(requested_size.width(), requested_size.height()))
        except (ValueError, TypeError):
            image = placeholder_image(image_id, 64)
            size.setWidth(image.width())
            size.setHeight(image.height())
            return image
        key = (track_id, generation, target_size)
        self._invalidate_old_revisions(track_id, generation)
        origin = None
        with self._source_lock:
            closed = self._closed
            source = None if closed else self._library.artwork_source(track_id)
            if source is None and not closed and self._source_cover is not None:
                origin = self._library.source_origin(track_id)
        if origin is not None:
            return self._plugin_cover(track_id, origin, key, target_size, size)
        try:
            observed = SourceRevision.observe(source[0]) if source is not None else None
        except OSError:
            observed = None
        cacheable = False
        if (
            source is None
            or source[1].generation != generation
            or observed is None
            or not source[1].matches(observed)
        ):
            image = placeholder_image(track_id, target_size)
        else:
            with self._lock:
                cached = self._cache.get(key)
                if cached is not None:
                    self._cache.move_to_end(key)
                    size.setWidth(cached.width())
                    size.setHeight(cached.height())
                    return cached
            try:
                image = self._artwork.thumbnail(source[0], target_size)
                final_revision = SourceRevision.observe(source[0])
                if not source[1].matches(final_revision):
                    image = placeholder_image(track_id, target_size)
                else:
                    cacheable = True
            except Exception:
                # Can fire per thumbnail: debug level keeps the log readable.
                _LOGGER.debug(
                    "Could not decode the artwork of track %s (%s)",
                    track_id,
                    source[0],
                    exc_info=True,
                )
                image = placeholder_image(track_id, target_size)
        size.setWidth(image.width())
        size.setHeight(image.height())
        if source is not None and cacheable:
            self._store(key, image)
        return image

    def _plugin_cover(
        self,
        track_id: str,
        origin: tuple[str, str],
        key: tuple[str, int, int],
        target_size: int,
        size: QSize,
    ) -> QImage:
        """Return the cover a plugin gives for its track, or a placeholder (not cached)."""
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                size.setWidth(cached.width())
                size.setHeight(cached.height())
                return cached
        data = None
        if self._source_cover is not None:
            try:
                data = self._source_cover(*origin)
            except Exception:
                _LOGGER.debug("The plugin could not give the cover of %s", track_id, exc_info=True)
        image = self._artwork.thumbnail_from_bytes(data, target_size, track_id)
        size.setWidth(image.width())
        size.setHeight(image.height())
        if data:
            self._store(key, image)
        return image

    def _invalidate_old_revisions(self, track_id: str, generation: int) -> None:
        with self._lock:
            stale = [key for key in self._cache if key[0] == track_id and key[1] != generation]
            for key in stale:
                removed = self._cache.pop(key)
                self._cache_bytes -= removed.sizeInBytes()

    def _store(self, key: tuple[str, int, int], image: QImage) -> None:
        cost = image.sizeInBytes()
        if cost > self._cache_limit or self._cache_limit == 0:
            return
        with self._lock:
            previous = self._cache.pop(key, None)
            if previous is not None:
                self._cache_bytes -= previous.sizeInBytes()
            self._cache[key] = image
            self._cache_bytes += cost
            while self._cache_bytes > self._cache_limit and self._cache:
                _, removed = self._cache.popitem(last=False)
                self._cache_bytes -= removed.sizeInBytes()
