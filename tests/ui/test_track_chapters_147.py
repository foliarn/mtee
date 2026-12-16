"""The tracklist of a track in the track list, in the real window (plan 147, A2).

A fake ``TrackChapters`` provider names the first track of a folder as having three entries; the
second entry is linked to the second track. The chevron shows only for that track, unfolds its
entries, a click seeks the playing track or plays the track from the entry, the current entry is
highlighted, and a right-click on a linked entry opens the menu of its track. Without a provider
no chevron is drawn at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import (
    click,
    find_item,
    find_items,
    settle,
    start_app,
    window_of,
    workspace_of,
)
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder, row_item

from mtee.app import _shutdown
from mtee.models.workspace_model import WorkspaceModel
from mtee.plugins.api import Chapter

_TRACKS = 3


class _Provider:
    """Names ``first`` as having three entries; the second one is the track ``second``."""

    def __init__(self, first: str, second: str) -> None:
        self.first = first
        self.second = second

    def has_chapters(self, track_ids: Any) -> set[str]:
        return {track_id for track_id in track_ids if track_id == self.first}

    def chapters(self, track_id: str) -> list[Chapter]:
        if track_id != self.first:
            return []
        return [
            Chapter(0.0, "Intro", "", ""),
            Chapter(65.0, "Second", "Example DJ", self.second),
            Chapter(3725.0, "Third", "", ""),
        ]


def _install_provider(runtime: Any, first: str, second: str) -> None:
    """Make the running ChaptersModel read ``_Provider``, and drop what it answered before."""
    model = cast(Any, runtime.engine.rootContext().contextProperty("chapters"))
    assert model is not None
    model._registry._providers = [("test_chapters", _Provider(first, second))]
    model.invalidate()
    settle(runtime)


def _row_of(window: QQuickWindow, track_id: str) -> QQuickItem:
    for number in range(1, _TRACKS + 1):
        row = row_item(window, number)
        if row is not None and cast(dict, row.property("track")).get("id") == track_id:
            return row
    raise AssertionError(f"no row of track {track_id}")


def _chevron(window: QQuickWindow, track_id: str) -> QQuickItem:
    item = find_item(window, f"trackChapters_{track_id}")
    assert item is not None, "no tracklist toggle for this track"
    return item


def _visible_lines(window: QQuickWindow) -> list[QQuickItem]:
    """The visible entries from the top down (find_items does not keep their order)."""
    found = [item for item in find_items(window, "chapterLine") if item.isVisible()]
    return sorted(found, key=lambda item: item.mapToScene(QPointF(0, 0)).y())


def _click_line(window: QQuickWindow, line: QQuickItem, button: Qt.MouseButton) -> None:
    point = line.mapToScene(line.boundingRect().center()).toPoint()
    QTest.mouseClick(window, button, Qt.KeyboardModifier.NoModifier, point)
    QTest.qWait(30)


def _start(tmp_path: Path, provider: bool) -> tuple[Any, QQuickWindow, WorkspaceModel, list[str]]:
    runtime = start_app(tmp_path / "data")
    window = window_of(runtime)
    workspace = workspace_of(runtime)
    root_id, ids = add_folder_tracks(runtime, tmp_path / "audio", _TRACKS)
    open_folder(runtime, root_id)
    settle(runtime)
    if provider:
        _install_provider(runtime, ids[0], ids[1])
    settle(runtime)
    return runtime, window, workspace, ids


def test_the_toggle_is_hidden_without_a_tracklist(qapp, tmp_path: Path) -> None:
    runtime, window, _workspace, ids = _start(tmp_path, provider=False)
    try:
        assert not _chevron(window, ids[0]).isVisible()
        assert not _visible_lines(window)
    finally:
        _shutdown(runtime)


def test_the_toggle_shows_only_for_the_track_with_entries_and_unfolds_them(
    qapp, tmp_path: Path
) -> None:
    runtime, window, _workspace, ids = _start(tmp_path, provider=True)
    try:
        assert _chevron(window, ids[0]).isVisible()
        assert not _chevron(window, ids[2]).isVisible()
        row_before = _row_of(window, ids[0]).height()
        assert row_before == _row_of(window, ids[2]).height()

        click(window, _chevron(window, ids[0]))
        settle(runtime)
        lines = _visible_lines(window)
        assert [line.property("title") for line in lines] == ["Intro", "Second", "Third"]
        assert [line.property("time") for line in lines] == ["0:00", "1:05", "1:02:05"]
        assert [line.property("linked") for line in lines] == [False, True, False]
        assert _row_of(window, ids[0]).height() > row_before

        click(window, _chevron(window, ids[0]))
        settle(runtime)
        assert not _visible_lines(window)
        assert _row_of(window, ids[0]).height() == row_before
    finally:
        _shutdown(runtime)


def test_the_entry_of_the_playing_track_is_highlighted_and_seeks(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path, provider=True)
    try:
        player = cast(Any, workspace._player)
        seeks: list[float] = []
        player.seek = seeks.append
        playing = {"id": ids[0]}
        player.playing_id_value = lambda: playing["id"]
        player.position_value = lambda: 70.0
        player.playbackChanged.emit()
        player.positionChanged.emit()
        click(window, _chevron(window, ids[0]))
        settle(runtime)

        lines = _visible_lines(window)
        assert [line.property("current") for line in lines] == [False, True, False]

        player.position_value = lambda: 4000.0
        player.positionChanged.emit()
        settle(runtime)
        lines = _visible_lines(window)
        assert [line.property("current") for line in lines] == [False, False, True]

        _click_line(window, lines[1], Qt.MouseButton.LeftButton)
        assert seeks == [65.0]
    finally:
        _shutdown(runtime)


def test_an_entry_of_another_track_plays_it_from_the_entry(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path, provider=True)
    try:
        player = cast(Any, workspace._player)
        seeks: list[float] = []
        player.seek = seeks.append
        started: list[tuple[Any, ...]] = []
        player.play_queue_with_rows_at = lambda *arguments: started.append(arguments)
        click(window, _chevron(window, ids[0]))
        settle(runtime)

        _click_line(window, _visible_lines(window)[1], Qt.MouseButton.LeftButton)
        assert seeks == []
        assert len(started) == 1
        order, index, _source, _title, _rows, start = started[0]
        assert order[index] == ids[0]
        assert start == 65.0
    finally:
        _shutdown(runtime)


def test_a_right_click_on_a_linked_entry_opens_the_menu_of_its_track(qapp, tmp_path: Path) -> None:
    runtime, window, _workspace, ids = _start(tmp_path, provider=True)
    try:
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        lines = _visible_lines(window)
        menu = window.findChild(QObject, "chapterContextMenu")
        assert menu is not None

        # The first entry names no track: no menu.
        _click_line(window, lines[0], Qt.MouseButton.RightButton)
        assert menu.property("opened") is not True

        _click_line(window, lines[1], Qt.MouseButton.RightButton)
        assert menu.property("opened") is True
        assert menu.property("trackId") == ids[1]
        QTest.keyClick(window, Qt.Key.Key_Escape)
    finally:
        _shutdown(runtime)


class _ShorterProvider(_Provider):
    """The same tracklist after a plugin removed its middle entry (plan 148)."""

    def chapters(self, track_id: str) -> list[Chapter]:
        return [chapter for chapter in super().chapters(track_id) if chapter.title != "Second"]


def test_an_open_tracklist_is_read_again_when_a_plugin_refreshes(qapp, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path, provider=True)
    try:
        click(window, _chevron(window, ids[0]))
        settle(runtime)
        assert len(_visible_lines(window)) == 3
        model = cast(Any, runtime.engine.rootContext().contextProperty("chapters"))
        model._registry._providers = [("test_chapters", _ShorterProvider(ids[0], ids[1]))]
        cast(Any, workspace).pluginUi.refresh()
        settle(runtime)
        assert [line.property("title") for line in _visible_lines(window)] == ["Intro", "Third"]
    finally:
        _shutdown(runtime)
