"""Drops on the rows of a plugin's sidebar section (plan 149, C5), in the live window.

A tiny plugin, ``drop_probe``, declares a section with ``drop_keys``. A QML item with a matching
``Drag.keys`` and a ``dragPayload`` is dragged over a row with Qt's internal drag: the row lights up
while the drag hovers it, and the drop calls ``on_drop(row_id, payload)``. A drag with
another key (a track drag of MTEE) and a drop on a group row do nothing.
"""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCore import QCoreApplication, QMetaObject, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from tests.helpers.ui_plugin import find_item, settle, start_app, window_of, workspace_of

from mtee.app import _shutdown
from mtee.models.workspace_model import WorkspaceModel

PLUGIN_ID = "drop_probe"
_MANIFEST = """
from mtee.plugins.api import PluginManifest

MANIFEST = PluginManifest(
    plugin_id="drop_probe",
    title="Drop probe",
    description="Declares a sidebar section that takes drops.",
    version="1.0.0",
    api_version=1,
    factory="mtee.plugins.drop_probe:create",
)
"""

_PLUGIN = """
from mtee.plugins.api import PluginRowsModel, SidebarSection

DROPS = []


class Service:
    def __init__(self, context):
        self.rows = PluginRowsModel([
            {"id": "alpha", "name": "Alpha"},
            {"id": "group", "name": "A group", "kind": "group"},
        ])

    def contributions(self):
        return [
            SidebarSection(
                "lists", "Drop probe", "playlists", self.rows,
                drop_keys=("drop_probe.item",),
                on_drop=lambda row_id, payload: DROPS.append((row_id, payload)),
            ),
        ]

    def unload(self):
        pass


def create(context):
    return Service(context)
"""

# A drag source: an item with the drag keys and a payload, moved and dropped from Python.
_SOURCE = """
import QtQuick
Item {
    width: 20
    height: 20
    property string dragPayload: "%(payload)s"
    Drag.keys: ["%(key)s"]
    function begin() { Drag.active = true }
    function finish() { Drag.drop(); Drag.active = false }
}
"""


@pytest.fixture(autouse=True)
def restore_plugin_path() -> Iterator[None]:
    """A test that loads the probe plugin leaves the import path and modules as it found them."""
    import mtee.plugins

    before = list(mtee.plugins.__path__)
    yield
    mtee.plugins.__path__[:] = before
    for name in [key for key in sys.modules if key.startswith(f"mtee.plugins.{PLUGIN_ID}")]:
        del sys.modules[name]


def _start(tmp_path: Path) -> Any:
    plugins = tmp_path / "plugins"
    package = plugins / PLUGIN_ID
    package.mkdir(parents=True)
    (package / "manifest.py").write_text(textwrap.dedent(_MANIFEST), encoding="utf-8")
    (package / "__init__.py").write_text(textwrap.dedent(_PLUGIN), encoding="utf-8")
    runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
    workspace = cast(WorkspaceModel, workspace_of(runtime))
    workspace.setActivity("playlists")
    settle(runtime)
    return runtime


def _drops() -> list[Any]:
    return list(sys.modules[f"mtee.plugins.{PLUGIN_ID}"].DROPS)


def _drag_over(
    runtime: Any, window: QQuickWindow, target: QQuickItem, key: str, payload: str
) -> tuple[QQuickItem, bool]:
    """Drag an item with ``key`` over ``target``; return the source and whether the row lit up."""
    # The component is parented to the window: it must outlive this function, or the item it made
    # is deleted with it.
    component = QQmlComponent(runtime.engine, window)
    component.setData((_SOURCE % {"key": key, "payload": payload}).encode(), QUrl())
    source = cast(QQuickItem, component.create())
    assert source is not None, component.errors()
    QQmlEngine.setObjectOwnership(source, QQmlEngine.ObjectOwnership.CppOwnership)
    source.setParentItem(window.contentItem())
    centre = target.mapToScene(target.boundingRect().center())
    source.setX(centre.x() - 10)
    source.setY(centre.y() - 10)
    QMetaObject.invokeMethod(source, "begin")  # type: ignore[arg-type]
    QCoreApplication.processEvents()
    source.setX(centre.x() - 9)
    QCoreApplication.processEvents()
    lit = target.property("dropTarget") is True
    return source, lit


def _finish(runtime: Any, source: QQuickItem) -> None:
    QMetaObject.invokeMethod(source, "finish")  # type: ignore[arg-type]
    settle(runtime)
    source.setParentItem(cast(Any, None))


def test_a_drag_with_a_section_key_lights_the_row_and_drops_on_on_drop(
    qapp, tmp_path: Path
) -> None:
    runtime = _start(tmp_path)
    try:
        window = window_of(runtime)
        row = cast(QQuickItem, find_item(window, "pluginRow_alpha"))
        assert row is not None
        target = cast(QQuickItem, find_item(window, "pluginRowDrop_alpha"))
        assert target is not None and target.property("enabled") is True

        source, lit = _drag_over(runtime, window, row, "drop_probe.item", "transition-7")
        assert lit is True
        _finish(runtime, source)

        assert _drops() == [("alpha", "transition-7")]
        assert row.property("dropTarget") is False
    finally:
        _shutdown(runtime)


def test_a_drag_with_another_key_is_ignored(qapp, tmp_path: Path) -> None:
    runtime = _start(tmp_path)
    try:
        window = window_of(runtime)
        row = cast(QQuickItem, find_item(window, "pluginRow_alpha"))
        assert row is not None

        # A track drag of MTEE carries "mtee-tracks": the row neither lights up nor takes it.
        source, lit = _drag_over(runtime, window, row, "mtee-tracks", "track-1")
        assert lit is False
        _finish(runtime, source)

        assert _drops() == []
    finally:
        _shutdown(runtime)


def test_a_group_row_takes_no_drop(qapp, tmp_path: Path) -> None:
    runtime = _start(tmp_path)
    try:
        window = window_of(runtime)
        group = cast(QQuickItem, find_item(window, "pluginRow_group"))
        assert group is not None
        drop_area = cast(QQuickItem, find_item(window, "pluginRowDrop_group"))
        assert drop_area is not None and drop_area.property("enabled") is False

        source, lit = _drag_over(runtime, window, group, "drop_probe.item", "transition-7")
        assert lit is False
        _finish(runtime, source)

        assert _drops() == []
    finally:
        _shutdown(runtime)
