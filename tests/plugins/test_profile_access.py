"""``context.profile`` (remote plan 143 G): the display name and avatar over a real profile folder.

Each test uses its own temporary database and profile folder; no picture of the user is read.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage

from mtee.models.profile_model import ProfileModel
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.playlists_repository import PlaylistsRepository
from mtee.persistence.settings_repository import SettingsRepository
from mtee.plugins.api import CapabilityUnavailableError, PluginContext, PluginManifest
from mtee.plugins.context import PluginHost
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.file_move_service import FileMoveService
from mtee.services.jobs import JobService
from mtee.services.playlist_service import PlaylistService
from mtee.services.profile_service import MAX_PLUGIN_AVATAR_BYTES, ProfileService

_MANIFEST = PluginManifest("sample", "Sample", "", "1.0.0", 1, "mtee.plugins.sample:create")


class _Roots:
    def addRoot(self, selected: str) -> str:  # noqa: N802
        return "root-new"

    def rescanRoot(self, root_id: str) -> str:  # noqa: N802
        return root_id


class _Trash:
    def request_recycle(self, raw_track_ids: list) -> None:
        del raw_track_ids


def _png_bytes() -> bytes:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor(200, 40, 40))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")  # pyright: ignore[reportCallIssue, reportArgumentType]
    buffer.close()
    return bytes(data.data())


class _Setup:
    def __init__(self, base: Path, *, with_profile: bool = True) -> None:
        self.database = Database(base / "data" / "mtee.sqlite3")
        self.database.migrate()
        self.settings = SettingsRepository(self.database)
        self.library = LibraryRepository(self.database)
        self.profile = ProfileService(self.settings, base / "data" / "profile")
        self.jobs = JobService(max_thread_count=2)
        self.host = PluginHost(
            data_dir=base / "data",
            database=self.database,
            settings=self.settings,
            library=self.library,
            playlists=PlaylistService(PlaylistsRepository(self.database), self.library),
            jobs=self.jobs,
            file_moves=FileMoveService(self.database, self.library, FileAccessCoordinator()),
            recycle=_Trash(),
            roots=_Roots(),
            refresh_playlists=lambda: None,
            profile=self.profile if with_profile else None,
        )

    def context(self) -> PluginContext:
        return self.host.context_for(_MANIFEST)

    def close(self) -> None:
        self.jobs.shutdown(2_000)
        self.database.close()


@pytest.fixture
def setup(qapp: Any, tmp_path: Path) -> Iterator[_Setup]:
    created = _Setup(tmp_path)
    yield created
    created.close()


def _in_worker(call: Callable[[], Any]) -> Any:
    """Run ``call`` on another thread, as a plugin job would, and return or raise its result."""
    outcome: list[Any] = []

    def work() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # handed back to the test thread
            outcome.append((False, error))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(20)
    ok, value = outcome[0]
    if not ok:
        raise value
    return value


def _drain(qapp: Any, condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    """Process the queued calls of the graphical thread until ``condition`` holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_a_context_without_the_profile_refuses_each_call(tmp_path: Path) -> None:
    bare = PluginContext(
        plugin_id="sample",
        database=None,  # type: ignore[arg-type]
        library=None,  # type: ignore[arg-type]
        playlists=None,  # type: ignore[arg-type]
        jobs=None,  # type: ignore[arg-type]
        files=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        base_dir=tmp_path,
        notify=print,
        log=None,  # type: ignore[arg-type]
    )
    with pytest.raises(CapabilityUnavailableError):
        bare.profile.display_name()
    with pytest.raises(CapabilityUnavailableError):
        bare.profile.avatar()
    with pytest.raises(CapabilityUnavailableError):
        bare.profile.set_avatar(b"x", "png")
    with pytest.raises(CapabilityUnavailableError):
        bare.profile.subscribe(lambda: None)


def test_a_host_without_a_profile_service_refuses_each_call(qapp: Any, tmp_path: Path) -> None:
    host_setup = _Setup(tmp_path, with_profile=False)
    try:
        profile = host_setup.context().profile
        with pytest.raises(CapabilityUnavailableError):
            profile.display_name()
        with pytest.raises(CapabilityUnavailableError):
            _in_worker(lambda: profile.avatar())
    finally:
        host_setup.close()


def test_the_display_name_is_read_from_the_profile(setup: _Setup) -> None:
    profile = setup.context().profile
    assert profile.display_name() == ""
    setup.profile.set_display_name("  Ann  ")
    assert profile.display_name() == "Ann"


def test_the_avatar_round_trips_through_the_profile_folder(setup: _Setup) -> None:
    profile = setup.context().profile
    picture = _png_bytes()
    assert _in_worker(lambda: profile.avatar()) is None
    _in_worker(lambda: profile.set_avatar(picture, "png"))
    assert _in_worker(lambda: profile.avatar()) == picture
    # The copy is in the profile folder, as the Profile page stores it.
    assert setup.profile.avatar_path() is not None


def test_an_avatar_too_big_or_of_another_extension_is_refused_and_the_avatar_stays(
    setup: _Setup,
) -> None:
    profile = setup.context().profile
    picture = _png_bytes()
    _in_worker(lambda: profile.set_avatar(picture, "png"))
    refused = [
        (b"\0" * (MAX_PLUGIN_AVATAR_BYTES + 1), "png"),
        (picture, "gif"),
        (picture, "exe"),
        (b"", "png"),
        (b"not a picture at all", "png"),
    ]
    for data, extension in refused:
        with pytest.raises(ValueError):
            _in_worker(lambda data=data, extension=extension: profile.set_avatar(data, extension))
    assert _in_worker(lambda: profile.avatar()) == picture
    # The rejected pictures left no staged file in the profile folder.
    stored = sorted(path.name for path in setup.profile.profile_dir.iterdir())
    assert all(not name.startswith("upload-") for name in stored)


def test_a_change_by_the_user_or_a_plugin_reaches_the_subscriber(setup: _Setup, qapp: Any) -> None:
    profile = setup.context().profile
    calls: list[int] = []
    remove = profile.subscribe(lambda: calls.append(1))
    try:
        _in_worker(lambda: profile.set_avatar(_png_bytes(), "png"))
        assert _drain(qapp, lambda: len(calls) == 1)
        setup.profile.set_display_name("Bo")  # the user's change, as the Profile page makes it
        assert _drain(qapp, lambda: len(calls) == 2)
    finally:
        remove()


def test_a_removed_subscriber_is_not_called_again(setup: _Setup, qapp: Any) -> None:
    profile = setup.context().profile
    calls: list[int] = []
    remove = profile.subscribe(lambda: calls.append(1))
    remove()
    setup.profile.set_display_name("Cy")
    _drain(qapp, lambda: False, timeout=0.2)
    assert calls == []


def test_the_profile_page_follows_a_plugin_change_of_the_avatar(setup: _Setup, qapp: Any) -> None:
    model = ProfileModel(setup.profile, setup.jobs)
    before = model.property("avatarSource")
    _in_worker(lambda: setup.context().profile.set_avatar(_png_bytes(), "png"))
    assert _drain(qapp, lambda: model.property("avatarSource") != before)
    assert model.property("hasAvatar") is True
