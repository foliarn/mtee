"""Plan 144 W1d: the header task strip, the Settings tab gaps and two QML warnings."""

from __future__ import annotations

import threading
import time
from itertools import pairwise
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QCoreApplication, qInstallMessageHandler
from PySide6.QtQuick import QQuickItem, QQuickWindow
from tests.helpers.ui_plugin import LIST_KIND, PAGE_KIND, PLUGIN_ID, start_app, write_ui_plugin
from tests.ui.test_analysis_ui import _first, _items, _wait_for
from tests.ui.test_settings_profile_ui import _demo_runtime

from mtee.app import _build_runtime, _shutdown
from mtee.cli import parse_arguments
from mtee.services.jobs import JobContext


def _settle(seconds: float = 0.3) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.02)


def _centre_y(item: QQuickItem) -> float:
    return item.mapToScene(item.boundingRect().center()).y()


def _every(root: QQuickItem) -> list[QQuickItem]:
    found: list[QQuickItem] = []
    pending = [root]
    while pending:
        item = pending.pop()
        found.append(item)
        pending.extend(item.childItems())
    return found


def _blocking(gate: threading.Event, total: int):
    def task(context: JobContext) -> None:
        context.report_items(1, total, "first element")
        while not gate.is_set():
            context.sleep(0.02)

    return task


def test_the_task_strip_has_no_progress_line_and_its_text_is_centred_on_the_icons(
    qapp, tmp_path: Path
) -> None:
    runtime = _build_runtime(qapp, parse_arguments(["--data-dir", str(tmp_path / "data")]))
    assert runtime is not None
    window = cast(QQuickWindow, runtime.engine.rootObjects()[0])
    window.resize(1440, 900)
    gate = threading.Event()
    try:
        strip = _first(window.contentItem(), "taskProgress")
        runtime.jobs.submit(_blocking(gate, 3), label="Fetching changes from MTEE Remote")
        _wait_for(window, lambda: strip.isVisible())
        label = _first(strip, "taskProgressLabel")
        assert label.property("text") == "Fetching changes from MTEE Remote"
        # No progress line, animated or not, is left in the strip.
        assert _items(strip, "taskProgressBar") == []
        assert _items(strip, "taskProgressSweep") == []
        # The text is vertically centred on the header icons (the Profile button), within 1 px.
        profile = _first(window.contentItem(), "activity-profile")
        assert abs(_centre_y(label) - _centre_y(profile)) <= 1
    finally:
        gate.set()
        _shutdown(runtime)


def test_every_settings_tab_is_the_same_distance_from_the_next(qapp, tmp_path: Path) -> None:
    _application, runtime = _demo_runtime(qapp, tmp_path)
    try:
        window = cast(QQuickWindow, runtime.engine.rootObjects()[0])
        cast(Any, runtime.workspace).openSettings()
        _settle()
        view = _first(window.contentItem(), "settingsView")
        strip = _first(view, "settingsTabs")
        tabs = [item for item in _every(strip) if str(item.objectName()).startswith("settingsTab_")]
        assert len(tabs) >= 3
        # The traversal runs last-first, so the tabs are put back in their order on the strip.
        tabs.sort(key=lambda tab: tab.mapToScene(tab.boundingRect().topLeft()).x())
        spans: list[tuple[float, float]] = []
        for tab in tabs:
            # The tab's label is the one Text whose text is the tab name in capitals.
            label = next(
                item
                for item in _every(tab)
                if isinstance(item.property("text"), str) and item.property("text").isupper()
            )
            left = label.mapToScene(label.boundingRect().topLeft()).x()
            spans.append((left, left + label.boundingRect().width()))
        gaps = [nxt[0] - cur[1] for cur, nxt in pairwise(spans)]
        assert all(gap > 0 for gap in gaps)
        assert max(gaps) - min(gaps) <= 0.5, gaps
    finally:
        _shutdown(runtime)


def test_settings_plugin_pages_and_editor_tabs_raise_neither_warning(qapp, tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    write_ui_plugin(plugins)
    runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
    messages: list[str] = []
    previous = qInstallMessageHandler(lambda _mode, _context, text: messages.append(text))
    try:
        workspace: Any = runtime.workspace
        workspace.openSettings()
        _settle()
        workspace.pluginsView.openDetail(PLUGIN_ID)
        _settle()
        workspace.openPluginTab(PAGE_KIND, "x")
        _settle()
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle()
        workspace.openProfile()
        _settle()
        workspace.openTasks()
        _settle()
        workspace.openSettings()
        _settle()
    finally:
        qInstallMessageHandler(previous)
        _shutdown(runtime)
    assert not [m for m in messages if "Cannot create delegate" in m], messages
    settings_warnings = [m for m in messages if "SettingsView.qml" in m and "Unable" in m]
    assert not settings_warnings, settings_warnings
    assert not [m for m in messages if "EditorGroup.qml" in m and "Error" in m], messages
