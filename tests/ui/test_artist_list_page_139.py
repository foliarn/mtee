"""The Artists list page of plan 139.5: rows, sorts, likes, Liked chip, artwork, search, opening.

One runtime serves the module, on a seeded synthetic library ("Chase" 3 tracks, "Status" 1,
"Camo & Krooked" 1). Likes are set through the profile service, as the row heart does; nothing is
written to a file but the seeded library.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.helpers.ui_plugin import click
from tests.ui.artists_support import (
    active_tab,
    ready,
    seed,
    settle,
    start,
    stop,
    text,
    wait_until,
)
from tests.ui.test_player_views import _find, _visible


@pytest.fixture(scope="module")
def _module_monkeypatch():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


@pytest.fixture(scope="module")
def view(qapp, tmp_path_factory, _module_monkeypatch):
    data_dir, _tracks = seed(tmp_path_factory.mktemp("artist-list-page"))
    runtime = start(qapp, _module_monkeypatch, data_dir)
    workspace, root = ready(runtime)
    yield workspace, root
    stop(runtime)


def _open_page(workspace: Any, root: Any) -> None:
    workspace.openArtistList()
    assert wait_until(lambda: active_tab(workspace) == "artistList")
    assert wait_until(lambda: _find(root, "artistListRow_chase") is not None)


def _order(workspace: Any) -> int:
    """The row of "chase" in the page's list (0 is the first row)."""
    return int(cast(Any, workspace).artistListPage().rowForKey("chase"))


def test_the_page_opens_as_an_editor_tab_with_its_heading(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    assert _find(root, "artistListView") is not None
    assert text(root, "artistListSummary") == "3 artists"


def test_rows_show_the_name_the_track_count_and_the_plays(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    assert _find(root, "artistListRow_status") is not None
    assert text(root, "artistListTracks_chase") == "3"
    assert text(root, "artistListPlays_chase") == "0"
    assert text(root, "artistListTracks_status") == "1"


def test_clicking_the_tracks_header_sorts_most_then_fewest_tracks(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    header = _find(root, "artistListHeader_tracks")
    assert header is not None
    typed = cast(Any, workspace)

    click(root, header)
    assert wait_until(lambda: typed.artistListPage().sortMode == "mostTracks")
    assert _order(workspace) == 0

    click(root, header)
    assert wait_until(lambda: typed.artistListPage().sortMode == "fewestTracks")
    assert _order(workspace) > 0

    # Back to the A-Z order for the tests that follow.
    typed.artistListPage().setSortMode("name")
    assert wait_until(lambda: typed.artistListPage().sortMode == "name")


def test_the_heart_of_a_row_likes_the_artist(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    typed = cast(Any, workspace)
    heart = _find(root, "artistListLike_chase")
    assert heart is not None
    click(root, heart)
    assert wait_until(
        lambda: (
            "chase" in typed._artist_profiles.profiles()
            and typed._artist_profiles.profiles()["chase"].liked
        )
    )


def test_the_liked_chip_keeps_the_liked_artists_only(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    chip = _find(root, "artistListLiked")
    assert chip is not None
    click(root, chip)
    assert wait_until(lambda: text(root, "artistListSummary") == "1 of 3 artists")
    assert _find(root, "artistListRow_chase") is not None
    assert _find(root, "artistListRow_status") is None

    click(root, chip)
    assert wait_until(lambda: text(root, "artistListSummary") == "3 artists")
    assert _find(root, "artistListRow_status") is not None

    cast(Any, workspace)._artist_profiles.set_liked("chase", False)


def test_the_artwork_switch_shows_the_grid_and_the_list_switch_returns(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    artwork = _find(root, "artistListArtworkButton")
    assert artwork is not None
    click(root, artwork)
    assert wait_until(lambda: _visible(root, "artistListGrid"))
    assert _find(root, "artistListTile_chase") is not None
    assert not _visible(root, "artistListRows")

    listing = _find(root, "artistListListButton")
    assert listing is not None
    click(root, listing)
    assert wait_until(lambda: _visible(root, "artistListRows"))
    assert not _visible(root, "artistListGrid")


def test_the_search_filters_the_rows(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    button = _find(root, "artistListSearchButton")
    assert button is not None
    click(root, button)
    field = _find(root, "artistListSearchField")
    assert field is not None
    field.forceActiveFocus()
    settle(50)
    for letter in "stat":
        QTest.keyClick(root, getattr(Qt.Key, f"Key_{letter.upper()}"))
    settle(50)
    assert wait_until(lambda: text(root, "artistListSummary") == "1 of 3 artists")
    assert _find(root, "artistListRow_status") is not None
    assert _find(root, "artistListRow_chase") is None

    cast(Any, workspace).artistListPage().setFilterText("")
    assert wait_until(lambda: text(root, "artistListSummary") == "3 artists")
    QTest.keyClick(root, Qt.Key.Key_Escape)
    settle(50)


def test_a_row_click_opens_the_artist_tab(view) -> None:
    workspace, root = view
    _open_page(workspace, root)
    row = _find(root, "artistListRow_status")
    assert row is not None
    click(root, row)
    assert wait_until(lambda: active_tab(workspace) == "artist:status")


def test_play_artist_plays_the_artist_tracks_read_off_the_page(view, monkeypatch) -> None:
    workspace, _root = view
    typed = cast(Any, workspace)
    calls: list[tuple[str, list[Any], bool]] = []
    original = typed.playArtistRows
    monkeypatch.setattr(
        typed, "playArtistRows", lambda key, rows, shuffled: calls.append((key, rows, shuffled))
    )
    try:
        typed.playArtist("chase", True)
        assert wait_until(lambda: len(calls) == 1)
    finally:
        monkeypatch.setattr(typed, "playArtistRows", original)
    key, rows, shuffled = calls[0]
    assert key == "chase"
    assert shuffled is True
    assert len(rows) == 3
    assert all(row.get("id") for row in rows)
    settle(20)
