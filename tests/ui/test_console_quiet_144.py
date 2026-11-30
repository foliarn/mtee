"""Plan 144 W2e: the main views open without a QML warning in the console.

The probe installs a Qt message handler before the window is built, so the warnings of the
startup count too. Three runtimes are covered: the demo (the Explorer folder, a playlist, the
info panel with a track selected, the notification bell, the Plugins view with its Marketplace,
a plugin detail, Settings, the fullscreen player, Tasks and Profile), the real runtime with a
plugin folder (Settings, a plugin detail, plugin pages, Tasks, Profile), and the real runtime with
one track in a library (the folder, the info panel, the bell, Settings).

A warning is a QML message (``file:///...qml:LINE: ...``) or a Qt font message. The allow-list
is only for environmental messages, each with its reason.
"""

from __future__ import annotations

import time
import wave
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QtMsgType, qInstallMessageHandler
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import (
    LIST_KIND,
    PAGE_KIND,
    PLUGIN_ID,
    find_item,
    start_app,
    write_ui_plugin,
)

from mtee.app import _build_runtime, _Runtime, _shutdown, create_application
from mtee.cli import AppOptions, parse_arguments
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository

# Each entry is a substring of a message that may appear, and the reason it is environmental.
# The PySide6 wheel does not ship Qt's default font directory (PySide6/lib/fonts), so Qt reports
# it the first time the font database is used. The application loads its own fonts with
# QFontDatabase.addApplicationFont from src/mtee/resources/fonts (src/mtee/fonts.py), so the
# message does not affect the interface. It is printed once per process, by Qt itself.
ALLOWED_MESSAGES: tuple[tuple[str, str], ...] = (
    ("QFontDatabase: Cannot find font directory", "PySide6 wheel ships no Qt fonts directory"),
    ("Qt no longer ships fonts", "the second line of the same Qt font message"),
)

_WARNING_MODES = (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg)


def _pump(seconds: float = 0.3) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.02)


def _click(window: QQuickWindow, name: str) -> None:
    item = find_item(window, name)
    assert item is not None, f"no QML item named {name}"
    centre = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
    _pump(0.2)


class _Collector:
    """Keeps every warning Qt prints while it is installed."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self._previous: Any = None

    def __enter__(self) -> _Collector:
        def handler(mode: QtMsgType, _context: object, text: str) -> None:
            if mode in _WARNING_MODES:
                self.messages.append(text)

        self._previous = qInstallMessageHandler(handler)
        return self

    def __exit__(self, *_exc: object) -> None:
        qInstallMessageHandler(self._previous)

    def unexpected(self) -> list[str]:
        return [
            text
            for text in self.messages
            if not any(fragment in text for fragment, _reason in ALLOWED_MESSAGES)
        ]


def _destroy(runtime: _Runtime) -> None:
    """Delete the window now, so its bindings stop before the next test runs."""
    for root in runtime.engine.rootObjects():
        root.deleteLater()
    runtime.engine.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _pump(0.2)


def _open_demo_views(runtime: _Runtime) -> None:
    window = cast(QQuickWindow, runtime.engine.rootObjects()[0])
    workspace = cast(Any, runtime.workspace)
    workspace.openFolder("dubstep")
    _pump()
    workspace.openPlaylist("warmup")
    _pump()
    workspace.selectTrack("dnb05")
    workspace.showRightPanel("info")
    _pump()
    _click(window, "notificationButton")
    _click(window, "notificationButton")
    workspace.setActivity("plugins")
    _pump()
    workspace.pluginsView.openDetail("spotify")
    _pump()
    _click(window, "pluginsOpenMarketplaces")
    _pump()
    workspace.openSettings()
    _pump()
    workspace.playTrack("dnb05", "folder:dubstep")
    _pump()
    workspace.setFullscreen(True)
    _pump()
    workspace.setFullscreen(False)
    workspace.openTasks()
    workspace.openProfile()
    _pump()


def test_the_demo_views_raise_no_qml_warning(qapp, tmp_path: Path) -> None:
    with _Collector() as collector:
        application = create_application(["mtee"])
        runtime = _build_runtime(
            application, AppOptions(data_dir=tmp_path / "demo", demo=True, scenario="explorer")
        )
        assert runtime is not None
        try:
            window = cast(QQuickWindow, runtime.engine.rootObjects()[0])
            window.resize(1440, 900)
            _pump(0.5)
            _open_demo_views(runtime)
        finally:
            _shutdown(runtime)
            _destroy(runtime)
    assert collector.unexpected() == [], collector.unexpected()


def test_the_real_views_raise_no_qml_warning(qapp, tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    write_ui_plugin(plugins)
    with _Collector() as collector:
        runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
        try:
            workspace = cast(Any, runtime.workspace)
            _pump(0.5)
            workspace.openSettings()
            _pump()
            workspace.pluginsView.openDetail(PLUGIN_ID)
            _pump()
            workspace.openPluginTab(PAGE_KIND, "x")
            _pump()
            workspace.openPluginTab(LIST_KIND, "alpha")
            _pump()
            workspace.openTasks()
            workspace.openProfile()
            _pump()
            workspace.openSettings()
            _pump()
        finally:
            _shutdown(runtime)
            _destroy(runtime)
    assert collector.unexpected() == [], collector.unexpected()


def test_the_library_views_raise_no_qml_warning(qapp, tmp_path: Path) -> None:
    """The real runtime with one track in a library: the folder, the info panel and the bell."""
    music = tmp_path / "music"
    music.mkdir()
    with wave.open(str(music / "a.wav"), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8_000)
        handle.writeframes(b"\x00\x00" * 8_000)
    database = Database(tmp_path / "data" / "mtee.sqlite3")
    database.migrate()
    root = LibraryRepository(database).add_root(music)
    database.close()

    with _Collector() as collector:
        runtime = _build_runtime(qapp, parse_arguments(["--data-dir", str(tmp_path / "data")]))
        assert runtime is not None
        try:
            window = cast(QQuickWindow, runtime.engine.rootObjects()[0])
            window.resize(1440, 900)
            workspace = cast(Any, runtime.workspace)
            library = workspace._library
            deadline = time.monotonic() + 15
            while not library.track_ids_in_tree(root["id"], "") and time.monotonic() < deadline:
                _pump(0.1)
            track_id = library.track_ids_in_tree(root["id"], "")[0]
            workspace.openFolder(f"root:{root['id']}")
            _pump()
            workspace.selectTrack(track_id)
            workspace.showRightPanel("info")
            _pump(0.5)
            _click(window, "notificationButton")
            _click(window, "notificationButton")
            workspace.openSettings()
            _pump()
        finally:
            _shutdown(runtime)
            _destroy(runtime)
    assert collector.unexpected() == [], collector.unexpected()
