"""File name, folder, dates and full tags of tracks without a file: storage, rows, info."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from mtee.domain.metadata import MetadataSnapshot
from mtee.domain.metadata_edit import EDITABLE_METADATA_FIELDS
from mtee.domain.source_tracks import SourceTrack, encode_stored, timestamp_ns_of, track_from_stored
from mtee.models.metadata_editor_model import MetadataEditorModel
from mtee.models.workspace_selection import format_info_file_fields
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.services.jobs import JobService
from mtee.services.metadata_writer import MetadataEditService

PLUGIN = "remote"
PROVIDER = "MTEE Remote"


def _full(key: str = "item-1") -> SourceTrack:
    return SourceTrack(
        key,
        "Full Song",
        artists=("Ann", "Ben"),
        album="Album",
        album_artist="Ann",
        track_number=3,
        duration_us=215_000_000,
        genre=("Ambient",),
        year=2019,
        format="flac",
        codec="flac",
        bitrate_kbps=900,
        sample_rate_hz=44_100,
        bit_depth=24,
        channels=2,
        size_bytes=12_345_678,
        bpm="128",
        key="8A",
        comment="Live take",
        isrc="us-rc1-76-07839",
        file_name="Track One.flac",
        folder="Album/Disc 1",
        created_utc="2026-01-02T03:04:05+00:00",
        modified_utc="2026-02-01T00:00:00Z",
    )


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    return database


def test_the_new_values_round_trip_through_the_store(database: Database) -> None:
    repository = SourceTrackRepository(database)
    keys, _changed = repository.upsert(PLUGIN, [_full()])
    entries = repository.entries(PLUGIN)
    assert [entry.track_id for entry in entries] == [keys["item-1"]]
    stored = entries[0].track
    assert stored == _full()
    assert stored.isrc == "USRC17607839"
    assert stored.file_name == "Track One.flac"
    assert stored.folder == "Album/Disc 1"


def test_the_stored_form_keeps_the_file_values_only_when_set() -> None:
    assert "source" not in json.loads(encode_stored(SourceTrack("k", "Bare")))
    data = json.loads(encode_stored(SourceTrack("k", "Named", file_name="a.mp3")))
    assert data["source"] == {"file_name": "a.mp3"}


def test_a_stored_row_without_the_new_values_reads_them_empty(database: Database) -> None:
    repository = SourceTrackRepository(database)
    keys, _changed = repository.upsert(PLUGIN, [SourceTrack("old", "Old")])
    old_style = json.dumps(MetadataSnapshot(title=("Old",)).to_dict(), sort_keys=True)
    with database.transaction() as connection:
        connection.execute(
            "UPDATE plugin_source_tracks SET metadata_json=? WHERE track_id=?",
            (old_style, keys["old"]),
        )
    track = repository.entries(PLUGIN)[0].track
    assert track.file_name == "" and track.folder == ""
    assert track.created_utc == "" and track.modified_utc == ""
    assert track.bpm == "" and track.key == "" and track.comment == "" and track.isrc == ""


@pytest.mark.parametrize(
    "arguments",
    [
        {"isrc": "NOTANISRC"},
        {"created_utc": "yesterday"},
        {"modified_utc": "2026-13-45"},
        {"file_name": "f" * 2001},
        {"comment": "c" * 2001},
    ],
)
def test_an_invalid_new_value_is_refused(arguments: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        SourceTrack("k", "t", **arguments)


def test_an_isrc_is_normalized_and_empty_is_allowed() -> None:
    assert SourceTrack("k", "t", isrc="us-rc1-76-07839").isrc == "USRC17607839"
    assert SourceTrack("k", "t", isrc="").isrc == ""


def test_a_timestamp_text_becomes_nanoseconds_and_a_naive_one_is_utc() -> None:
    assert timestamp_ns_of("1970-01-01T00:00:01+00:00") == 1_000_000_000
    assert timestamp_ns_of("1970-01-01T00:00:01") == 1_000_000_000
    assert timestamp_ns_of("") is None
    assert timestamp_ns_of("nope") is None


def test_the_snapshot_carries_the_complete_tags() -> None:
    snapshot = _full().snapshot()
    assert snapshot.bpm == ("128",)
    assert snapshot.key == ("8A",)
    assert snapshot.comment == ("Live take",)
    assert snapshot.isrc == "USRC17607839"
    rebuilt = track_from_stored("item-1", encode_stored(_full()))
    assert rebuilt.snapshot() == snapshot


def test_the_interface_row_fills_the_filename_and_the_dates(database: Database) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [_full()])
    row = LibraryRepository(database).source_tracks_by_ids([keys["item-1"]])[keys["item-1"]]
    assert row["filename"] == "Track One.flac"
    assert row["relativePath"] == "Album/Disc 1/Track One.flac"
    assert row["fileCreatedAtNs"] == timestamp_ns_of("2026-01-02T03:04:05+00:00")
    assert row["fileModifiedAtNs"] == timestamp_ns_of("2026-02-01T00:00:00Z")
    assert row["fileCreatedAtText"] != "—"
    assert row["fileModifiedAtText"] != "—"
    assert row["isrc"] == "USRC17607839"
    assert row["sourceProvider"] == PLUGIN
    assert row["folder"] == "" and row["path"] == ""


def test_a_track_without_the_dates_shows_nothing_for_them(database: Database) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [SourceTrack("bare", "Bare")])
    row = LibraryRepository(database).source_tracks_by_ids([keys["bare"]])[keys["bare"]]
    assert row["filename"] == ""
    assert row["fileCreatedAtNs"] is None and row["fileCreatedAtText"] == "—"
    assert row["fileModifiedAtNs"] is None and row["fileModifiedAtText"] == "—"


class _Jobs(JobService):
    """Only the calls the editor makes when it is built and read."""

    def __init__(self) -> None:
        pass

    def submit(self, *_args: Any, **_kwargs: Any) -> str:  # pyright: ignore[reportIncompatibleMethodOverride]
        return "job"


class _NoWriter:
    def inspect(self, _track_id: str) -> Any:
        raise AssertionError("a source track is never inspected")


def _editor(database: Database, track_ids: list[str]) -> MetadataEditorModel:
    library = LibraryRepository(database)
    library.set_running_source_plugins([PLUGIN], titles={PLUGIN: PROVIDER})
    return MetadataEditorModel(
        library,
        cast(MetadataEditService, _NoWriter()),
        cast(JobService, _Jobs()),
        lambda: track_ids,
    )


def test_the_info_model_of_a_source_track_shows_its_snapshot_read_only(database: Database) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [_full()])
    track_id = keys["item-1"]
    fields = {field["key"]: field for field in cast(Any, _editor(database, [track_id])).infoFields}
    assert set(fields) == set(EDITABLE_METADATA_FIELDS)
    assert fields["title"]["value"] == "Full Song"
    assert fields["artist"]["value"] == "Ann / Ben"
    assert fields["album"]["value"] == "Album"
    assert fields["genre"]["value"] == "Ambient"
    assert fields["date"]["value"] == "2019"
    assert fields["track_number"]["value"] == "3"
    assert fields["bpm"]["value"] == "128"
    assert fields["key"]["value"] == "8A"
    assert fields["comment"]["value"] == "Live take"
    for field in fields.values():
        assert field["editable"] is False
        assert field["reason"] == f"Provided by {PROVIDER}"
        assert field["dirty"] is False


def test_the_info_model_of_a_source_track_without_tags_is_empty_but_locked(
    database: Database,
) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [SourceTrack("bare", "Bare")])
    fields: list[dict[str, Any]] = cast(Any, _editor(database, [keys["bare"]])).infoFields
    assert fields and all(field["editable"] is False for field in fields)
    values = {field["key"]: field["value"] for field in fields}
    assert values["title"] == "Bare"
    assert all(value == "" for key, value in values.items() if key != "title")


def test_the_file_section_of_a_source_track_adds_its_rows() -> None:
    labels = [row["label"] for row in format_info_file_fields({"sourcePluginId": PLUGIN})]
    assert "ISRC" in labels and "Channels" in labels and "Album artist" in labels
    assert "ISRC" not in [row["label"] for row in format_info_file_fields({})]
