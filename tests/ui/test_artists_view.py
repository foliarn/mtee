"""The core Artists view: sidebar, artist page and the page header (plan 112, plan 139).

One runtime serves the module. The checks read the library as seeded; none changes an artist.
"""

from __future__ import annotations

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
from tests.ui.test_player_views import _find


@pytest.fixture(scope="module")
def view(qapp, tmp_path_factory, _module_monkeypatch):
    data_dir, tracks = seed(tmp_path_factory.mktemp("artists"))
    runtime = start(qapp, _module_monkeypatch, data_dir)
    workspace, root = ready(runtime)
    yield workspace, root, tracks
    stop(runtime)


@pytest.fixture(scope="module")
def _module_monkeypatch():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


def test_the_artists_activity_lists_every_artist_with_its_track_count(view) -> None:
    workspace, root, _tracks = view
    workspace.setActivity("artists")
    assert workspace.activity == "artists"
    assert wait_until(lambda: _find(root, "artistsPane") is not None)
    assert text(root, "artistCount") == "3 artists"
    assert _find(root, "artistRow_chase") is not None

    workspace.artistList.setFilterText("cam")
    assert wait_until(lambda: text(root, "artistCount") == "1 of 3 artists")
    assert _find(root, "artistRow_camo & krooked") is not None
    assert _find(root, "artistRow_chase") is None

    workspace.artistList.setFilterText("")
    assert wait_until(lambda: text(root, "artistCount") == "3 artists")


def test_the_artist_page_shows_its_cover_header_and_tracks_in_album_order(view) -> None:
    workspace, root, tracks = view
    workspace.openArtistPage("chase", "")
    assert active_tab(workspace) == "artist:chase"
    assert wait_until(lambda: text(root, "artistTitleText") == "Chase")
    assert text(root, "artistKind") == "Artist"
    assert text(root, "artistTrackCount") == "3 tracks"
    cover = _find(root, "artistCover")
    assert cover is not None

    # Without an artist image the cover is a mosaic of the tracks' artwork (plan 139.6).
    def covers() -> list[str]:
        value = cover.property("covers")
        value = value.toVariant() if hasattr(value, "toVariant") else value
        return [str(url) for url in (value or [])]

    assert wait_until(lambda: any(url.startswith("image://artwork/") for url in covers()))
    assert cover.property("source") == ""

    model = workspace.trackModelForTab("artist:chase", "artist", "chase", "index", True)
    assert wait_until(lambda: model.count == 3)
    # Album, then track number: "Alpha" 1/9 and 3 before "Brand New" 2.
    assert model.trackIds == [tracks["four"], tracks["two"], tracks["one"]]


def test_the_header_has_no_credit_actions_and_no_credit_text(view) -> None:
    workspace, root, _tracks = view
    workspace.openArtistPage("status", "")
    assert wait_until(lambda: text(root, "artistTrackCount") == "1 track")
    assert "from" not in text(root, "artistTrackCount")
    assert _find(root, "artistMoreButton") is None
    assert _find(root, "artistActionsMenu") is None


def test_play_and_shuffle_play_the_artist_in_album_order(view) -> None:
    workspace, _root, tracks = view
    workspace.openArtistPage("chase", "")
    model = workspace.trackModelForTab("artist:chase", "artist", "chase", "index", True)
    assert wait_until(lambda: model.count == 3)

    workspace.playArtistRows("chase", model.rows, False)
    assert workspace.playingId == tracks["four"]
    assert workspace._player.playing_source_value() == "artist:chase"

    workspace.playArtistRows("chase", model.rows, True)
    assert workspace.playingId in {tracks["four"], tracks["two"], tracks["one"]}
    assert workspace._player.playing_source_value() == "artist:chase"


def test_the_count_line_button_steps_the_order_and_names_it(view) -> None:
    workspace, root, _tracks = view
    workspace.setActivity("artists")
    assert wait_until(lambda: _find(root, "artistsPane") is not None)
    label = _find(root, "cycleButtonLabel")
    assert label is not None and label.property("text") == "A" + chr(0x2013) + "Z"
    assert workspace.artistList.sortMode == "name"

    click(root, label)
    assert wait_until(lambda: label.property("text") == "Z" + chr(0x2013) + "A")
    assert workspace.artistList.sortMode == "nameDesc"
    click(root, label)
    assert wait_until(lambda: label.property("text") == "Most tracks")
    assert workspace.artistList.sortMode == "mostTracks"
    model = workspace.artistList
    counts = [int(model.data(model.index(row, 0))["trackCount"]) for row in range(model.count)]
    assert counts == sorted(counts, reverse=True)
    click(root, label)
    assert wait_until(lambda: label.property("text") == "Fewest tracks")
    assert workspace.artistList.sortMode == "fewestTracks"
    # The plays orders follow (plan 139.4), then the cycle returns to A-Z.
    click(root, label)
    assert wait_until(lambda: label.property("text") == "Most played")
    assert workspace.artistList.sortMode == "mostPlayed"
    click(root, label)
    assert wait_until(lambda: label.property("text") == "Fewest played")
    assert workspace.artistList.sortMode == "fewestPlayed"
    click(root, label)
    assert wait_until(lambda: label.property("text") == "A" + chr(0x2013) + "Z")
    assert workspace.artistList.sortMode == "name"
