"""Artwork requests are served first in first out, four at a time; a cancelled one is not served."""

from __future__ import annotations

import threading
import time
from typing import cast

import pytest
from PySide6.QtCore import QCoreApplication, QSize
from PySide6.QtGui import QImage

from mtee.models.artwork_provider import ArtworkProvider
from mtee.persistence.library_repository import LibraryRepository

WAIT_S = 5.0


@pytest.fixture(autouse=True)
def _qt_application(qapp: QCoreApplication) -> None:
    """Textures need the application of Qt, as in the running program."""
    del qapp


def _image() -> QImage:
    return QImage(2, 2, QImage.Format.Format_RGB32)


def _provider(workers: int) -> ArtworkProvider:
    library = cast(LibraryRepository, object())
    return ArtworkProvider(library, workers=workers)


def test_requests_are_served_in_the_order_they_were_made() -> None:
    provider = _provider(workers=1)
    served: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def fake(image_id: str, size: QSize, requested: QSize) -> QImage:
        del size, requested
        served.append(image_id)
        if image_id == "a/1/64":
            started.set()
            release.wait(WAIT_S)
        return _image()

    provider.requestImage = fake  # type: ignore[method-assign]
    ids = ["a/1/64", "b/1/64", "c/1/64", "d/1/64"]
    responses = [provider.requestImageResponse(image_id, QSize(64, 64)) for image_id in ids]
    assert started.wait(WAIT_S)
    release.set()
    for response in responses:
        assert response.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    # The first request ran first; the others followed in the order Qt asked (not last first).
    assert served == ids
    assert all(response.textureFactory() is not None for response in responses)
    provider.close()


def test_a_cancelled_request_is_not_served() -> None:
    provider = _provider(workers=1)
    served: list[str] = []
    started = threading.Event()
    release = threading.Event()

    def fake(image_id: str, size: QSize, requested: QSize) -> QImage:
        del size, requested
        served.append(image_id)
        if image_id == "a/1/64":
            started.set()
            release.wait(WAIT_S)
        return _image()

    provider.requestImage = fake  # type: ignore[method-assign]
    first = provider.requestImageResponse("a/1/64", QSize(64, 64))
    cancelled = provider.requestImageResponse("b/1/64", QSize(64, 64))
    last = provider.requestImageResponse("c/1/64", QSize(64, 64))
    assert started.wait(WAIT_S)
    cancelled.cancel()  # the delegate scrolled away while its request was still queued
    release.set()
    assert first.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    assert last.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    assert served == ["a/1/64", "c/1/64"]
    assert cancelled.textureFactory() is None
    provider.close()


def test_plugin_covers_are_decoded_four_at_a_time() -> None:
    provider = _provider(workers=4)
    lock = threading.Lock()
    running = 0
    most = 0

    def fake(image_id: str, size: QSize, requested: QSize) -> QImage:
        nonlocal running, most
        del image_id, size, requested
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return _image()

    provider.requestImage = fake  # type: ignore[method-assign]
    responses = [provider.requestImageResponse(f"t{i}/1/64", QSize(64, 64)) for i in range(12)]
    for response in responses:
        assert response.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    assert most == 4
    provider.close()


def test_a_request_after_close_gets_the_placeholder() -> None:
    provider = _provider(workers=1)
    provider.close()
    response = provider.requestImageResponse("t1/1/64", QSize(64, 64))
    assert response.textureFactory() is not None


def test_a_slow_plugin_cover_does_not_hold_up_a_local_cover() -> None:
    provider = _provider(workers=1)
    started = threading.Event()
    release = threading.Event()

    def fake(image_id: str, size: QSize, requested: QSize) -> QImage:
        del size, requested
        if image_id.startswith("server"):
            started.set()
            release.wait(WAIT_S)  # a server that answers slowly
        return _image()

    provider.requestImage = fake  # type: ignore[method-assign]
    is_plugin = lambda image_id: image_id.startswith("server")  # noqa: E731
    provider._is_plugin_track = is_plugin  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    slow = provider.requestImageResponse("server/1/64", QSize(64, 64))
    assert started.wait(WAIT_S)
    local = provider.requestImageResponse("local/1/64", QSize(64, 64))
    # The only local worker is free: the local cover is served while the server one still waits.
    assert local.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    assert not slow.settled.is_set()  # type: ignore[attr-defined]
    release.set()
    assert slow.settled.wait(WAIT_S)  # type: ignore[attr-defined]
    provider.close()
