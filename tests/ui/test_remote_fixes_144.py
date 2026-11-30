"""Fixes of plan 144 (W1e) in the live window: track menu, Edit info, Space and play context.

A tiny plugin, ``source_probe``, provides tracks without a file (``context.track_sources``) and
plays them from a WAV file of the test. Its ``LibraryTracks`` tab is a server folder, as the
MTEE Remote plugin (now in its own repository) shows one: the folder view of the tracks of a plugin.
"""

from __future__ import annotations

import sys
import textwrap
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCore import QCoreApplication, Qt, QtMsgType, qInstallMessageHandler
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import click, start_app
from tests.helpers.ui_plugin import find_item as _find
from tests.helpers.ui_plugin import find_items as _find_all
from tests.helpers.ui_plugin import settle as _settle
from tests.helpers.ui_plugin import window_of as _window
from tests.helpers.ui_plugin import workspace_of as _workspace
from tests.ui.test_player_views import _UiPlayerBackend
from tests.ui.test_plugin_ui import _object
from tests.ui.test_track_menu_130 import _entries, _labels, _right_click
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder

import mtee.plugins
from mtee.app import _Runtime, _shutdown
from mtee.domain.source_tracks import PlayableSource, SourceTrack
from mtee.models.workspace_model import WorkspaceModel

PLUGIN_ID = "source_probe"
SHELF_KIND = "source_probe.shelf"
SHELF_ID = f"{SHELF_KIND}:shelf"

_MANIFEST = """
from mtee.plugins.api import PluginManifest

MANIFEST = PluginManifest(
    plugin_id="source_probe",
    title="Source probe",
    description="Provides tracks without a file.",
    version="1.0.0",
    api_version=1,
    factory="mtee.plugins.source_probe:create",
    uses_network=False,
)
"""

_PLUGIN = """
from mtee.domain.source_tracks import PlayableSource
from mtee.plugins.api import LibraryTracks, TabHeader, TabKind, TrackSource


class Service:
    def __init__(self, context):
        self.context = context
        self.ids = []
        self.audio = None

    def _track_ids(self, ref):
        return list(self.ids)

    def _open(self, source_key):
        return PlayableSource(path=self.audio)

    def contributions(self):
        return [
            TabKind(
                "source_probe.shelf",
                lambda ref: "Shelf " + ref,
                LibraryTracks(self._track_ids),
                header=lambda ref: TabHeader("Shelf " + ref, "Server folder", "", "", "1 track"),
            ),
            TrackSource(self._open),
        ]

    def unload(self):
        pass


def create(context):
    return Service(context)
"""


class _SourceBackend(_UiPlayerBackend):
    """The fake backend of the player tests, which also loads the PlayableSource of a plugin."""

    def load(self, path: Any, session_id: int) -> None:
        source = path
        super().load(source.path if isinstance(source, PlayableSource) else source, session_id)


@pytest.fixture(autouse=True)
def restore_plugin_path() -> Iterator[None]:
    """A test that loads the plugin leaves the import path and modules as it found them."""
    before = list(mtee.plugins.__path__)
    yield
    mtee.plugins.__path__[:] = before
    for name in [key for key in sys.modules if key.startswith(f"mtee.plugins.{PLUGIN_ID}")]:
        del sys.modules[name]


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8_000)
        handle.writeframes(b"\x00\x00" * 24_000)


def _start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_Runtime, _SourceBackend]:
    plugins = tmp_path / "plugins"
    package = plugins / PLUGIN_ID
    package.mkdir(parents=True)
    (package / "manifest.py").write_text(textwrap.dedent(_MANIFEST), encoding="utf-8")
    (package / "__init__.py").write_text(textwrap.dedent(_PLUGIN), encoding="utf-8")
    _write_wav(tmp_path / "server" / "remote.wav")
    backend = _SourceBackend()
    monkeypatch.setattr("mtee.app.MpvBackend", lambda: backend)
    runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
    return runtime, backend


def _service(runtime: _Runtime) -> Any:
    plugin = next(p for p in runtime.plugins.plugins if p.plugin_id == PLUGIN_ID)  # type: ignore[union-attr]
    return plugin.service


def _add_source(runtime: _Runtime, tmp_path: Path) -> str:
    """Store one track without a file, playable from the WAV file of the test; return its id."""
    service = _service(runtime)
    service.audio = tmp_path / "server" / "remote.wav"
    stored = service.context.track_sources.upsert(
        [
            SourceTrack(
                source_key="remote-1",
                title="Remote one",
                artists=("Remote",),
                duration_us=3_000_000,
            )
        ]
    )
    return str(stored["remote-1"])


def _open_shelf(runtime: _Runtime, ids: list[str]) -> QQuickWindow:
    """Show the server folder tab with the tracks ``ids``."""
    window = _window(runtime)
    _service(runtime).ids = ids
    cast(WorkspaceModel, _workspace(runtime)).openPluginTab(SHELF_KIND, "shelf")
    _settle(runtime)
    return window


