"""The right-click menu of a tracklist entry, with the plugin actions of the entry (plan 148, C3).

A fake ``TrackChapters`` provider names the first track of a folder as having three entries, the
second one linked to the second track; each entry carries its index as ``ref``. A fake plugin
registers one ``ChapterAction``. The row tracklist and the fullscreen card show the same menus:
a linked entry opens the TrackMenu of its track, with the action first; an unlinked entry opens
an ActionMenu of the action alone; an unlinked entry without an action opens nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QObject, Qt
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import (
    click,
    find_item,
    find_items,
    plugin_ui_of,
    settle,
    start_app,
    window_of,
    workspace_of,
)
from tests.plugins.test_chapters_contract import _Record
from tests.ui.test_fullscreen_chapters_147 import _lines, _open_page_two, _play
from tests.ui.test_track_chapters_147 import _chevron, _click_line, _visible_lines
from tests.ui.test_track_menu_130 import _entries, _labels
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder

from mtee.app import _shutdown
from mtee.models.workspace_model import WorkspaceModel
from mtee.plugins.api import Chapter, ChapterAction
from mtee.plugins.loader import PluginStatus

_TRACKS = 3
_ACTION = "Remove from tracklist"


class _Provider:
    """Names ``first`` as having three entries, the second linked to ``second``; refs 0, 1, 2."""

    def __init__(self, first: str, second: str) -> None:
        self.first = first
        self.second = second

    def has_chapters(self, track_ids: Any) -> set[str]:
        return {track_id for track_id in track_ids if track_id == self.first}

    def chapters(self, track_id: str) -> list[Chapter]:
        if track_id != self.first:
            return []
        return [
            Chapter(0.0, "Intro", "", "", ref="0"),
            Chapter(65.0, "Second", "Example DJ", self.second, ref="1"),
            Chapter(3725.0, "Third", "", "", ref="2"),
        ]


def _start(tmp_path: Path) -> tuple[Any, QQuickWindow, WorkspaceModel, list[str]]:
    runtime = start_app(tmp_path / "data")
    window = window_of(runtime)
    workspace = workspace_of(runtime)
    root_id, ids = add_folder_tracks(runtime, tmp_path / "audio", _TRACKS)
    open_folder(runtime, root_id)
    settle(runtime)
    model = cast(Any, runtime.engine.rootContext().contextProperty("chapters"))
    model._registry._providers = [("test_chapters", _Provider(ids[0], ids[1]))]
    model.invalidate()
    settle(runtime)
    return runtime, window, workspace, ids


def _register(runtime: Any, workspace: WorkspaceModel, runs: list[tuple[Any, ...]] | None) -> None:
    """Register the fake plugin's action (or none, when ``runs`` is None), as a plugin would."""
    actions: list[Any] = []
    if runs is not None:
        actions.append(
            ChapterAction(
                "remove_entry",
                _ACTION,
                lambda track_id, index, chapter: runs.append((track_id, index, chapter)),
            )
        )
    plugin_ui_of(workspace).register(cast(Any, [_Record("probe", PluginStatus.RUNNING, actions)]))
    settle(runtime)


def _menu(window: QQuickWindow, name: str) -> QObject:
    menu = window.findChild(QObject, name)
    assert menu is not None, f"no menu named {name}"
    return menu


def _find_entry(menu: QObject, label: str) -> QQuickItem:
    for item in _entries(menu):
        if item.property("text") == label:
            return item
    raise AssertionError(f"no item {label!r} in the menu")


def _right_click(window: QQuickWindow, line: QQuickItem) -> None:
    _click_line(window, line, Qt.MouseButton.RightButton)


def _assert_run(runs: list[tuple[Any, ...]], track_id: str, index: int, ref: str) -> None:
    assert len(runs) == 1
    run_track, run_index, chapter = runs[0]
    assert run_track == track_id
    assert run_index == index
    assert isinstance(chapter, Chapter)
    assert chapter.ref == ref


# --- the row tracklist -----------------------------------------------------------------------


