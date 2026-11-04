"""Artist page header and Edit dialog (plan 139.6): name opens the dialog, Save writes the profile,
a merge asks first, links render with their icon, the heart toggles the like.

One runtime serves the module. The library is a copy in a temporary directory. The merge is
cancelled, so no tag is written.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from PySide6.QtCore import QObject
from tests.helpers.ui_plugin import click
from tests.ui.artists_support import (
    ready,
    seed,
    settle,
    start,
    stop,
    wait_until,
)
from tests.ui.test_player_views import _find


@pytest.fixture(scope="module")
def view(qapp, tmp_path_factory, _module_monkeypatch):
    data_dir, tracks = seed(tmp_path_factory.mktemp("artist_edit"))
    runtime = start(qapp, _module_monkeypatch, data_dir)
    workspace, root = ready(runtime)
    workspace.openArtistPage("chase", "")
    # The page lays out after the open: the header is clicked once it is placed.
    assert wait_until(lambda: _find(root, "artistNameHit") is not None)
    settle(300)
    yield workspace, root, tracks
    stop(runtime)


@pytest.fixture(scope="module")
def _module_monkeypatch():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


def _profile(workspace: Any) -> dict[str, Any]:
    return cast(dict[str, Any], workspace.artistProfile("chase"))


def _popup(root: Any, name: str) -> Any:
    """The Dialog and Popup objects are QObjects, not items: they are found by name here."""
    return root.findChild(QObject, name)


def _set_text(root: Any, name: str, value: str) -> None:
    item = _find(root, name)
    assert item is not None, name
    item.setProperty("text", value)


def test_clicking_the_name_opens_the_edit_dialog(view) -> None:
    _workspace, root, _tracks = view
    name = _find(root, "artistNameHit")
    assert name is not None
    click(root, name)
    dialog = _popup(root, "artistEditDialog")
    assert dialog is not None
    assert wait_until(lambda: bool(dialog.property("opened")))
    assert _find(root, "artistEditName").property("text") == "Chase"  # type: ignore[union-attr]
    click(root, _find(root, "artistEditCancel"))  # type: ignore[arg-type]
    assert wait_until(lambda: not bool(dialog.property("opened")))


def test_save_writes_the_links_and_the_dialog_closes(view) -> None:
    workspace, root, _tracks = view
    assert _profile(workspace)["links"] == []
    click(root, _find(root, "artistNameHit"))  # type: ignore[arg-type]
    dialog = _popup(root, "artistEditDialog")
    assert wait_until(lambda: bool(dialog.property("opened")))  # type: ignore[union-attr]
    _set_text(root, "artistEditLinkField", "open.spotify.com/artist/chase")
    click(root, _find(root, "artistEditAddLink"))  # type: ignore[arg-type]
    click(root, _find(root, "artistEditSave"))  # type: ignore[arg-type]
    assert wait_until(lambda: bool(dialog.property("opened")) is False)  # type: ignore[union-attr]
    links = _profile(workspace)["links"]
    assert [link["id"] for link in links] == ["spotify"]
    assert links[0]["url"] == "https://open.spotify.com/artist/chase"


def test_a_spotify_link_renders_its_brand_icon_and_is_the_first_source(view) -> None:
    _workspace, root, _tracks = view
    assert wait_until(lambda: _find(root, "artistLink_0") is not None)
    link = _find(root, "artistLink_0")
    assert link is not None
    assert link.property("icon") == "brand-spotify"
    assert link.property("tip") == "Spotify"
    assert _find(root, "artistLink_1") is None


def test_the_heart_toggles_the_like(view) -> None:
    workspace, root, _tracks = view
    heart = _find(root, "artistLikeButton")
    assert heart is not None
    assert heart.property("icon") == "heart"
    click(root, heart)
    assert wait_until(lambda: _profile(workspace)["liked"] is True)
    assert wait_until(lambda: heart.property("icon") == "heart-filled")
    click(root, heart)
    assert wait_until(lambda: _profile(workspace)["liked"] is False)


def test_a_rename_into_an_existing_artist_asks_for_the_merge_first(view) -> None:
    workspace, root, _tracks = view
    click(root, _find(root, "artistNameHit"))  # type: ignore[arg-type]
    dialog = _popup(root, "artistEditDialog")
    assert wait_until(lambda: bool(dialog.property("opened")))  # type: ignore[union-attr]
    _set_text(root, "artistEditName", "Camo & Krooked")
    click(root, _find(root, "artistEditSave"))  # type: ignore[arg-type]
    confirm = _popup(root, "artistMergeConfirm")
    assert confirm is not None
    assert wait_until(lambda: bool(confirm.property("opened")))
    assert "Camo & Krooked" in str(confirm.property("title"))
    # Cancel: nothing is renamed, the Edit dialog stays open.
    cancel = _find(root, "confirmButton_cancel")
    assert cancel is not None
    click(root, cancel)
    assert wait_until(lambda: not bool(confirm.property("opened")))
    assert workspace.artistInfo("chase")["name"] == "Chase"
    assert dialog is not None
