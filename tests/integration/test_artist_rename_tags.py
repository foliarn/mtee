"""Rename and merge of an artist: Artist tags rewritten on copies, profile and undo (plan 139.2).

Every audio file here is a generated WAV copy in a temp directory; nothing outside it is touched.
"""

from __future__ import annotations

import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from mutagen.id3 import TIT2, TPE1, TRCK
from mutagen.wave import WAVE
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from mtee.domain.metadata_edit import MetadataEditResult, MetadataPatch
from mtee.domain.tracks import SourceRevision
from mtee.models.metadata_editor_model import MetadataEditorModel
from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.artist_profile_repository import ArtistProfileRepository
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.metadata_history_repository import MetadataHistoryRepository
from mtee.persistence.workspace_repository import WorkspaceRepository
from mtee.services.artist_index_service import ArtistIndexService
from mtee.services.artist_profile_service import ArtistProfileService
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.jobs import JobService
from mtee.services.metadata_reader import MetadataReader
from mtee.services.metadata_writer import MetadataEditService
from mtee.services.trash_service import TrashService


class _TrashRecorder:
    """Stands in for the Recycle Bin: never deletes, only records."""

    def __init__(self) -> None:
        self.recycled: list[Path] = []

    def recycle(self, path: Path | str) -> str:
        self.recycled.append(Path(path))
        return ""


class _FailingWriter:
    """Writes like the real writer, but reports the listed files as busy."""

    def __init__(self, writer: MetadataEditService, busy: set[str]) -> None:
        self._writer = writer
        self.busy = busy

    def save(
        self, track_id: str, expected: SourceRevision, patch: MetadataPatch, draft: str
    ) -> MetadataEditResult:
        if track_id in self.busy:
            return MetadataEditResult(track_id, "busy", "The file is in use by another program.")
        return self._writer.save(track_id, expected, patch, draft)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._writer, name)


@dataclass
class _Stack:
    library: LibraryRepository
    jobs: JobService
    index: ArtistIndexService
    profiles: ArtistProfileService
    overrides: CreditOverrideRepository
    editor: MetadataEditorModel
    workspace: WorkspaceModel
    writer: _FailingWriter
    database: Database
    paths: dict[str, Path]
    ids: dict[str, str]


def _wave(path: Path, title: str, artist: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8_000)
        handle.writeframes(b"\x00\x00" * 800)
    audio = WAVE(path)
    audio.add_tags()
    assert audio.tags is not None
    audio.tags.add(TIT2(encoding=3, text=[title]))
    audio.tags.add(TPE1(encoding=3, text=[artist]))
    audio.tags.add(TRCK(encoding=3, text=["1"]))
    audio.save(v2_version=4)


