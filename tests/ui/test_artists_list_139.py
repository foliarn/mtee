"""The Artists sidebar of plan 139.4: the title opens the list page, the liked hearts and filter.

One runtime serves the module. The likes are set through the profile service of the runtime,
as the list page will set them; the library is the seeded one, and nothing is written to a file.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from tests.helpers.ui_plugin import click
from tests.ui.artists_support import (
    active_tab,
    ready,
    seed,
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
    data_dir, tracks = seed(tmp_path_factory.mktemp("artists-list"))
    runtime = start(qapp, _module_monkeypatch, data_dir)
    workspace, root = ready(runtime)
    yield workspace, root, tracks
    stop(runtime)


def test_clicking_the_artists_title_opens_the_artist_list_tab(view) -> None:
    workspace, root, _tracks = view
    workspace.setActivity("artists")
    assert wait_until(lambda: _find(root, "artistsPane") is not None)
    title = _find(root, "paneHeaderTitle")
    assert title is not None
    click(root, title)
    assert wait_until(lambda: active_tab(workspace) == "artistList")
    assert any(tab["id"] == "artistList" for group in workspace.groups for tab in group["tabs"])


def test_the_liked_heart_shows_only_on_liked_rows_and_the_filter_hides_the_rest(view) -> None:
    workspace, root, _tracks = view
    workspace.setActivity("artists")
    assert wait_until(lambda: _find(root, "artistRow_chase") is not None)
    typed = cast(Any, workspace)
    assert not _visible(root, "artistLiked_chase")

    typed._artist_profiles.set_liked("chase", True)
    assert wait_until(lambda: _visible(root, "artistLiked_chase"))
    assert not _visible(root, "artistLiked_status")

    heart = _find(root, "artistLikedFilter")
    assert heart is not None
    click(root, heart)
    assert wait_until(lambda: workspace.artistList.likedOnly is True)
    assert wait_until(lambda: text(root, "artistCount") == "1 of 3 artists")
    assert _find(root, "artistRow_chase") is not None
    assert _find(root, "artistRow_status") is None

    click(root, heart)
    assert wait_until(lambda: text(root, "artistCount") == "3 artists")
    assert _find(root, "artistRow_status") is not None

    typed._artist_profiles.set_liked("chase", False)
    assert wait_until(lambda: not _visible(root, "artistLiked_chase"))


def test_every_artist_list_shares_one_saved_sort(view) -> None:
    workspace, root, _tracks = view
    typed = cast(Any, workspace)
    other = typed.new_artist_list_model()
    typed.artistList.setSortMode("mostTracks")
    assert other.sortMode == "mostTracks"
    other.setSortMode("mostPlayed")
    assert typed.artistList.sortMode == "mostPlayed"
    assert wait_until(lambda: text(root, "cycleButtonLabel") == "Most played")
    typed.artistList.setSortMode("name")
    assert other.sortMode == "name"
