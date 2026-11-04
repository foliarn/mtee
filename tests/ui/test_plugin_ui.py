"""The UI contributions of plugins (plan 121.5), in the live QML window.

A tiny plugin (``tests/helpers/ui_plugin.py``) makes one of each contribution. Each one must
appear while the plugin runs and be absent when it is off or when no plugin folder is set.
"""

from __future__ import annotations

import sys
import threading
import wave
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any, cast

import pytest
import shiboken6
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import (
    LIST_KIND,
    PAGE_KIND,
    PLUGIN_ID,
    start_app,
    write_ui_plugin,
)
from tests.helpers.ui_plugin import click as _click
from tests.helpers.ui_plugin import find_child as _find_child
from tests.helpers.ui_plugin import find_item as _find
from tests.helpers.ui_plugin import plugin_ui_of as _plugin_ui
from tests.helpers.ui_plugin import settle as _settle
from tests.helpers.ui_plugin import visible_texts as _texts
from tests.helpers.ui_plugin import window_of as _window
from tests.helpers.ui_plugin import workspace_of as _workspace
from tests.ui.track_list_fixtures import add_folder_tracks

import mtee.plugins
from mtee.app import _build_runtime, _Runtime, _shutdown, create_application
from mtee.cli import AppOptions
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.database import Database
from mtee.persistence.settings_repository import SettingsRepository
from mtee.plugins.loader import PluginPreferences
from mtee.services.app_paths import resolve_app_paths


@pytest.fixture(autouse=True)
def restore_plugin_path() -> Iterator[None]:
    """A test that loads the plugin leaves the import path and modules as it found them."""
    before = list(mtee.plugins.__path__)
    yield
    mtee.plugins.__path__[:] = before
    for name in [key for key in sys.modules if key.startswith(f"mtee.plugins.{PLUGIN_ID}")]:
        del sys.modules[name]


def _view_row(workspace: WorkspaceModel, plugin_id: str) -> dict[str, Any]:
    """The row of a plugin in the Plugins view: the model the Plugins activity shows."""
    view = cast(Any, workspace).pluginsView
    return next(row for row in view.property("installed") if row["id"] == plugin_id)


def _block_texts(readme: QQuickItem) -> list[str]:
    """The non-empty texts of the README blocks: each Loader shows one block and its Text items."""
    texts: list[str] = []
    for loader in readme.childItems():
        block = cast(QQuickItem, loader).property("item")
        if block is None:
            continue
        for node in [block, *cast(QQuickItem, block).childItems()]:
            value = cast(QObject, node).property("text")
            if isinstance(value, str) and value:
                texts.append(value)
    return texts


def _start(tmp_path: Path, *, folder: bool = True, enabled: bool = True) -> tuple[_Runtime, Any]:
    """Start the real application, optionally with the probe plugin folder and its switch."""
    plugins = tmp_path / "plugins"
    write_ui_plugin(plugins)
    runtime = start_app(
        tmp_path / "data", (plugins,) if folder else (), (PLUGIN_ID,) if enabled else ()
    )
    return runtime, sys.modules.get(f"mtee.plugins.{PLUGIN_ID}")


def test_without_a_plugin_folder_nothing_is_added(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path, folder=False, enabled=False)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        ui = _plugin_ui(workspace)
        assert ui.property("active") is False
        assert ui.property("activities") == []
        assert ui.property("columnOptions") == []
        assert ui.property("waitingGroups") == [] and ui.property("waitingCount") == 0
        assert workspace.pluginsView is not None
        assert cast(Any, workspace).pluginsView.property("installed") == []
        workspace.openSettings()
        _settle(runtime)
        # Settings has no Plugins tab (plan 138.2).
        assert _find(window, "settingsTab_plugins") is None
        assert _find(window, "settingsTab_about") is not None
        assert _find(window, "activity-ui_probe.main") is None
        assert _find(window, "pluginSections") is not None  # the empty footer takes no space
        footer = cast(QQuickItem, _find(window, "pluginSections"))
        assert footer.height() == 0
    finally:
        _shutdown(runtime)


