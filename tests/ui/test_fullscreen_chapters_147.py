"""The Tracklist card of the fullscreen player (plan 147, milestone A3).

A fake ``TrackChapters`` provider names the first track of a folder as having three entries; the
second entry is linked to the second track. The playing track and its position are switched by
overriding the player's answers, as the track list test does. The Tracklist card takes the Artist
card's slot for a track with entries; the Artist card stays for a track without them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtQuick import QQuickItem, QQuickWindow
from tests.helpers.ui_plugin import (
    click,
    find_item,
    find_items,
    settle,
    start_app,
    window_of,
    workspace_of,
)
from tests.ui.test_track_chapters_147 import _install_provider
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder

from mtee.app import _shutdown
from mtee.models.workspace_model import WorkspaceModel

_TRACKS = 3


def _start(tmp_path: Path) -> tuple[Any, QQuickWindow, WorkspaceModel, list[str]]:
    runtime = start_app(tmp_path / "data")
    window = window_of(runtime)
    workspace = workspace_of(runtime)
    root_id, ids = add_folder_tracks(runtime, tmp_path / "audio", _TRACKS)
    open_folder(runtime, root_id)
    settle(runtime)
    _install_provider(runtime, ids[0], ids[1])
    settle(runtime)
    return runtime, window, workspace, ids


def _play(runtime: Any, workspace: WorkspaceModel, track_id: str) -> None:
    """Make ``track_id`` the playing track, without any audio output."""
    player = cast(Any, workspace._player)
    track = dict(workspace.track(track_id))
    player.playing_id_value = lambda: track_id
    player.playing_track_value = lambda: track
    player.playbackChanged.emit()
    settle(runtime)


def _open_page_two(runtime: Any, qtbot: Any, workspace: WorkspaceModel) -> None:
    """Fullscreen on the second page, once its slide is over."""
    workspace.setFullscreen(True)
    workspace.setFullscreenPage(1)
    QCoreApplication.processEvents()
    player = find_item(window_of(runtime), "fullscreenPlayer")
    assert player is not None
    qtbot.waitUntil(lambda: player.property("progress") == 1.0, timeout=3000)
    settle(runtime)


def _is_within(item: QQuickItem, ancestor: QQuickItem) -> bool:
    current: QQuickItem | None = item
    while current is not None:
        if current is ancestor:
            return True
        current = current.parentItem()
    return False


def _card(window: QQuickWindow) -> QQuickItem:
    card = find_item(window, "fullscreenChaptersCard")
    assert card is not None
    return card


def _lines(window: QQuickWindow) -> list[QQuickItem]:
    """The visible entries of the Tracklist card, from the top down."""
    card = _card(window)
    found = [
        item
        for item in find_items(window, "chapterLine")
        if item.isVisible() and _is_within(item, card)
    ]
    return sorted(found, key=lambda item: item.mapToScene(QPointF(0, 0)).y())


def _wheel(window: QQuickWindow, item: QQuickItem, angle: int) -> None:
    point = item.mapToScene(item.boundingRect().center()).toPoint()
    event = QWheelEvent(
        QPointF(point),
        QPointF(window.mapToGlobal(point)),
        QPoint(0, 0),
        QPoint(0, angle),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QCoreApplication.sendEvent(window, event)
    QCoreApplication.processEvents()


def test_the_artist_card_stays_for_a_track_without_a_tracklist(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[2])
        _open_page_two(runtime, qtbot, workspace)
        artist = find_item(window, "fullscreenArtistCard")
        assert artist is not None and artist.isVisible()
        assert not _card(window).isVisible()
    finally:
        _shutdown(runtime)


def test_the_tracklist_card_takes_the_slot_of_the_artist_card(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        artist = find_item(window, "fullscreenArtistCard")
        card = _card(window)
        assert card.isVisible()
        assert artist is not None and not artist.isVisible()
        assert card.property("heading") == "Tracklist"
        assert card.property("width") == artist.property("width")
        assert card.property("height") == artist.property("height")
        assert card.property("x") == artist.property("x")
        assert card.property("y") == artist.property("y")
    finally:
        _shutdown(runtime)


def test_the_entries_of_the_playing_track_are_listed(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        lines = _lines(window)
        assert [line.property("title") for line in lines] == ["Intro", "Second", "Third"]
        assert [line.property("time") for line in lines] == ["0:00", "1:05", "1:02:05"]
        assert [line.property("linked") for line in lines] == [False, True, False]
    finally:
        _shutdown(runtime)


def test_the_current_entry_follows_the_position(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[0])
        player = cast(Any, workspace._player)
        player.position_value = lambda: 70.0
        player.positionChanged.emit()
        _open_page_two(runtime, qtbot, workspace)
        assert [line.property("current") for line in _lines(window)] == [False, True, False]

        player.position_value = lambda: 4000.0
        player.positionChanged.emit()
        settle(runtime)
        assert [line.property("current") for line in _lines(window)] == [False, False, True]
    finally:
        _shutdown(runtime)


def test_a_click_on_an_entry_seeks_to_its_start(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[0])
        player = cast(Any, workspace._player)
        seeks: list[float] = []
        player.seek = seeks.append
        _open_page_two(runtime, qtbot, workspace)

        click(window, _lines(window)[1])
        assert seeks == [65.0]
    finally:
        _shutdown(runtime)


def test_the_wheel_scrolls_the_list_and_never_changes_the_page(qapp, qtbot, tmp_path: Path) -> None:
    runtime, window, workspace, ids = _start(tmp_path)
    try:
        _play(runtime, workspace, ids[0])
        _open_page_two(runtime, qtbot, workspace)
        assert workspace.fullscreenPage == 1
        # Upwards: unconsumed, this would bring the player page back.
        _wheel(window, _lines(window)[0], 120)
        assert workspace.fullscreenPage == 1
    finally:
        _shutdown(runtime)
