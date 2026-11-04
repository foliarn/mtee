"""Opening the folder or artist search grows the field to the left (plan 139.7).

The search field is the first child of the toolbar, so the buttons to its right keep their
place: the List, Choose columns and More buttons do not move when the field opens.

Kept in its own file: each UI test file runs one runtime at a time.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from PySide6.QtCore import QPointF, Qt
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from tests.ui.artists_support import ready, seed, settle, start, stop
from tests.ui.test_player_views import _find


def _scene_x(root: QQuickWindow, name: str) -> float:
    item = _find(root, name)
    assert item is not None and item.isVisible(), f"{name} is not visible"
    return cast(QQuickItem, item).mapToScene(QPointF(0, 0)).x()


def _click(root: QQuickWindow, name: str) -> None:
    item = _find(root, name)
    assert item is not None and item.isVisible(), f"{name} is not visible"
    point = cast(QQuickItem, item).mapToScene(cast(QQuickItem, item).boundingRect().center())
    QTest.mouseClick(root, Qt.MouseButton.LeftButton, pos=point.toPoint())
    settle(20)


def _assert_buttons_stay_when_search_opens(root: QQuickWindow, search_button: str) -> None:
    buttons = ("chooseColumnsButton", "moreButton")
    before = {name: _scene_x(root, name) for name in buttons}
    _click(root, search_button)
    # The field grows over the 190 ms width animation.
    QTest.qWait(400)
    settle(20)
    field = _find(root, search_button.replace("Button", "Field"))
    assert field is not None and field.isVisible()
    after = {name: _scene_x(root, name) for name in buttons}
    assert after == before


def test_opening_the_folder_search_does_not_move_the_toolbar_buttons(
    qapp, monkeypatch, tmp_path: Path
) -> None:
    data_dir, ids = seed(tmp_path)
    runtime = start(qapp, monkeypatch, data_dir)
    try:
        workspace, root = ready(runtime)
        workspace.openFolder(f"root:{ids['root']}")
        settle(100)
        _assert_buttons_stay_when_search_opens(root, "folderSearchButton")
    finally:
        stop(runtime)


def test_opening_the_artist_search_does_not_move_the_toolbar_buttons(
    qapp, monkeypatch, tmp_path: Path
) -> None:
    data_dir, _ids = seed(tmp_path)
    runtime = start(qapp, monkeypatch, data_dir)
    try:
        workspace, root = ready(runtime)
        workspace.openArtistPage("chase", "")
        settle(100)
        _assert_buttons_stay_when_search_opens(root, "folderSearchButton")
    finally:
        stop(runtime)