def test_a_folder_without_the_switch_lists_the_plugin_but_adds_nothing(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path, enabled=False)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        assert module is None  # the plugin's code is not imported until it is enabled
        assert _plugin_ui(workspace).property("active") is False
        assert _plugin_ui(workspace).property("waitingGroups") == []
        assert _find(window, "activity-ui_probe.main") is None
        row = _view_row(workspace, PLUGIN_ID)
        assert row["title"] == "UI probe" and row["version"] == "1.2.3"
        assert row["usesNetwork"] is True
        assert row["statusText"] == "Disabled"
        assert _find(window, "settingsTab_plugins") is None
    finally:
        _shutdown(runtime)


def test_the_detail_tab_of_a_plugin_shows_its_version_and_switch(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path, enabled=False)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        cast(Any, workspace).pluginsView.openDetail(PLUGIN_ID)
        _settle(runtime)
        # One header for the state (plan 138.5): the version, the status word, the switch.
        byline = cast(QQuickItem, _find(window, "pluginDetailByline"))
        assert "1.2.3" in str(byline.property("text"))
        status = cast(QQuickItem, _find(window, "pluginStatusWord"))
        assert status.property("text") == "Disabled"
        switch = cast(QQuickItem, _find(window, "pluginSwitch"))
        assert switch.isVisible() and switch.property("checked") is False
        facts = cast(QQuickItem, _find(window, "pluginFacts"))
        assert "Version 1.2.3" in str(facts.property("text"))
        assert _find(window, "settingsTab_plugin:ui_probe.accounts") is None  # not running
    finally:
        _shutdown(runtime)


def test_the_switch_is_saved_and_applies_after_a_restart(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path, enabled=False)
    try:
        workspace = _workspace(runtime)
        cast(Any, workspace).pluginsView.setEnabled(PLUGIN_ID, True)
        _settle(runtime)
        settings = SettingsRepository(runtime.database)
        assert PluginPreferences(settings).enabled() == [PLUGIN_ID]
        # Still not running: the change applies at the next start, and the row says so.
        assert _view_row(workspace, PLUGIN_ID)["statusText"] == "Restart needed"
    finally:
        _shutdown(runtime)


def test_a_running_plugin_adds_its_activity_sections_and_foot(qapp, tmp_path: Path) -> None:
    runtime, module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        assert module is not None
        assert "startup" in _after_jobs(runtime, module)
        button = cast(QQuickItem, _find(window, "activity-ui_probe.main"))
        _click(window, button)
        _settle(runtime)
        assert workspace.activity == "ui_probe.main"
        texts = _texts(window)
        assert "Alpha list" in texts and "Beta list" in texts
        assert "Connected as probe" in texts
        # A single section of a plugin activity has no header of its own; the pane has one.
        assert "PROBE" in [text.upper() for text in texts]
        _click(window, cast(QQuickItem, _find(window, "pluginPaneAction_refresh")))
        assert module.EVENTS[-1] == "refresh"
        # The section of the Playlists activity sits below the local playlists.
        workspace.setActivity("playlists")
        _settle(runtime)
        assert "PROBE SIDE" in [text.upper() for text in _texts(window)]
        assert "Gamma" in _texts(window)
    finally:
        _shutdown(runtime)


