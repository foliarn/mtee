"""Plugin pages and LibraryTracks tabs in the live window (plan 143, E1).

A tiny plugin, ``library_probe``, asks for its own page in Plugins with ``open_plugin_page`` and
shows its tracks in the local folder view with a ``LibraryTracks`` tab. Its tracks are the ids the
test sets on the plugin's service, so the test decides which library and source tracks it lists.
"""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtQuick import QQuickItem, QQuickWindow
from tests.helpers.ui_plugin import find_item as _find
from tests.helpers.ui_plugin import find_items as _find_all
from tests.helpers.ui_plugin import plugin_ui_of as _plugin_ui
from tests.helpers.ui_plugin import settle as _settle
from tests.helpers.ui_plugin import start_app
from tests.helpers.ui_plugin import visible_texts as _texts
from tests.helpers.ui_plugin import window_of as _window
from tests.helpers.ui_plugin import workspace_of as _workspace
from tests.ui.track_list_fixtures import add_folder_tracks, open_folder

import mtee.plugins
from mtee.app import _Runtime, _shutdown
from mtee.domain.source_tracks import SourceTrack
from mtee.models.workspace_model import WorkspaceModel

PLUGIN_ID = "library_probe"
SHELF_KIND = "library_probe.shelf"
PAGE_KEY = "plugin:library_probe.accounts"

_MANIFEST = """
from mtee.plugins.api import PluginManifest

MANIFEST = PluginManifest(
    plugin_id="library_probe",
    title="Library probe",
    description="Opens its own page and shows tracks in the folder view.",
    version="1.0.0",
    api_version=1,
    factory="mtee.plugins.library_probe:create",
    uses_network=False,
)
"""

_SETTINGS_QML = """
import QtQuick
import Mtee

Column {
    property var workspace
    property var backend
    objectName: "libraryProbePage"
    Text { text: "Probe accounts"; color: Theme.textPrimary }
}
"""

_PLUGIN = """
from pathlib import Path

from mtee.domain.source_tracks import SourceTrack
from mtee.plugins.api import LibraryTracks, SettingsPage, TabHeader, TabKind

HERE = Path(__file__).parent


class Service:
    def __init__(self, context):
        self.context = context
        self.ids = []

    def _track_ids(self, ref):
        return list(self.ids)

    def contributions(self):
        return [
            SettingsPage("accounts", "Accounts", HERE / "settings.qml"),
            TabKind(
                "library_probe.shelf",
                lambda ref: "Shelf " + ref,
                LibraryTracks(self._track_ids),
                header=lambda ref: TabHeader("Shelf " + ref, "Probe shelf", "", "", "2 tracks"),
            ),
        ]

    def unload(self):
        pass


def create(context):
    return Service(context)
"""


def write_library_probe(folder: Path) -> Path:
    """Write the ``library_probe`` package into ``folder`` and return its directory."""
    package = folder / PLUGIN_ID
    package.mkdir(parents=True)
    (package / "manifest.py").write_text(textwrap.dedent(_MANIFEST), encoding="utf-8")
    (package / "__init__.py").write_text(textwrap.dedent(_PLUGIN), encoding="utf-8")
    (package / "settings.qml").write_text(textwrap.dedent(_SETTINGS_QML), encoding="utf-8")
    return package


@pytest.fixture(autouse=True)
def restore_plugin_path() -> Iterator[None]:
    """A test that loads the plugin leaves the import path and modules as it found them."""
    before = list(mtee.plugins.__path__)
    yield
    mtee.plugins.__path__[:] = before
    for name in [key for key in sys.modules if key.startswith(f"mtee.plugins.{PLUGIN_ID}")]:
        del sys.modules[name]


def _start(tmp_path: Path) -> _Runtime:
    plugins = tmp_path / "plugins"
    write_library_probe(plugins)
    return start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))