def test_an_unlinked_entry_with_an_action_opens_a_menu_of_the_action(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        runs: list[tuple[Any, ...]] = []
        _register(runtime, workspace, runs)
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        lines = _visible_lines(window)
        track_menu = _menu(window, "chapterContextMenu")
        action_menu = _menu(window, "chapterActionMenu")

        _right_click(window, lines[0])
        assert action_menu.property("opened") is True
        assert track_menu.property("opened") is not True
        assert _labels(action_menu) == [_ACTION]

        click(window, _find_entry(action_menu, _ACTION))
        settle(runtime)
        _assert_run(runs, ids[0], 0, "0")
        assert action_menu.property("opened") is False
    finally:
        _shutdown(runtime)


def test_a_linked_entry_opens_the_track_menu_with_the_action_first(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        runs: list[tuple[Any, ...]] = []
        _register(runtime, workspace, runs)
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        track_menu = _menu(window, "chapterContextMenu")
        action_menu = _menu(window, "chapterActionMenu")

        _right_click(window, _visible_lines(window)[1])
        assert track_menu.property("opened") is True
        assert action_menu.property("opened") is not True
        assert track_menu.property("trackId") == ids[1]
        labels = _labels(track_menu)
        assert labels[0] == _ACTION
        assert "Add to queue" in labels
        assert labels.index(_ACTION) < labels.index("Add to queue")

        click(window, _find_entry(track_menu, _ACTION))
        settle(runtime)
        _assert_run(runs, ids[0], 1, "1")
        assert track_menu.property("opened") is False
    finally:
        _shutdown(runtime)


def test_an_unlinked_entry_without_an_action_opens_no_menu(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _register(runtime, workspace, None)
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        _right_click(window, _visible_lines(window)[0])
        assert _menu(window, "chapterActionMenu").property("opened") is not True
        assert _menu(window, "chapterContextMenu").property("opened") is not True
    finally:
        _shutdown(runtime)


def test_a_linked_entry_without_an_action_opens_the_track_menu_alone(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _register(runtime, workspace, None)
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        track_menu = _menu(window, "chapterContextMenu")
        _right_click(window, _visible_lines(window)[1])
        assert track_menu.property("opened") is True
        assert _ACTION not in _labels(track_menu)
        assert "Add to queue" in _labels(track_menu)
        QTest.keyClick(window, Qt.Key.Key_Escape)
    finally:
        _shutdown(runtime)


# --- the fullscreen card ---------------------------------------------------------------------


def test_fullscreen_unlinked_entry_with_an_action_runs_it(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        runs: list[tuple[Any, ...]] = []
        _register(runtime, workspace, runs)
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        action_menu = _menu(window, "fullscreenChapterActionMenu")

        _right_click(window, _lines(window)[0])
        assert action_menu.property("opened") is True
        assert _menu(window, "fullscreenChapterMenu").property("opened") is not True

        click(window, _find_entry(action_menu, _ACTION))
        settle(runtime)
        _assert_run(runs, ids[0], 0, "0")
        assert action_menu.property("opened") is False
    finally:
        _shutdown(runtime)


def test_fullscreen_linked_entry_opens_the_track_menu_with_the_action_first(
    qapp, qtbot, tmp_path: Path
) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        runs: list[tuple[Any, ...]] = []
        _register(runtime, workspace, runs)
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        track_menu = _menu(window, "fullscreenChapterMenu")

        _right_click(window, _lines(window)[1])
        assert track_menu.property("opened") is True
        assert track_menu.property("trackId") == ids[1]
        labels = _labels(track_menu)
        assert labels[0] == _ACTION
        assert "Add to queue" in labels

        click(window, _find_entry(track_menu, _ACTION))
        settle(runtime)
        _assert_run(runs, ids[0], 1, "1")
        assert track_menu.property("opened") is False
    finally:
        _shutdown(runtime)


def test_fullscreen_unlinked_entry_without_an_action_opens_no_menu(
    qapp, qtbot, tmp_path: Path
) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _register(runtime, workspace, None)
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        assert len(find_items(window, "fullscreenChaptersCard")) == 1
        _right_click(window, _lines(window)[0])
        assert _menu(window, "fullscreenChapterActionMenu").property("opened") is not True
        assert _menu(window, "fullscreenChapterMenu").property("opened") is not True
        assert find_item(window, "fullscreenChaptersCard") is not None
    finally:
        _shutdown(runtime)
