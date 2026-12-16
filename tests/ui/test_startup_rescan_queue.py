"""The start-up re-scan runs one folder at a time, each after the previous scan finished (plan 150).

The scans are held at their first file read until the test releases them, so the order of the
queue can be observed without timing races.
"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt
from tests.ui.test_incremental_scan_and_scroll import _QuietBackend, _write_wav

from mtee.app import _build_runtime, _shutdown
from mtee.cli import parse_arguments
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository


def test_resume_scans_one_root_at_a_time_and_skips_a_removed_root(
    qapp, qtbot, tmp_path: Path, monkeypatch
) -> None:
    data_dir = tmp_path / "isolated app data"
    database = Database(data_dir / "mtee.sqlite3")
    database.migrate()
    repository = LibraryRepository(database)
    root_ids: list[str] = []
    for name in ("first", "second", "third"):
        folder = tmp_path / "library" / name
        for index in range(2):
            _write_wav(folder / f"track-{index}.wav")
        root_ids.append(str(repository.add_root(folder)["id"]))
    database.close()
    first, second, third = root_ids

    backend = _QuietBackend()
    monkeypatch.setattr("mtee.app.MpvBackend", lambda: backend)
    # The start-up timer must not fire during the test: the test calls resumeRoots itself.
    monkeypatch.setattr("mtee.app.STARTUP_RESCAN_DELAY_MS", 60_000)
    runtime = _build_runtime(qapp, parse_arguments(["--data-dir", str(data_dir)]))
    assert runtime is not None
    workspace = runtime.workspace
    assert isinstance(workspace, WorkspaceModel)

    gate = threading.Event()
    started: list[str] = []
    finished: list[str] = []
    finished_before_start: dict[str, list[str]] = {}

    # Direct connection: the list is updated in the scan thread, before the queue advances.
    workspace.scanFinished.connect(
        lambda root_id, *_arguments: finished.append(root_id), Qt.ConnectionType.DirectConnection
    )
    original_start = workspace._start_root_scan

    def recording_start(root_id: str, *, quiet: bool) -> str:
        assert quiet, "the start-up re-scan is always quiet"
        started.append(root_id)
        finished_before_start[root_id] = list(finished)
        return original_start(root_id, quiet=quiet)

    monkeypatch.setattr(workspace, "_start_root_scan", recording_start)
    original_read = workspace._reader.read

    def held_read(path: Path):
        # Every scan waits here until the test opens the gate (bounded, so a failure cannot hang).
        gate.wait(10)
        return original_read(path)

    monkeypatch.setattr(workspace._reader, "read", held_read)

    try:
        workspace.resumeRoots()
        qtbot.waitUntil(lambda: len(started) == 1, timeout=10_000)
        # The first folder is being scanned and is held: no other folder has started.
        assert started == [first]
        assert finished == []

        # A folder removed while the queue waits is skipped.
        workspace.removeRoot(third)

        gate.set()
        qtbot.waitUntil(lambda: finished == [first, second], timeout=10_000)
        assert runtime.jobs.wait_for_done(10_000)
        qtbot.wait(50)

        assert started == [first, second]
        assert finished_before_start[first] == []
        assert finished_before_start[second] == [first]
    finally:
        gate.set()
        _shutdown(runtime)


def test_a_delayed_resume_after_shutdown_starts_nothing(qapp, tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "isolated app data"
    database = Database(data_dir / "mtee.sqlite3")
    database.migrate()
    folder = tmp_path / "library" / "only"
    _write_wav(folder / "track.wav")
    LibraryRepository(database).add_root(folder)
    database.close()

    backend = _QuietBackend()
    monkeypatch.setattr("mtee.app.MpvBackend", lambda: backend)
    monkeypatch.setattr("mtee.app.STARTUP_RESCAN_DELAY_MS", 60_000)
    runtime = _build_runtime(qapp, parse_arguments(["--data-dir", str(data_dir)]))
    assert runtime is not None
    workspace = runtime.workspace
    assert isinstance(workspace, WorkspaceModel)
    started: list[str] = []
    monkeypatch.setattr(
        workspace, "_start_root_scan", lambda root_id, *, quiet: started.append(root_id) or ""
    )
    _shutdown(runtime)

    # The start-up timer fires after shutdown began: no scan, no error.
    workspace.resumeRoots()
    workspace._resume_queue = [str(root) for root in workspace._roots_by_id]
    workspace._start_next_resume()
    assert started == []
