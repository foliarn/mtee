"""The availability chips in the real window (plans 125.3 and 145).

The sample plugin provides the track of its HTTP server, which is not on this computer, and its
``TrackAvailability`` marks it remote. The chips All / On this PC / Only on the server show only
while the sample runs; the meta line counts what is hidden and the remote row has a cloud. Without
a plugin nothing of it is drawn.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PySide6.QtQuick import QQuickWindow
from tests.helpers.ui_plugin import (
    click,
    find_item,
    find_items,
    need_item,
    settle,
    start_app,
    visible_texts,
    window_of,
    workspace_of,
)
from tests.plugins.test_contract import SAMPLE
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder, row_item

from mtee.app import _Runtime, _shutdown
from mtee.models.availability_filter import SETTING_AVAILABILITY_MODE
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.settings_repository import SettingsRepository

_LOCAL_COUNT = 2


def _served_track(runtime: _Runtime) -> str:
    """Store the sample's track served over HTTP, and return its track identifier."""
    assert runtime.plugins is not None
    record = next(item for item in runtime.plugins.plugins if item.plugin_id == SAMPLE.plugin_id)
    service = cast(Any, record.service)
    return str(service.provide_tracks(b"not really audio", 3_000_000)["sample-url-track"])


def _playlist_with(runtime: _Runtime, workspace: WorkspaceModel, track_ids: list[str]) -> str:
    """Create a local playlist holding ``track_ids`` and open it; return its identifier."""
    playlists = cast(Any, workspace).playlistModel
    playlists.create("Mix", "", track_ids)
    settle(runtime)
    identity = next(item["id"] for item in playlists._playlists if item["name"] == "Mix")
    workspace.openPlaylist(identity)
    settle(runtime)
    return str(identity)


def _note_shown(window: QQuickWindow, count: int) -> bool:
    return any(f"{count} hidden" in text for text in visible_texts(window))


def test_the_chips_filter_the_remote_track_and_the_note_counts_it(qapp, tmp_path: Path) -> None:
    runtime = start_app(tmp_path / "data", (SAMPLE.folder,), (SAMPLE.plugin_id,))
    try:
        workspace = cast(WorkspaceModel, workspace_of(runtime))
        window = window_of(runtime)
        assert workspace.availabilityProvided is True
        served = _served_track(runtime)
        _root_id, local = add_folder_tracks(runtime, tmp_path / "audio", _LOCAL_COUNT)
        _playlist_with(runtime, workspace, [served, *local])

        # All is chosen at first: three rows, no note, and the remote row has its cloud.
        assert workspace.availabilityMode == "all"
        assert need_item(window, "availabilityChip_all").isVisible()
        assert row_item(window, 3) is not None
        assert not _note_shown(window, 1)
        clouds = find_items(window, "trackRemoteIcon")
        assert [cloud.isVisible() for cloud in clouds].count(True) == 1  # only the remote row

        click(window, need_item(window, "availabilityChip_local"))
        settle(runtime)
        assert workspace.availabilityMode == "local"
        stored = SettingsRepository(runtime.database).get_json(SETTING_AVAILABILITY_MODE)
        assert stored == "local"
        assert row_item(window, 3) is None and row_item(window, 2) is not None
        assert _note_shown(window, 1)

        click(window, need_item(window, "availabilityChip_remote"))
        settle(runtime)
        assert workspace.availabilityMode == "remote"
        assert row_item(window, 1) is not None and row_item(window, 2) is None
        assert _note_shown(window, _LOCAL_COUNT)

        click(window, need_item(window, "availabilityChip_all"))
        settle(runtime)
        assert row_item(window, 3) is not None
        assert not _note_shown(window, 1)
    finally:
        _shutdown(runtime)


def test_the_old_setting_is_gone_from_the_library_page(qapp, tmp_path: Path) -> None:
    runtime = start_app(tmp_path / "data", (SAMPLE.folder,), (SAMPLE.plugin_id,))
    try:
        workspace = cast(WorkspaceModel, workspace_of(runtime))
        window = window_of(runtime)
        workspace.openSettings()
        settle(runtime)
        workspace.setSettingsPageForGroup(workspace.activeGroup, "library")
        settle(runtime)
        assert find_item(window, "hideNotOnDeviceSetting") is None
    finally:
        _shutdown(runtime)


def test_without_a_provider_the_chips_are_absent_and_the_rows_stay(qapp, tmp_path: Path) -> None:
    runtime = start_app(tmp_path / "data")
    try:
        workspace = cast(WorkspaceModel, workspace_of(runtime))
        window = window_of(runtime)
        assert workspace.availabilityProvided is False
        root_id, _local = add_folder_tracks(runtime, tmp_path / "audio", _LOCAL_COUNT)
        open_folder(runtime, root_id)
        settle(runtime)
        assert row_item(window, _LOCAL_COUNT) is not None
        chip = find_item(window, "availabilityChip_all")
        assert chip is None or not chip.isVisible()
        cloud = find_item(window, "trackRemoteIcon")
        assert cloud is None or not cloud.isVisible()
        assert not _note_shown(window, 1)
    finally:
        _shutdown(runtime)