def test_a_running_plugin_hears_a_finished_scan_and_queues_work_for_the_gui(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        assert module is not None
        assert "startup on the gui" in _after_jobs(runtime, module)  # run_on_gui from a job
        audio = tmp_path / "audio"
        audio.mkdir()
        with wave.open(str(audio / "one.wav"), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x00\x00" * 800)
        assert workspace.addRoot(str(audio))
        assert "scanned audio" in _after_jobs(runtime, module)
        assert module.EVENTS.count("scanned audio") == 1
    finally:
        _shutdown(runtime)


def test_a_waiting_item_of_the_plugin_shows_on_the_tasks_page_and_follows_its_answers(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        assert module is not None
        _click(window, cast(QQuickItem, _find(window, "notificationButton")))
        _settle(runtime)
        group = _find(window, "bellWaitingGroup")
        assert group is not None and group.isVisible()
        texts = _texts(window)
        assert "Waiting for you (1)" in texts and "Probe one" in texts and "Needs a pick" in texts
        assert "Pick" in texts
        # The primary button asks the plugin and opens the tab it names.
        _click(window, cast(QQuickItem, _find(window, "answerWaiting")))
        _settle(runtime)
        assert "answer w1" in module.EVENTS
        assert cast(Any, workspace).activeTabId == f"{LIST_KIND}:alpha"
        # The cross dismisses it; the plugin empties its model and the group goes away. The
        # popover is still open: a click on the bell would close it (feedback 136).
        _settle(runtime)
        _click(window, cast(QQuickItem, _find(window, "dismissWaiting")))
        _settle(runtime)
        assert "forget w1" in module.EVENTS
        assert _plugin_ui(workspace).property("waitingCount") == 0
        assert not any(text.startswith("Waiting for you") for text in _texts(window))
    finally:
        _shutdown(runtime)


def _after_jobs(runtime: _Runtime, module: Any) -> list[str]:
    _settle(runtime)
    return list(module.EVENTS)


def test_a_row_of_a_section_opens_the_tab_the_plugin_names(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        workspace.setActivity("ui_probe.main")
        _settle(runtime)
        _click(window, cast(QQuickItem, _find(window, "pluginRow_alpha")))
        _settle(runtime)
        tabs = [tab for group in workspace.groups_snapshot() for tab in group["tabs"]]
        assert [tab["id"] for tab in tabs] == [f"{LIST_KIND}:alpha"]
        assert tabs[0]["title"] == "Probe alpha"
        # The group row folds; it opens nothing.
        _click(window, cast(QQuickItem, _find(window, "pluginRow_group")))
        assert len([tab for g in workspace.groups_snapshot() for tab in g["tabs"]]) == 1
        # A tab whose content is a QML file of the plugin, which imports Mtee.
        workspace.openPluginTab(PAGE_KIND, "x")
        _settle(runtime)
        assert _find(window, "probePage") is not None
        assert _find(window, "probeChip") is not None
    finally:
        _shutdown(runtime)


def test_the_plugin_list_has_unavailable_rows_a_column_and_header_buttons(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path)
    try:
        add_folder_tracks(runtime, tmp_path / "audio", 2)
        workspace = _workspace(runtime)
        window = _window(runtime)
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle(runtime)
        rows = _rows(workspace, f"{LIST_KIND}:alpha")
        assert [row["id"] for row in rows] == ["r1", "r2", "r3"]
        assert [row["available"] for row in rows] == [True, False, False]
        assert rows[1]["plugin"]["ui_probe.status"] == {"text": "Missing", "tone": "secondary"}
        assert rows[1]["rowAction"] == "Download"
        assert rows[0]["plugin"]["ui_probe.status"]["text"] == "Local"
        # The column starts visible in this tab kind (default_visible_for).
        texts = _texts(window)
        assert "Probe status" in texts
        assert "Missing" in texts and "Local" in texts
        # Header: the plugin's kind label and its buttons beside Play and Shuffle.
        assert "Probe playlist" in texts
        assert "Download missing (2)" in texts
        assert "Watch" in texts
        # An unavailable row has no play and no add button; its inline button is shown.
        missing = cast(QQuickItem, _find(window, "trackRow_2"))
        assert _find_child(missing, "trackAdd_r2") is not None
        assert not cast(QQuickItem, _find_child(missing, "trackAdd_r2")).isVisible()
        assert cast(QQuickItem, _find_child(missing, "trackRowAction")).isVisible()
        local = cast(QQuickItem, _find(window, "trackRow_1"))
        assert cast(QQuickItem, _find_child(local, "trackAdd_r1")).isVisible()
        assert not cast(QQuickItem, _find_child(local, "trackRowAction")).isVisible()
        # A button the plugin disables says why in its tooltip and does not run.
        sync = cast(QQuickItem, _find(window, "pluginHeaderAction_ui_probe.sync"))
        assert sync.property("enabledAction") is False
        assert sync.property("tip") == "Needs the probe account"
        _click(window, sync)
        assert "sync alpha" not in module.EVENTS
        # The tab of a plugin draws the same cover as a local playlist, and the title follows it.
        cover = cast(QQuickItem, _find(window, "playlistCover"))
        title = cast(QQuickItem, _find(window, "playlistTitleText"))
        assert cover.isVisible() and cover.width() > 100 and cover.width() == cover.height()
        origin = QPointF(0, 0)
        assert title.mapToScene(origin).x() == cover.mapToScene(origin).x() + cover.width() + 24
        # The buttons run the plugin's functions with the ref of the tab.
        _click(window, cast(QQuickItem, _find(window, "pluginHeaderAction_ui_probe.download")))
        assert module.EVENTS[-1] == "download alpha"
        _click(window, cast(QQuickItem, _find_child(missing, "trackRowAction")))
        assert module.EVENTS[-1] == "row action r2"
        _click(window, cast(QQuickItem, _find(window, "pluginHeaderAction_ui_probe.watch")))
        assert module.EVENTS[-1] == "watch"
    finally:
        _shutdown(runtime)


def test_a_plugin_opens_its_own_tab_with_open_tab_and_adds_to_a_playlist_meta_line(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        assert module is not None
        plugin = next(p for p in runtime.plugins.plugins if p.plugin_id == PLUGIN_ID)  # type: ignore[union-attr]
        # From a thread of the plugin: the tab opens on the graphical thread, once.
        thread = threading.Thread(
            target=lambda: plugin.service.context.open_tab(LIST_KIND, "beta")  # type: ignore[union-attr]
        )
        thread.start()
        thread.join()
        _settle(runtime)
        active = cast(Any, workspace).activeTabId
        assert active == f"{LIST_KIND}:beta"
        plugin.service.context.open_tab(LIST_KIND, "alpha")  # type: ignore[union-attr]
        plugin.service.context.open_tab(LIST_KIND, "beta")  # type: ignore[union-attr]
        _settle(runtime)
        tabs = [tab["id"] for group in workspace.groups_snapshot() for tab in group["tabs"]]
        assert tabs.count(f"{LIST_KIND}:beta") == 1  # focused, not opened twice
        assert cast(Any, workspace).activeTabId == f"{LIST_KIND}:beta"

        # The meta line of a local playlist carries the phrase of the plugin.
        model = cast(Any, workspace).playlistModel
        model.create("Mine", "", [])
        _settle(runtime)
        identity = next(p["id"] for p in model._playlists if p["name"] == "Mine")
        workspace.openPlaylist(identity)
        _settle(runtime)
        assert any(text.endswith("probe linked") for text in _texts(window))
    finally:
        _shutdown(runtime)


def _rows(workspace: WorkspaceModel, source: str) -> list[dict[str, Any]]:
    model = workspace._active_track_model(source)
    assert model is not None
    return model.rows_snapshot()


def test_play_skips_the_rows_without_a_local_file(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path)
    try:
        _root, track_ids = add_folder_tracks(runtime, tmp_path / "audio", 2)
        workspace = _workspace(runtime)
        played: list[tuple[Any, ...]] = []

        player = cast(Any, workspace._player)
        assert player is not None
        player.playQueueWithRows = lambda *arguments: played.append(arguments)
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle(runtime)
        source = f"{LIST_KIND}:alpha"
        rows = _rows(workspace, source)

        workspace.playPluginRows(LIST_KIND, "alpha", rows, False)
        assert [row["id"] for row in played[-1][4]] == [track_ids[0]]
        assert played[-1][3] == "Probe alpha"

        # A row with no file is not played, and says why.
        workspace.playTrack("r2", source)
        assert len(played) == 1
        assert "no local file" in cast(Any, workspace).message

        # The row with a file plays, through the track it names.
        workspace.playTrack("r1", source)
        assert played[-1][0] == [track_ids[0]]
    finally:
        _shutdown(runtime)


def test_the_context_menu_shows_the_plugin_group_for_the_selected_rows(
    qapp, tmp_path: Path
) -> None:
    runtime, module = _start(tmp_path)
    try:
        add_folder_tracks(runtime, tmp_path / "audio", 1)
        workspace = _workspace(runtime)
        window = _window(runtime)
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle(runtime)
        source = f"{LIST_KIND}:alpha"

        missing = workspace.pluginTrackActions(source, ["r2"])
        assert missing == [
            {"header": True, "label": "Probe", "key": ""},
            {"header": False, "key": f"{PLUGIN_ID}.link", "label": "Link to a local track"},
            {"header": False, "key": f"{PLUGIN_ID}.better", "label": "Get a better copy"},
        ]
        local = workspace.pluginTrackActions(source, ["r1"])
        assert [item["label"] for item in local] == ["Probe", "Get a better copy"]

        workspace.runPluginTrackAction(source, ["r2", "r3"], f"{PLUGIN_ID}.link")
        assert module.EVENTS[-1] == "link r2,r3"

        # In the open window: a row without a file hides what needs one, and offers the group.
        menu_labels = _open_menu_labels(window, 2)
        assert "Play" not in menu_labels and "Analyze" not in menu_labels
        assert "Move up" not in menu_labels and "Move down" not in menu_labels
        assert "Delete file…" not in menu_labels and "Rename file…" not in menu_labels
        assert "PROBE" in menu_labels and "Link to a local track" in menu_labels
        local_labels = _open_menu_labels(window, 1)
        assert "Play" not in local_labels and "Add to playlist…" in local_labels
        # The plugin group sits after the edit group and before the file group.
        assert local_labels.index("Edit info") < local_labels.index("PROBE")
        assert local_labels.index("PROBE") < local_labels.index("Open in Windows Explorer")
        assert local_labels[-3:] == ["Open in Windows Explorer", "Rename file…", "Delete file…"]
    finally:
        _shutdown(runtime)


def test_hidden_menu_entries_and_separators_take_no_height(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path)
    try:
        add_folder_tracks(runtime, tmp_path / "audio", 1)
        workspace = _workspace(runtime)
        window = _window(runtime)
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle(runtime)
        # A row without a file hides most of the menu: what is left starts at the top, one
        # entry right under the other, and the menu is as tall as they are.
        entries, menu_height = _open_menu_geometry(window, 2)
        shown = [entry for entry in entries if entry["visible"]]
        assert [entry["text"] for entry in shown if entry["text"]] == [
            "PROBE",
            "Link to a local track",
            "Get a better copy",
        ]
        assert all(entry["height"] == 0 for entry in entries if not entry["visible"])
        assert shown[0]["y"] == 0
        for above, below in pairwise(shown):
            assert below["y"] == above["y"] + above["height"]
        assert menu_height <= shown[-1]["y"] + shown[-1]["height"] + 2 * 4 + 2  # padding, border
        # With a file the same menu is taller, and still has no gap.
        full_entries, full_height = _open_menu_geometry(window, 1)
        assert full_height > menu_height
        full_shown = [entry for entry in full_entries if entry["visible"]]
        for above, below in pairwise(full_shown):
            assert below["y"] == above["y"] + above["height"]
    finally:
        _shutdown(runtime)


def _open_menu_geometry(
    window: QQuickWindow, row_number: int
) -> tuple[list[dict[str, Any]], float]:
    """Right-click a row; return each entry of the track menu (text, place) and the menu height."""
    row = cast(QQuickItem, _find(window, f"trackRow_{row_number}"))
    QTest.mouseClick(
        window,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
        row.mapToScene(row.boundingRect().center()).toPoint(),
    )
    QTest.qWait(100)
    menu = _menu(window)
    content = cast(QQuickItem, menu.property("contentItem"))
    entries = sorted(content.childItems()[0].childItems(), key=lambda item: item.y())
    found = [
        {
            "text": str(item.property("text") or ""),
            "visible": item.isVisible(),
            "y": item.y(),
            "height": item.height(),
        }
        for item in entries
    ]
    height = float(menu.property("height"))
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.qWait(50)
    return found, height


_KEEP_ALIVE: list[Any] = []


def _object(window: QQuickWindow, name: str) -> QObject:
    """Find a live QML object that is not an item (a menu, a menu entry) below the window."""
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        candidates = item.findChildren(QObject, name)
        # PySide drops the wrappers of the children with the wrapper of their parent.
        _KEEP_ALIVE.extend([item, candidates])
        for found in candidates:
            if shiboken6.isValid(found):
                return found
        pending.extend(item.childItems())
    raise AssertionError(f"no QML object named {name}")


def _menu(window: QQuickWindow) -> QObject:
    """Return the track context menu of the open list."""
    return _object(window, "trackContextMenu")


def _open_menu_labels(window: QQuickWindow, row_number: int) -> list[str]:
    """Right-click a row and return the visible entries of the menu, then close it."""
    row = cast(QQuickItem, _find(window, f"trackRow_{row_number}"))
    QTest.mouseClick(
        window,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
        row.mapToScene(row.boundingRect().center()).toPoint(),
    )
    QTest.qWait(100)
    content = cast(QQuickItem, _menu(window).property("contentItem"))
    # The children of the list are in creation order: the position gives the order of the menu.
    entries = sorted(content.childItems()[0].childItems(), key=lambda item: item.y())
    labels = [
        str(item.property("text"))
        for item in entries
        if item.property("text") and item.isVisible() and item.height() > 0
    ]
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.qWait(50)
    return labels


def test_a_plugin_column_is_in_the_picker_and_saved_like_the_others(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        options = _plugin_ui(workspace).property("columnOptions")
        assert options == [
            {"key": "ui_probe.status", "label": "Probe status", "plugin": "UI probe", "width": 112}
        ]
        ui = _plugin_ui(workspace)
        key = "ui_probe.status"
        # In a plugin list the column starts visible; in a local playlist it starts hidden.
        assert key not in ui.hiddenColumns(LIST_KIND, ui.tabColumns(LIST_KIND, 0))
        playlist_layout = {"order": ["title"], "hidden": [], "widths": {}}
        assert key in ui.hiddenColumns("playlist", playlist_layout)
        shown = ui.toggledColumns("playlist", playlist_layout, key)
        assert key not in ui.hiddenColumns("playlist", shown)
        assert key in shown["order"]
        hidden = ui.toggledColumns(LIST_KIND, ui.tabColumns(LIST_KIND, 0), key)
        ui.setTabColumns(LIST_KIND, hidden)
        assert key in ui.tabColumns(LIST_KIND, 1)["hidden"]
        workspace.resizeColumn(f"{LIST_KIND}:alpha", key, 140)
        assert ui.tabColumns(LIST_KIND, 2)["widths"][key] == 140
        saved = SettingsRepository(runtime.database).get_json(f"tabs.columns.{LIST_KIND}")
        assert saved["widths"][key] == 140
    finally:
        _shutdown(runtime)


def test_the_plugin_column_is_in_the_open_picker_menu(qapp, tmp_path: Path) -> None:
    runtime, _module = _start(tmp_path)
    try:
        add_folder_tracks(runtime, tmp_path / "audio", 1)
        workspace = _workspace(runtime)
        window = _window(runtime)
        workspace.openPluginTab(LIST_KIND, "alpha")
        _settle(runtime)
        _click(window, cast(QQuickItem, _find(window, "chooseColumnsButton")))
        QTest.qWait(80)
        item = _object(window, "columnOption_ui_probe.status")
        assert item.property("text") == "Probe status"
        assert item.property("hint") == "UI probe plugin"
        assert item.property("checked") is True
    finally:
        _shutdown(runtime)


def test_a_plugin_settings_page_is_a_tab_after_about_on_the_plugins_page(
    qapp, tmp_path: Path
) -> None:
    runtime, _module = _start(tmp_path)
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        # The page of the plugin: About first, then its Settings page as a tab (plan 138.5).
        cast(Any, workspace).pluginsView.openDetail(PLUGIN_ID)
        _settle(runtime)
        keys = ["about", "plugin:ui_probe.accounts"]
        tabs = [_find(window, f"settingsTab_{key}") for key in keys]
        assert all(tab is not None for tab in tabs)
        xs = [
            cast(QQuickItem, tab).mapToScene(cast(QQuickItem, tab).position()).x() for tab in tabs
        ]
        assert xs == sorted(xs)
        assert _find(window, "settingsTab_plugins") is None
        _click(window, cast(QQuickItem, _find(window, "settingsTab_plugin:ui_probe.accounts")))
        _settle(runtime)
        assert "hello from the backend" in _texts(window)
        # The running plugin shows as Running in the Plugins view.
        assert _view_row(workspace, PLUGIN_ID)["statusText"] == "Running"
    finally:
        _shutdown(runtime)


def test_the_readme_of_a_plugin_is_drawn_as_blocks_on_its_about_tab(qapp, tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    package = write_ui_plugin(plugins)
    (package / "README.md").write_text(
        "## Usage\n\nSee [the site](https://example.org) for more.\n\n"
        "- first item\n- second item\n",
        encoding="utf-8",
    )
    runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        cast(Any, workspace).pluginsView.openDetail(PLUGIN_ID)
        _settle(runtime)
        blocks = cast(Any, workspace).pluginsView.detail(PLUGIN_ID)["readmeBlocks"]
        assert [block["kind"] for block in blocks] == ["heading", "paragraph", "bullet", "bullet"]
        readme = cast(QQuickItem, _find(window, "pluginReadme"))
        texts = _block_texts(readme)
        # Each block is a Loader that shows its component: heading, paragraph with a link, bullets.
        assert "Usage" in texts
        assert 'See <a href="https://example.org">the site</a> for more.' in texts
        assert "first item" in texts and "second item" in texts
        assert not any("#" in text or "**" in text for text in texts)
    finally:
        _shutdown(runtime)


def test_a_failing_plugin_is_shown_failed_with_its_error(qapp, tmp_path: Path) -> None:
    data = tmp_path / "data"
    plugins = tmp_path / "plugins"
    package = write_ui_plugin(plugins)
    (package / "__init__.py").write_text(
        "def create(context):\n    raise RuntimeError('no network library')\n", encoding="utf-8"
    )
    paths = resolve_app_paths(data).ensure()
    database = Database(paths.database_path)
    database.migrate()
    PluginPreferences(SettingsRepository(database)).set_enabled(PLUGIN_ID, True)
    database.close()
    application = create_application(["mtee"])
    runtime = _build_runtime(
        application,
        AppOptions(data_dir=data, demo=False, scenario="explorer", plugin_dirs=(plugins,)),
    )
    assert runtime is not None
    try:
        workspace = _workspace(runtime)
        window = _window(runtime)
        row = _view_row(workspace, PLUGIN_ID)
        assert row["statusText"] == "Failed"
        assert "no network library" in row["error"]
        assert _find(window, "activity-ui_probe.main") is None
        # The switch of a failed plugin stays on: it is the user's choice.
        assert row["enabled"] is True
    finally:
        _shutdown(runtime)
