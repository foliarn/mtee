"""WorkspaceModel slots of the artist page: profile, like, links, image, link preview (plan 139.6).

Every database and image lives in a temporary directory. The trash is a fake: nothing is sent
to the real Recycle Bin.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCore import QCoreApplication, QUrl

from mtee.models.workspace_model import WorkspaceModel
from mtee.persistence.artist_profile_repository import ArtistProfileRepository
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.workspace_repository import WorkspaceRepository
from mtee.services.artist_profile_service import ArtistProfileService
from mtee.services.jobs import JobService


class _FakeTrash:
    def __init__(self) -> None:
        self.recycled: list[Path] = []

    def recycle(self, path: Path | str) -> str:
        self.recycled.append(Path(path))
        return "identity"


@pytest.fixture
def jobs(qapp: Any) -> Iterator[JobService]:
    service = JobService(qapp, max_thread_count=1)
    yield service
    service.shutdown(1_000)


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    yield database
    database.close()


def _workspace(database: Database, jobs: JobService, profiles: ArtistProfileService | None):
    workspace = WorkspaceModel(
        library=LibraryRepository(database),
        session=WorkspaceRepository(database),
        jobs=jobs,
        artist_profiles=profiles,
    )
    # The model starts a job at once (the library folders). Its result is delivered now, while
    # this test still owns the model; otherwise it arrives during the next test's setup, which
    # aborted the process at random (about 1 run in 13 before this change).
    assert jobs.wait_for_done(5_000)
    QCoreApplication.processEvents()
    return workspace


def _profiles(database: Database, data_dir: Path) -> ArtistProfileService:
    return ArtistProfileService(
        ArtistProfileRepository(database), data_dir, trash=cast(Any, _FakeTrash())
    )


def test_profile_defaults_without_a_profile_service(qapp, database, jobs) -> None:
    workspace = _workspace(database, jobs, None)
    assert workspace.artistProfile("chase") == {"liked": False, "imageUrl": "", "links": []}
    assert workspace.toggleArtistLike("chase") is False
    assert workspace.setArtistLinks("chase", [])["ok"] is False
    assert workspace.removeArtistImage("chase")["ok"] is False
    assert workspace.setArtistImage("chase", "x.png")["ok"] is False


def test_like_links_and_profile_revision_round_trip(qapp, database, jobs, tmp_path) -> None:
    profiles = _profiles(database, tmp_path)
    workspace = _workspace(database, jobs, profiles)
    before = cast(int, cast(Any, workspace).artistProfilesRevision)

    assert workspace.toggleArtistLike("chase") is True
    assert workspace.artistProfile("chase")["liked"] is True
    assert cast(int, cast(Any, workspace).artistProfilesRevision) > before

    result = workspace.setArtistLinks(
        "chase",
        ["open.spotify.com/artist/1", "https://www.example.org/chase", "open.spotify.com/artist/1"],
    )
    assert result == {"ok": True, "error": ""}
    links = workspace.artistProfile("chase")["links"]
    assert [link["id"] for link in links] == ["spotify", "website"]
    assert links[0]["url"] == "https://open.spotify.com/artist/1"
    assert links[1]["label"] == "example.org"

    refused = workspace.setArtistLinks("chase", ["javascript:alert(1)"])
    assert refused["ok"] is False
    assert len(workspace.artistProfile("chase")["links"]) == 2


def test_recognize_link_accepts_http_only(qapp, database, jobs) -> None:
    workspace = _workspace(database, jobs, None)
    spotify = workspace.recognizeArtistLink("https://open.spotify.com/artist/9")
    assert spotify["ok"] is True and spotify["id"] == "spotify" and spotify["label"] == "Spotify"
    assert workspace.recognizeArtistLink("ftp://example.org")["ok"] is False
    assert workspace.recognizeArtistLink("   ")["ok"] is False


def test_set_image_takes_a_file_url_and_remove_clears_it(qapp, database, jobs, tmp_path) -> None:
    source = tmp_path / "picture.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    profiles = _profiles(database, tmp_path / "data")
    workspace = _workspace(database, jobs, profiles)

    result = workspace.setArtistImage("chase", QUrl.fromLocalFile(str(source)).toString())
    assert result["ok"] is True, result
    image_url = workspace.artistProfile("chase")["imageUrl"]
    assert image_url.startswith("file:")
    assert source.is_file()

    removed = workspace.removeArtistImage("chase")
    assert removed["ok"] is True
    assert workspace.artistProfile("chase")["imageUrl"] == ""


def test_set_image_refuses_a_non_image_file(qapp, database, jobs, tmp_path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("not a picture", encoding="utf-8")
    workspace = _workspace(database, jobs, _profiles(database, tmp_path / "data"))
    result = workspace.setArtistImage("chase", str(source))
    assert result["ok"] is False
    assert result["error"]
    assert workspace.artistProfile("chase")["imageUrl"] == ""