def _row_of(window: QQuickWindow, track_id: str) -> QQuickItem:
    """The row of a track in the shown folder view: row N is the Nth track of the sorted list."""
    view = next(item for item in _find_all(window, "trackListView") if item.isVisible())
    index = list(view.property("orderedIds")).index(track_id)
    row = _find(window, f"trackRow_{index + 1}")
    assert row is not None, f"no row for {track_id}"
    return row


def _menu_labels(window: QQuickWindow, row: QQuickItem) -> list[str]:
    _right_click(window, row)
    labels = _labels(_object(window, "trackContextMenu"))
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QCoreApplication.processEvents()
    QTest.qWait(50)
    return labels


def _click_menu_entry(window: QQuickWindow, label: str) -> None:
    menu = _object(window, "trackContextMenu")
    entry = next(item for item in _entries(menu) if item.property("text") == label)
    click(window, entry)


def test_the_menu_of_a_source_track_offers_no_file_action(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _backend = _start(tmp_path, monkeypatch)
    try:
        _root_id, local_ids = add_folder_tracks(runtime, tmp_path / "audio", 1)
        assert runtime.jobs.wait_for_done(10_000)
        source_id = _add_source(runtime, tmp_path)
        window = _open_shelf(runtime, [local_ids[0], source_id])
        local_labels = _menu_labels(window, _row_of(window, local_ids[0]))
        source_labels = _menu_labels(window, _row_of(window, source_id))

        # A local track of the server folder tab keeps its file actions and Show in folder.
        assert "Show in folder" in local_labels
        assert "Open in Windows Explorer" in local_labels
        assert "Rename file…" in local_labels and "Delete file…" in local_labels
        # A source track has no file: none of these is offered; Edit info and Add to queue are.
        for label in ("Show in folder", "Open in Windows Explorer", "Rename file…", "Delete file…"):
            assert label not in source_labels
        assert "Edit info" in source_labels and "Add to queue" in source_labels
    finally:
        _shutdown(runtime)


def test_edit_info_opens_the_info_tab_on_the_clicked_track_without_a_qml_error(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _backend = _start(tmp_path, monkeypatch)
    messages: list[str] = []

    def collect(_mode: QtMsgType, _context: object, message: str) -> None:
        messages.append(message)

    previous = qInstallMessageHandler(collect)
    try:
        workspace = cast(WorkspaceModel, _workspace(runtime))
        root_id, local_ids = add_folder_tracks(runtime, tmp_path / "audio", 1)
        assert runtime.jobs.wait_for_done(10_000)
        source_id = _add_source(runtime, tmp_path)
        window = _open_shelf(runtime, [local_ids[0], source_id])
        open_folder(runtime, root_id)
        _settle(runtime)
        # The local track is shown in the folder list, the source track in the server folder.
        for track_id in (local_ids[0], source_id):
            if track_id == source_id:
                workspace.openPluginTab(SHELF_KIND, "shelf")
                _settle(runtime)
            workspace.showRightPanel("queue")
            assert workspace.rightPanelTab == "queue"
            _right_click(window, _row_of(window, track_id))
            _click_menu_entry(window, "Edit info")
            _settle(runtime)
            assert workspace.rightPanelVisible
            assert workspace.rightPanelTab == "info"
            assert workspace.selectedIds == [track_id]
    finally:
        qInstallMessageHandler(previous)
        _shutdown(runtime)
    assert not [message for message in messages if "Insufficient arguments" in message]


def test_space_toggles_play_and_pause_for_a_source_track(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, backend = _start(tmp_path, monkeypatch)
    try:
        workspace = cast(WorkspaceModel, _workspace(runtime))
        track_id = _add_source(runtime, tmp_path)
        window = _open_shelf(runtime, [track_id])
        workspace.playTrack(track_id, SHELF_ID)
        _settle(runtime)
        assert workspace.playingId == track_id
        click(window, _row_of(window, track_id))
        QCoreApplication.processEvents()
        QTest.keyClick(window, Qt.Key.Key_Space)
        _settle(runtime)
        assert backend.paused
        QTest.keyClick(window, Qt.Key.Key_Space)
        _settle(runtime)
        assert not backend.paused
    finally:
        _shutdown(runtime)


def test_a_server_folder_names_the_playing_queue_by_its_tab(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _backend = _start(tmp_path, monkeypatch)
    try:
        workspace = cast(WorkspaceModel, _workspace(runtime))
        track_id = _add_source(runtime, tmp_path)
        window = _open_shelf(runtime, [track_id])
        workspace.playTrack(track_id, SHELF_ID)
        _settle(runtime)
        assert workspace.playingSource == SHELF_ID
        assert workspace.playingSourceTitle == "Shelf shelf"
        assert workspace.playingSourceKindLabel == "Server folder"
        workspace.setFullscreen(True)
        _settle(runtime)
        source = _find(window, "fullscreenSource")
        assert source is not None and source.property("text") == "Shelf shelf"
    finally:
        _shutdown(runtime)