def _settle(qapp: Any, jobs: JobService, done: Any, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        QTest.qWait(5)
        if done() and not jobs.active_count():
            break
    QCoreApplication.processEvents()
    QTest.qWait(20)
    QCoreApplication.processEvents()


def _build(qapp: Any, tmp_path: Path, files: dict[str, tuple[str, str]], busy: set[str]) -> _Stack:
    """Scan the given copies: name -> (title, Artist tag), into a fresh database."""
    data = tmp_path / "data"
    library_dir = tmp_path / "library"
    database = Database(data / "mtee.sqlite3")
    database.migrate()
    library = LibraryRepository(database)
    root = library.add_root(library_dir)
    generation = library.begin_scan(str(root["id"]))
    paths: dict[str, Path] = {}
    ids: dict[str, str] = {}
    for name, (title, artist) in files.items():
        path = library_dir / f"{name}.wav"
        _wave(path, title, artist)
        paths[name] = path
        ids[name] = library.upsert_location(
            str(root["id"]),
            path.name,
            path,
            SourceRevision.observe(path),
            MetadataReader().read(path),
            generation,
        )
    library.finish_scan(str(root["id"]), generation, complete=True)

    jobs = JobService(qapp, max_thread_count=1)
    overrides = CreditOverrideRepository(database)
    index = ArtistIndexService(library, overrides, jobs)
    profile_repository = ArtistProfileRepository(database)
    profiles = ArtistProfileService(
        profile_repository, data, trash=cast(TrashService, _TrashRecorder())
    )
    writer = _FailingWriter(
        MetadataEditService(library, MetadataHistoryRepository(database), FileAccessCoordinator()),
        {ids[name] for name in busy},
    )
    editor = MetadataEditorModel(
        library,
        cast(MetadataEditService, writer),
        jobs,
        lambda: [],
        artist_rules=index,
    )
    workspace = WorkspaceModel(
        library=library,
        session=WorkspaceRepository(database),
        jobs=jobs,
        artist_profiles=profiles,
    )
    workspace.attach_artist_index(index)
    workspace.attach_metadata_editor(editor)
    workspace.libraryChanged.connect(index.refresh)
    index.refresh()
    _settle(qapp, jobs, lambda: bool(index.index.artists))
    return _Stack(
        library=library,
        jobs=jobs,
        index=index,
        profiles=profiles,
        overrides=overrides,
        editor=editor,
        workspace=workspace,
        writer=writer,
        database=database,
        paths=paths,
        ids=ids,
    )


def _artist_tag(stack: _Stack, name: str) -> tuple[str, ...]:
    return tuple(MetadataReader().read(stack.paths[name]).artist)


def _tabs(stack: _Stack) -> list[str]:
    return [
        str(tab["id"])
        for group in cast(list[dict[str, Any]], stack.workspace.groups)
        for tab in group["tabs"]
    ]


def _main_files() -> dict[str, tuple[str, str]]:
    return {
        "a": ("Track A", "Hedex, Bou"),
        "b": ("Track B", "Bou"),
        "c": ("Track C", "Zed"),
    }


def test_rename_rewrites_only_the_name_in_each_file_and_moves_the_profile(
    qapp: Any, tmp_path: Path
) -> None:
    stack = _build(qapp, tmp_path, {"a": _main_files()["a"], "b": _main_files()["b"]}, set())
    stack.profiles.set_liked("bou", True)
    stack.profiles.set_links("bou", ["https://example.com/bou"])
    try:
        preview = stack.workspace.artistRenamePreview("bou", "Zed")
        assert preview["ok"] is True
        assert preview["merge"] is False
        assert preview["tracks"] == 2

        stack.workspace.renameArtist("bou", "Zed")
        _settle(
            qapp,
            stack.jobs,
            lambda: stack.index.index.entry("zed") is not None,
        )

        assert _artist_tag(stack, "a") == ("Hedex, Zed",)
        assert _artist_tag(stack, "b") == ("Zed",)
        moved = stack.profiles.profile("zed")
        assert moved is not None and moved.liked is True
        assert moved.links == ("https://example.com/bou",)
        assert stack.profiles.profile("bou") is None
        assert "artist:zed" in _tabs(stack)
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()


def test_merge_credits_the_tracks_to_the_existing_artist(qapp: Any, tmp_path: Path) -> None:
    stack = _build(qapp, tmp_path, _main_files(), set())
    stack.profiles.set_liked("bou", True)
    stack.profiles.set_links("bou", ["https://example.com/bou"])
    try:
        preview = stack.workspace.artistRenamePreview("bou", "zed")
        assert preview["merge"] is True
        assert preview["targetName"] == "Zed"
        assert preview["targetTracks"] == 1

        stack.workspace.renameArtist("bou", "zed")
        _settle(qapp, stack.jobs, lambda: stack.index.index.entry("bou") is None)

        # The merge keeps the spelling of the artist it joins.
        assert _artist_tag(stack, "a") == ("Hedex, Zed",)
        assert _artist_tag(stack, "b") == ("Zed",)
        assert _artist_tag(stack, "c") == ("Zed",)
        target = stack.profiles.profile("zed")
        assert target is not None and target.liked is True
        assert target.links == ("https://example.com/bou",)
        assert stack.profiles.profile("bou") is None
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()


def test_case_only_rename_changes_the_spelling_of_the_tags(qapp: Any, tmp_path: Path) -> None:
    stack = _build(qapp, tmp_path, {"a": _main_files()["a"], "b": _main_files()["b"]}, set())
    try:
        preview = stack.workspace.artistRenamePreview("bou", "BOU")
        assert preview["ok"] is True and preview["merge"] is False
        assert preview["unchanged"] is False

        stack.workspace.renameArtist("bou", "BOU")
        _settle(qapp, stack.jobs, lambda: stack.editor.saveState != "saving")

        assert _artist_tag(stack, "a") == ("Hedex, BOU",)
        assert _artist_tag(stack, "b") == ("BOU",)
        assert stack.index.index.entry("bou") is not None
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()


def test_credit_choice_naming_the_artist_is_rewritten_and_undo_restores_it(
    qapp: Any, tmp_path: Path
) -> None:
    files = {
        "a": ("Track A", "Hedex, Bou"),
        "b": ("Track B", "Bou & Quux"),
    }
    stack = _build(qapp, tmp_path, files, set())
    stack.index.record_credit_choice("Bou & Quux", one_artist=False)
    _settle(qapp, stack.jobs, lambda: stack.index.index.entry("quux") is not None)
    stack.profiles.set_liked("bou", True)
    try:
        stack.workspace.renameArtist("bou", "Zed")
        _settle(qapp, stack.jobs, lambda: stack.index.index.entry("zed") is not None)

        assert _artist_tag(stack, "b") == ("Zed & Quux",)
        assert stack.index.overrides() == [
            {"key": "zed & quux", "text": "Zed & Quux", "mode": "split"}
        ]
        assert stack.profiles.profile("zed") is not None

        stack.workspace.undoSave()
        _settle(qapp, stack.jobs, lambda: stack.editor.saveState != "saving")

        assert _artist_tag(stack, "a") == ("Hedex, Bou",)
        assert _artist_tag(stack, "b") == ("Bou & Quux",)
        assert stack.index.overrides() == [
            {"key": "bou & quux", "text": "Bou & Quux", "mode": "split"}
        ]
        restored = stack.profiles.profile("bou")
        assert restored is not None and restored.liked is True
        assert stack.profiles.profile("zed") is None
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()


def test_when_no_file_can_be_written_nothing_moves(qapp: Any, tmp_path: Path) -> None:
    stack = _build(
        qapp,
        tmp_path,
        {"a": _main_files()["a"], "b": _main_files()["b"]},
        busy={"a", "b"},
    )
    stack.profiles.set_liked("bou", True)
    try:
        stack.workspace.renameArtist("bou", "Zed")
        _settle(qapp, stack.jobs, lambda: stack.editor.saveState != "saving")

        assert _artist_tag(stack, "a") == ("Hedex, Bou",)
        assert _artist_tag(stack, "b") == ("Bou",)
        assert stack.profiles.profile("bou") is not None
        assert stack.profiles.profile("zed") is None
        assert "Nothing was renamed" in str(stack.workspace.message)
        assert stack.editor.canUndo is False
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()


def test_a_busy_file_is_reported_and_the_others_are_renamed(qapp: Any, tmp_path: Path) -> None:
    stack = _build(
        qapp,
        tmp_path,
        {"a": _main_files()["a"], "b": _main_files()["b"]},
        busy={"b"},
    )
    stack.profiles.set_liked("bou", True)
    try:
        stack.workspace.renameArtist("bou", "Zed")
        _settle(qapp, stack.jobs, lambda: stack.index.index.entry("zed") is not None)

        assert _artist_tag(stack, "a") == ("Hedex, Zed",)
        assert _artist_tag(stack, "b") == ("Bou",)
        # One file was written, so the profile follows the name.
        assert stack.profiles.profile("zed") is not None
        assert "could not be changed" in str(stack.workspace.message)
    finally:
        stack.jobs.shutdown(1_000)
        stack.database.close()