def _context(runtime: _Runtime) -> Any:
    plugin = next(p for p in runtime.plugins.plugins if p.plugin_id == PLUGIN_ID)  # type: ignore[union-attr]
    return plugin.service


def _visible(window: QQuickWindow, name: str) -> bool:
    item = _find(window, name)
    return item is not None and cast(QQuickItem, item).isVisible()


def _folder_view(window: QQuickWindow) -> QQuickItem:
    """The list view of the active tab: the one object named trackListView that is shown."""
    shown = [item for item in _find_all(window, "trackListView") if item.isVisible()]
    assert len(shown) == 1, f"expected one shown track list, found {len(shown)}"
    return shown[0]


def test_open_plugin_page_opens_the_page_on_its_settings_tab(qapp, tmp_path: Path) -> None:
    runtime = _start(tmp_path)
    try:
        window = _window(runtime)
        _context(runtime).context.open_plugin_page("accounts")
        _settle(runtime)
        assert _visible(window, "libraryProbePage")
        assert not _visible(window, "pluginAbout")
    finally:
        _shutdown(runtime)


def test_open_plugin_page_with_an_empty_tab_opens_about(qapp, tmp_path: Path) -> None:
    runtime = _start(tmp_path)
    try:
        window = _window(runtime)
        context = _context(runtime).context
        context.open_plugin_page("accounts")
        _settle(runtime)
        context.open_plugin_page("")
        _settle(runtime)
        assert _visible(window, "pluginAbout")
        assert not _visible(window, "libraryProbePage")
    finally:
        _shutdown(runtime)


def test_open_plugin_page_with_an_unknown_tab_opens_about_and_logs(
    qapp, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = _start(tmp_path)
    try:
        window = _window(runtime)
        _context(runtime).context.open_plugin_page("nope")
        _settle(runtime)
        assert _visible(window, "pluginAbout")
        assert "open_plugin_page refused 'nope'" in caplog.text
        assert _plugin_ui(_workspace(runtime)).takePageRequest(PLUGIN_ID) == ""
    finally:
        _shutdown(runtime)


def test_a_library_tab_has_the_folder_view_with_its_tracks_and_sorts(qapp, tmp_path: Path) -> None:
    runtime = _start(tmp_path)
    try:
        window = _window(runtime)
        workspace = cast(WorkspaceModel, _workspace(runtime))
        root_id, track_ids = add_folder_tracks(runtime, tmp_path / "audio", 2)
        open_folder(runtime, root_id)
        _settle(runtime)
        folder = _folder_view(window)
        assert folder.property("isPluginList") is False and folder.property("isPlaylist") is False

        service = _context(runtime)
        source = service.context.track_sources.upsert(
            [
                SourceTrack(
                    source_key="remote-1",
                    title="Remote one",
                    artists=("Remote",),
                    duration_us=1_000_000,
                )
            ]
        )
        service.ids = [*track_ids, source["remote-1"]]
        workspace.openPluginTab(SHELF_KIND, "shelf")
        _settle(runtime)

        view = _folder_view(window)
        # The same view a local folder tab uses: a folder list, not a plugin list.
        assert view.objectName() == folder.objectName() == "trackListView"
        assert view.property("isPluginList") is False
        assert view.property("isPlaylist") is False
        assert view.property("isLibraryList") is True
        assert _find(window, "trackRow_1") is not None
        assert _find(window, "trackRow_3") is not None
        assert _find(window, "trackRow_4") is None
        assert set(view.property("orderedIds")) == set(service.ids)
        assert "Probe shelf" in _texts(window) and "Shelf shelf" in _texts(window)

        tab_id = f"{SHELF_KIND}:shelf"
        workspace.setSort(tab_id, "title")
        _settle(runtime)
        ascending = list(view.property("orderedIds"))
        workspace.setSort(tab_id, "title")
        _settle(runtime)
        descending = list(view.property("orderedIds"))
        assert descending == list(reversed(ascending))
    finally:
        _shutdown(runtime)
