"""Core artist profiles: repository (round trip, merge, undo snapshot) and service (images, links).

Every database and every image lives in a temporary directory. The trash is a fake: nothing is
sent to the real Recycle Bin, and nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QUrl

from mtee.persistence.artist_profile_repository import ArtistProfile, ArtistProfileRepository
from mtee.persistence.database import Database
from mtee.services.artist_profile_service import ArtistProfileService
from mtee.services.trash_service import TrashServiceError


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def repository(database: Database) -> ArtistProfileRepository:
    return ArtistProfileRepository(database)


class FakeTrash:
    """Records the files sent to the Recycle Bin; never touches the disk."""

    def __init__(self, error: Exception | None = None) -> None:
        self.recycled: list[Path] = []
        self._error = error

    def recycle(self, path: Path | str) -> str:
        if self._error is not None:
            raise self._error
        self.recycled.append(Path(path))
        return "identity"


# ---------------------------------------------------------------- repository


def test_a_missing_profile_is_none_and_the_table_starts_empty(
    repository: ArtistProfileRepository,
) -> None:
    assert repository.profile("chase") is None
    assert repository.profiles() == {}


def test_repository_round_trip_keeps_image_liked_and_links(
    repository: ArtistProfileRepository,
) -> None:
    repository.set_image("chase", "one.png")
    repository.set_liked("chase", True)
    repository.set_links("chase", ["https://open.spotify.com/a", "https://bandcamp.com/a"])

    assert repository.profile("chase") == ArtistProfile(
        "chase", "one.png", True, ("https://open.spotify.com/a", "https://bandcamp.com/a")
    )
    assert repository.profiles() == {"chase": repository.profile("chase")}


def test_setting_one_field_keeps_the_others(repository: ArtistProfileRepository) -> None:
    repository.set_links("sub focus", ["https://tidal.com/x"])
    repository.set_liked("sub focus", True)
    repository.set_image("sub focus", "two.webp")
    repository.set_liked("sub focus", False)

    profile = repository.profile("sub focus")
    assert profile == ArtistProfile("sub focus", "two.webp", False, ("https://tidal.com/x",))


def test_set_links_replaces_all_and_keeps_the_given_order(
    repository: ArtistProfileRepository,
) -> None:
    repository.set_links(
        "a", ["https://one.example", "https://two.example", "https://three.example"]
    )
    repository.set_links("a", ["https://three.example", "https://one.example"])

    profile = repository.profile("a")
    assert profile is not None
    assert profile.links == ("https://three.example", "https://one.example")
    rows = (
        repository._database.connection()
        .execute(
            "SELECT position,url FROM profile_artist_links WHERE artist_key='a' ORDER BY position"
        )
        .fetchall()
    )
    assert [(row["position"], row["url"]) for row in rows] == [
        (0, "https://three.example"),
        (1, "https://one.example"),
    ]


def test_set_links_with_no_urls_clears_them(repository: ArtistProfileRepository) -> None:
    repository.set_links("a", ["https://one.example"])
    repository.set_links("a", [])

    profile = repository.profile("a")
    assert profile is not None and profile.links == ()


def test_move_without_a_target_profile_rekeys_the_row(repository: ArtistProfileRepository) -> None:
    repository.set_image("old name", "img.png")
    repository.set_liked("old name", True)
    repository.set_links("old name", ["https://a.example", "https://b.example"])

    repository.move("old name", "new name")

    assert repository.profile("old name") is None
    assert repository.profile("new name") == ArtistProfile(
        "new name", "img.png", True, ("https://a.example", "https://b.example")
    )


def test_move_of_an_artist_without_profile_does_nothing(
    repository: ArtistProfileRepository,
) -> None:
    repository.set_liked("target", True)

    repository.move("nobody", "target")

    assert repository.profiles() == {"target": ArtistProfile("target", "", True, ())}


def test_move_merges_into_an_existing_target(repository: ArtistProfileRepository) -> None:
    repository.set_image("target", "target.png")
    repository.set_links("target", ["https://x.example", "https://shared.example"])
    repository.set_liked("source", True)
    repository.set_image("source", "source.png")
    repository.set_links("source", ["https://shared.example", "https://y.example"])

    repository.move("source", "target")

    assert repository.profile("source") is None
    assert repository.profile("target") == ArtistProfile(
        "target",
        "target.png",
        True,
        ("https://x.example", "https://shared.example", "https://y.example"),
    )
    assert (
        repository._database.connection()
        .execute("SELECT COUNT(*) FROM profile_artist_links WHERE artist_key='source'")
        .fetchone()[0]
        == 0
    )


def test_merge_uses_the_source_image_only_when_the_target_has_none(
    repository: ArtistProfileRepository,
) -> None:
    repository.set_image("source", "source.png")
    repository.set_liked("target", False)

    repository.move("source", "target")

    profile = repository.profile("target")
    assert profile is not None
    assert profile.image_file == "source.png"
    assert profile.liked is False


def test_merge_is_liked_when_either_side_is_liked(repository: ArtistProfileRepository) -> None:
    repository.set_liked("target", True)
    repository.set_liked("source", False)

    repository.move("source", "target")

    profile = repository.profile("target")
    assert profile is not None and profile.liked is True


def test_merge_of_two_unliked_profiles_stays_unliked(repository: ArtistProfileRepository) -> None:
    repository.set_liked("target", False)
    repository.set_liked("source", False)

    repository.move("source", "target")

    profile = repository.profile("target")
    assert profile is not None and profile.liked is False


def test_snapshot_and_restore_undo_a_merge_exactly(repository: ArtistProfileRepository) -> None:
    repository.set_image("target", "t.png")
    repository.set_links("target", ["https://t.example"])
    repository.set_liked("source", True)
    repository.set_links("source", ["https://s.example"])
    before = {key: repository.profile(key) for key in ("source", "target")}

    snapshot = repository.snapshot(["source", "target"])
    repository.move("source", "target")
    repository.restore(snapshot)

    assert repository.profile("source") == before["source"]
    assert repository.profile("target") == before["target"]


def test_restore_removes_a_row_created_after_the_snapshot_and_brings_back_an_absent_key(
    repository: ArtistProfileRepository,
) -> None:
    snapshot = repository.snapshot(["absent", "present"])
    repository.set_liked("absent", True)
    repository.set_links("absent", ["https://a.example"])
    repository.set_liked("present", True)

    repository.restore(snapshot)

    assert repository.profile("absent") is None
    assert repository.profile("present") is None
    assert repository.profiles() == {}


def test_restore_of_a_snapshot_with_an_absent_key_removes_its_links(
    repository: ArtistProfileRepository,
) -> None:
    repository.set_liked("moved", True)
    repository.set_links("moved", ["https://a.example"])
    snapshot = repository.snapshot(["moved", "other"])
    repository.move("moved", "other")
    assert repository.profile("moved") is None

    repository.restore(snapshot)

    assert repository.profile("moved") == ArtistProfile("moved", "", True, ("https://a.example",))
    assert repository.profile("other") is None


# ---------------------------------------------------------------- service


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


def _stored_image(repository: ArtistProfileRepository, key: str) -> str:
    profile = repository.profile(key)
    assert profile is not None
    return profile.image_file


def _service(
    repository: ArtistProfileRepository, data_dir: Path, trash: Any
) -> ArtistProfileService:
    return ArtistProfileService(repository, data_dir, trash=trash)


def test_set_image_copies_the_file_and_leaves_the_source_unchanged(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    source = tmp_path / "picture.JPG"
    payload = b"\x89PNG-like bytes kept as they are"
    source.write_bytes(payload)
    service = _service(repository, data_dir, FakeTrash())

    ok, message = service.set_image("chase", source)

    assert (ok, message) == (True, "")
    assert source.read_bytes() == payload
    stored = repository.profile("chase")
    assert stored is not None
    name = stored.image_file
    assert name.endswith(".jpg")
    assert len(Path(name).stem) == 32
    copy = data_dir / "artist-images" / name
    assert copy.read_bytes() == payload
    assert service.image_path("chase") == copy
    assert service.image_url("chase") == QUrl.fromLocalFile(str(copy)).toString()
    assert service.image_url("chase").startswith("file:")


def test_replaced_image_goes_to_the_trash_and_is_not_deleted(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    first = tmp_path / "first.png"
    first.write_bytes(b"first")
    second = tmp_path / "second.webp"
    second.write_bytes(b"second")
    trash = FakeTrash()
    service = _service(repository, data_dir, trash)
    service.set_image("chase", first)
    old_name = _stored_image(repository, "chase")
    old_copy = data_dir / "artist-images" / old_name

    ok, message = service.set_image("chase", second)

    assert (ok, message) == (True, "")
    assert trash.recycled == [old_copy]
    assert old_copy.read_bytes() == b"first"
    new_name = _stored_image(repository, "chase")
    assert new_name != old_name
    assert (data_dir / "artist-images" / new_name).read_bytes() == b"second"


def test_removed_image_goes_to_the_trash(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    source = tmp_path / "picture.png"
    source.write_bytes(b"picture")
    trash = FakeTrash()
    service = _service(repository, data_dir, trash)
    service.set_image("chase", source)
    copy = service.image_path("chase")

    assert service.remove_image("chase") == (True, "")

    assert trash.recycled == [copy]
    assert copy is not None and copy.is_file()
    assert service.image_url("chase") == ""


def test_an_unavailable_recycle_bin_keeps_the_old_copy_and_warns(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    first = tmp_path / "first.png"
    first.write_bytes(b"first")
    second = tmp_path / "second.png"
    second.write_bytes(b"second")
    service = _service(repository, data_dir, FakeTrash())
    service.set_image("chase", first)
    old_copy = service.image_path("chase")
    failing = _service(repository, data_dir, FakeTrash(TrashServiceError("no bin")))

    ok, message = failing.set_image("chase", second)

    assert ok is True
    assert "kept" in message
    assert old_copy is not None and old_copy.read_bytes() == b"first"
    assert service.image_path("chase") != old_copy


def test_a_bad_extension_is_refused_and_nothing_is_stored(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(b"not an image")
    trash = FakeTrash()
    service = _service(repository, data_dir, trash)

    ok, message = service.set_image("chase", source)

    assert ok is False
    assert "PNG, JPEG or WebP" in message
    assert repository.profile("chase") is None
    assert not (data_dir / "artist-images").exists()
    assert trash.recycled == []


def test_a_missing_image_file_is_refused(
    repository: ArtistProfileRepository, data_dir: Path, tmp_path: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())

    assert service.set_image("chase", tmp_path / "gone.png")[0] is False


def test_set_links_normalizes_drops_blanks_and_duplicates(
    repository: ArtistProfileRepository, data_dir: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())

    ok, message = service.set_links(
        "chase",
        ["open.spotify.com/x", "  ", "https://open.spotify.com/x", "bandcamp.com/chase"],
    )

    assert (ok, message) == (True, "")
    profile = repository.profile("chase")
    assert profile is not None
    assert profile.links == ("https://open.spotify.com/x", "https://bandcamp.com/chase")


def test_set_links_refuses_the_whole_change_on_an_invalid_address(
    repository: ArtistProfileRepository, data_dir: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())
    service.set_links("chase", ["https://kept.example"])

    ok, message = service.set_links("chase", ["javascript:alert(1)"])

    assert ok is False
    assert "javascript:alert(1)" in message
    profile = repository.profile("chase")
    assert profile is not None and profile.links == ("https://kept.example",)


def test_toggle_liked_flips_and_emits_profiles_changed(
    repository: ArtistProfileRepository, data_dir: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())
    emitted: list[bool] = []
    service.profilesChanged.connect(lambda: emitted.append(True))

    assert service.toggle_liked("chase") is True
    assert service.toggle_liked("chase") is False
    assert len(emitted) == 2


def test_service_move_and_snapshot_restore_delegate_to_the_repository(
    repository: ArtistProfileRepository, data_dir: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())
    service.set_links("old", ["https://a.example"])
    snapshot = service.snapshot(["old", "new"])

    service.move("old", "new")
    assert repository.profile("old") is None
    assert repository.profile("new") is not None

    service.restore(snapshot)
    assert repository.profile("old") is not None
    assert repository.profile("new") is None


def test_image_url_is_empty_without_an_image(
    repository: ArtistProfileRepository, data_dir: Path
) -> None:
    service = _service(repository, data_dir, FakeTrash())

    assert service.image_url("nobody") == ""
