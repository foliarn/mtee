"""Tags and name of a track a plugin provides: edited through the plugin (plan 144 W3b).

A plugin that offers ``write_tags`` makes the info fields of its tracks editable; Save sends the
changed fields to the plugin. A plugin that offers ``rename`` renames the track through it. Without
the hooks the tags stay read-only and the rename is refused, as before.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from mtee.domain.metadata_edit import EDITABLE_METADATA_FIELDS
from mtee.domain.source_tracks import SourceTrack
from mtee.models.metadata_editor_model import MetadataEditorModel
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.persistence.workspace_repository import WorkspaceRepository
from mtee.services.jobs import JobService
from mtee.services.metadata_writer import MetadataEditService
from mtee.services.track_sources import SourceWriteError

PLUGIN = "remote"
PROVIDER = "MTEE Remote"


def _track() -> SourceTrack:
    return SourceTrack(
        "item-1",
        "Track One",
        artists=("Ann",),
        album="Album",
        track_number=3,
        duration_us=215_000_000,
        format="flac",
        file_name="Track One.flac",
        folder="Album",
    )


class FakeTags:
    """The plugin side of the editor and the workspace: records the calls it gets."""

    def __init__(self, *, write: bool = True, rename: bool = True, fail: str = "") -> None:
        self.write_enabled = write
        self.rename_enabled = rename
        self.fail = fail
        self.writes: list[tuple[str, str, dict[str, str | None]]] = []
        self.renames: list[tuple[str, str, str]] = []

    def supports_write_tags(self, plugin_id: str) -> bool:
        return self.write_enabled

    def supports_rename(self, plugin_id: str) -> bool:
        return self.rename_enabled

    def write_tags(self, plugin_id: str, source_key: str, changes: Any) -> None:
        if self.fail:
            raise SourceWriteError(self.fail)
        self.writes.append((plugin_id, source_key, dict(changes)))

    def rename(self, plugin_id: str, source_key: str, new_name: str) -> None:
        self.renames.append((plugin_id, source_key, new_name))


class _NoWriter:
    """The file writer: a source track never reaches it."""

    def inspect(self, _track_id: str) -> Any:
        raise AssertionError("a source track is never inspected")

    def save(self, *_args: Any) -> Any:
        raise AssertionError("a source track is saved through its plugin")


def _wait(jobs: JobService) -> None:
    deadline = time.monotonic() + 5
    while jobs.active_count() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        QTest.qWait(5)
    QCoreApplication.processEvents()
    QTest.qWait(20)
    QCoreApplication.processEvents()


def _fields(editor: MetadataEditorModel) -> dict[str, dict[str, Any]]:
    return {field["key"]: field for field in cast(list[dict[str, Any]], editor.infoFields)}


def _database(tmp_path: Path) -> tuple[Database, str]:
    database = Database(tmp_path / "tags.sqlite3")
    database.migrate()
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [_track()])
    return database, keys["item-1"]


def _library(database: Database) -> LibraryRepository:
    library = LibraryRepository(database)
    library.set_running_source_plugins([PLUGIN], titles={PLUGIN: PROVIDER})
    return library


def _editor(
    qapp: Any, database: Database, track_id: str, tags: FakeTags | None
) -> tuple[MetadataEditorModel, JobService]:
    jobs = JobService(qapp, max_thread_count=1)
    editor = MetadataEditorModel(
        _library(database),
        cast(MetadataEditService, _NoWriter()),
        jobs,
        lambda: [track_id],
    )
    if tags is not None:
        editor.attach_source_tags(tags)
    return editor, jobs


def test_the_fields_of_a_track_are_editable_when_the_plugin_writes_tags(
    qapp: Any, tmp_path: Path
) -> None:
    database, track_id = _database(tmp_path)
    editor, jobs = _editor(qapp, database, track_id, FakeTags())
    fields = _fields(editor)
    assert set(fields) == set(EDITABLE_METADATA_FIELDS)
    assert fields["title"]["editable"] is True and fields["title"]["reason"] == ""
    assert fields["album"]["editable"] is True
    assert fields["artist"]["editable"] is False
    assert fields["artist"]["reason"]
    assert fields["title"]["value"] == "Track One"
    jobs.shutdown(1_000)
    database.close()


def test_without_the_hook_the_fields_stay_read_only(qapp: Any, tmp_path: Path) -> None:
    database, track_id = _database(tmp_path)
    editor, jobs = _editor(qapp, database, track_id, FakeTags(write=False))
    for field in _fields(editor).values():
        assert field["editable"] is False
        assert field["reason"] == f"Provided by {PROVIDER}"
    jobs.shutdown(1_000)
    database.close()


def test_save_sends_the_changed_fields_to_the_plugin(qapp: Any, tmp_path: Path) -> None:
    database, track_id = _database(tmp_path)
    tags = FakeTags()
    editor, jobs = _editor(qapp, database, track_id, tags)
    editor.stageField("title", "Renamed song")
    editor.stageField("album", "")
    assert tags.writes == []

    editor.saveChanges()
    _wait(jobs)

    assert tags.writes == [(PLUGIN, "item-1", {"title": "Renamed song", "album": None})]
    assert editor.saveState == "saved"
    assert editor.changeCount == 0
    jobs.shutdown(1_000)
    database.close()


def test_a_refusal_of_the_plugin_is_shown_as_a_save_error(qapp: Any, tmp_path: Path) -> None:
    database, track_id = _database(tmp_path)
    tags = FakeTags(fail="MTEE Remote could not change the tags: the server revision is stale.")
    editor, jobs = _editor(qapp, database, track_id, tags)
    editor.stageField("title", "Refused")

    editor.saveChanges()
    _wait(jobs)

    assert editor.saveState == "error"
    assert "stale" in str(cast(Any, editor).saveMessage)
    assert tags.writes == []
    jobs.shutdown(1_000)
    database.close()


def _workspace(qapp: Any, database: Database, tmp_path: Path) -> tuple[WorkspaceModel, JobService]:
    jobs = JobService(qapp, max_thread_count=1)
    session = WorkspaceRepository(database)
    workspace = WorkspaceModel(library=_library(database), session=session, jobs=jobs)
    return workspace, jobs


def test_rename_of_a_track_calls_the_plugin_with_the_new_name(qapp: Any, tmp_path: Path) -> None:
    database, track_id = _database(tmp_path)
    workspace, jobs = _workspace(qapp, database, tmp_path)
    tags = FakeTags()
    workspace.attach_source_tags(tags)
    asked: list[tuple[str, str]] = []
    workspace.renameFileRequested.connect(lambda key, stem: asked.append((key, stem)))

    workspace.requestRenameFile(track_id)
    assert asked == [(track_id, "Track One")]

    workspace.renameTrackFile(track_id, "Better name")
    _wait(jobs)
    assert tags.renames == [(PLUGIN, "item-1", "Better name")]
    jobs.shutdown(1_000)
    database.close()


def test_a_rename_with_a_folder_separator_is_refused_before_the_plugin(
    qapp: Any, tmp_path: Path
) -> None:
    database, track_id = _database(tmp_path)
    workspace, jobs = _workspace(qapp, database, tmp_path)
    tags = FakeTags()
    workspace.attach_source_tags(tags)

    workspace.renameTrackFile(track_id, "folder/name")
    _wait(jobs)

    assert tags.renames == []
    assert workspace.message
    jobs.shutdown(1_000)
    database.close()


def test_without_the_rename_hook_the_track_keeps_the_refusal(qapp: Any, tmp_path: Path) -> None:
    database, track_id = _database(tmp_path)
    workspace, jobs = _workspace(qapp, database, tmp_path)
    workspace.attach_source_tags(FakeTags(rename=False))
    asked: list[tuple[str, str]] = []
    workspace.renameFileRequested.connect(lambda key, stem: asked.append((key, stem)))

    workspace.requestRenameFile(track_id)

    assert asked == []
    assert "renamed" in str(cast(Any, workspace).message)
    jobs.shutdown(1_000)
    database.close()
