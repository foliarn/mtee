"""The "Export playlist to" submenu of the playlist menu (plan 147, A4), in the live window.

A plugin adds a ``PlaylistExportTarget``; the menu of a playlist lists it after "Export…". The
entry is absent without a target, and folders and Liked tracks never list it.
"""

from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import Q_ARG, QObject, Qt
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from tests.ui.test_player_views import _find, _UiPlayerBackend
from tests.ui.test_playlists_window_132 import _menu_ids, _right_click
from tests.ui.track_list_fixtures import invoke_slot

from mtee.app import _build_runtime, _shutdown, create_application
from mtee.cli import AppOptions
from mtee.domain.metadata import MetadataSnapshot, TechnicalInfo
from mtee.domain.tracks import SourceRevision
from mtee.models.playlists_model import PlaylistsModel
from mtee.models.plugin_ui_model import _Owned
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.library_repository import LibraryRepository
from mtee.plugins.api import PlaylistExportTarget


def _export_to_ids(root: QQuickWindow) -> list[str]:
    return [item for item in _menu_ids(root) if item.startswith("exportTo")]


def test_the_export_to_submenu_lists_the_targets_and_runs_the_chosen_one(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("mtee.app.MpvBackend", lambda: _UiPlayerBackend())
    application = create_application(["mtee"])
    runtime = _build_runtime(application, AppOptions(data_dir=tmp_path / "data"))
    assert runtime is not None
    root = runtime.engine.rootObjects()[0]
    assert isinstance(root, QQuickWindow)
    root.resize(1440, 900)
    workspace = cast(WorkspaceModel, runtime.workspace)
    playlists = cast(PlaylistsModel, workspace.playlistModel)
    library = LibraryRepository(runtime.database)
    try:
        audio = tmp_path / "audio"
        audio.mkdir()
        record = library.add_root(audio)
        source = audio / "one.wav"
        source.write_bytes(b"RIFF" + b"\x00" * 64)
        track = library.upsert_location(
            record["id"],
            source.name,
            source,
            SourceRevision.observe(source),
            MetadataSnapshot(
                title=("One",), artist=("Test",), technical=TechnicalInfo(duration_us=1_000_000)
            ),
            0,
        )
        workspace.setActivity("playlists")
        playlists.createFolder("Mixes", "")
        qtbot.waitUntil(lambda: len(cast(list[Any], playlists.folders)) == 1, timeout=5000)
        folder = cast(list[dict[str, Any]], playlists.folders)[0]["id"]
        playlists.create("Night drive", folder, [track])
        qtbot.waitUntil(lambda: len(playlists._playlists) == 1, timeout=5000)
        identity = playlists._playlists[0]["id"]
        qtbot.waitUntil(lambda: not playlists._pending and not playlists._current_job, timeout=5000)
        playlists.toggleFolder(folder)
        qtbot.waitUntil(lambda: not playlists._pending and not playlists._current_job, timeout=5000)
        qtbot.waitUntil(lambda: _find(root, "navRow_" + identity) is not None, timeout=5000)

        # No export target: the playlist menu has "Export…" and no "Export playlist to".
        _right_click(root, "navRow_" + identity)
        qtbot.waitUntil(lambda: "export" in _menu_ids(root), timeout=5000)
        assert _export_to_ids(root) == []
        _close(root)

        # A plugin target appears in the menu, labelled as the plugin named it.
        calls: list[tuple[str, str]] = []
        ui = cast(Any, workspace.pluginUi)
        ui._export_targets["fake_plugin.rekordbox"] = _Owned(
            "fake_plugin",
            "Fake plugin",
            PlaylistExportTarget(
                target_id="rekordbox",
                label="Rekordbox",
                run=lambda playlist_id: calls.append(("rekordbox", playlist_id)),
            ),
        )
        ui.changed.emit()
        assert {"id": "fake_plugin.rekordbox", "label": "Rekordbox"} in list(ui.exportTargets)

        _right_click(root, "navRow_" + identity)
        qtbot.waitUntil(lambda: "exportTo" in _menu_ids(root), timeout=5000)
        assert _export_to_ids(root) == ["exportTo", "exportTo:fake_plugin.rekordbox"]
        assert _menu_ids(root).index("exportTo") == _menu_ids(root).index("export") + 1
        _close(root)

        # Choosing the target runs it with the playlist id of the menu.
        menu = cast(QObject, root.findChild(QObject, "playlistsContextMenu"))
        assert menu is not None
        assert invoke_slot(menu, "triggered", Q_ARG(str, "exportTo:fake_plugin.rekordbox"))
        assert calls == [("rekordbox", identity)]

        # Folders and Liked tracks keep their menus.
        _right_click(root, "navRow_" + folder)
        qtbot.waitUntil(lambda: "newPlaylist" in _menu_ids(root), timeout=5000)
        assert _export_to_ids(root) == []
        _close(root)

        _right_click(root, "navRow_liked")
        qtbot.waitUntil(lambda: "cover" in _menu_ids(root), timeout=5000)
        assert _menu_ids(root) == ["play", "enqueue", "cover"]
        _close(root)
    finally:
        _shutdown(runtime)


def _close(root: QQuickWindow) -> None:
    QTest.keyClick(root, Qt.Key.Key_Escape)
    QTest.qWait(50)
