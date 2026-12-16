"""A folder added right after the start is announced to the plugins when its scan ends (plan 147).

The list of library folders read at start can come back after ``addRoot`` and replace the
workspace's map of folders; the end of the new folder's scan must still reach ``LibraryScanned``.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from pytestqt.qtbot import QtBot
from tests.helpers.ui_plugin import plugin_ui_of, start_app, workspace_of

from mtee.app import _shutdown


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 800)


def test_a_folder_added_at_start_is_announced_when_scanned(tmp_path: Path, qtbot: QtBot) -> None:
    music = tmp_path / "music"
    _write_wav(music / "mix" / "one.wav")
    runtime = start_app(tmp_path / "data")
    try:
        workspace: Any = workspace_of(runtime)
        plugin_ui = plugin_ui_of(workspace)
        announced: list[Path] = []
        plugin_ui.library_scanned = announced.append
        finished: list[str] = []
        workspace.scanFinished.connect(lambda root_id, *_: finished.append(root_id))
        root_id = workspace.addRoot(str(music))
        qtbot.waitUntil(lambda: root_id in finished, timeout=30000)
        qtbot.waitUntil(lambda: bool(announced), timeout=5000)
        assert announced == [Path(str(music))]
    finally:
        _shutdown(runtime)
