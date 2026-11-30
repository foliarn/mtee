"""A plugin's Profile section shows under the Profile page, in the live window (plan 143 G)."""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.helpers.ui_plugin import (
    find_item,
    need_item,
    settle,
    start_app,
    visible_texts,
    window_of,
    workspace_of,
)

import mtee.plugins
from mtee.app import _shutdown

PLUGIN_ID = "profile_probe"

_MANIFEST = """
from mtee.plugins.api import PluginManifest

MANIFEST = PluginManifest(
    plugin_id="profile_probe",
    title="Profile probe",
    description="Shows one Profile section.",
    version="1.0.0",
    api_version=1,
    factory="mtee.plugins.profile_probe:create",
    uses_network=False,
)
"""

_PLUGIN = """
from pathlib import Path

from PySide6.QtCore import Property, QObject

from mtee.plugins.api import ProfileSection

HERE = Path(__file__).parent


class Backend(QObject):
    @Property(str, constant=True)
    def account(self):
        return "Account of the probe"


class Service:
    def __init__(self, context):
        self.backend = Backend()

    def contributions(self):
        return [ProfileSection("account", "Probe account", HERE / "section.qml",
                               backend=self.backend)]

    def unload(self):
        pass


def create(context):
    return Service(context)
"""

_SECTION_QML = """
import QtQuick
import Mtee

Column {
    property var workspace
    property var backend
    objectName: "probeSectionPage"
    Text {
        objectName: "probeSectionText"
        text: backend ? backend.account : "no backend"
        color: Theme.textPrimary
    }
}
"""


@pytest.fixture(autouse=True)
def restore_plugin_path() -> Iterator[None]:
    """A test that loads the plugin leaves the import path and modules as it found them."""
    before = list(mtee.plugins.__path__)
    yield
    mtee.plugins.__path__[:] = before
    for name in [key for key in sys.modules if key.startswith(f"mtee.plugins.{PLUGIN_ID}")]:
        del sys.modules[name]


def _write_plugin(folder: Path) -> None:
    package = folder / PLUGIN_ID
    package.mkdir(parents=True)
    (package / "manifest.py").write_text(textwrap.dedent(_MANIFEST), encoding="utf-8")
    (package / "__init__.py").write_text(textwrap.dedent(_PLUGIN), encoding="utf-8")
    (package / "section.qml").write_text(textwrap.dedent(_SECTION_QML), encoding="utf-8")


def test_a_running_plugin_shows_its_block_on_the_profile_page(qapp, tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    _write_plugin(plugins)
    runtime = start_app(tmp_path / "data", (plugins,), (PLUGIN_ID,))
    try:
        window = window_of(runtime)
        workspace_of(runtime).openProfile()
        settle(runtime)
        block = need_item(window, f"profileSection_{PLUGIN_ID}")
        assert block.isVisible()
        texts = visible_texts(window)
        assert "Probe account" in texts
        assert "Account of the probe" in texts
        assert find_item(window, "probeSectionText") is not None
    finally:
        _shutdown(runtime)


def test_a_plugin_that_is_not_running_adds_no_block(qapp, tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    _write_plugin(plugins)
    runtime = start_app(tmp_path / "data", (plugins,), ())
    try:
        window = window_of(runtime)
        workspace_of(runtime).openProfile()
        settle(runtime)
        assert find_item(window, f"profileSection_{PLUGIN_ID}") is None
        assert "Probe account" not in visible_texts(window)
    finally:
        _shutdown(runtime)
