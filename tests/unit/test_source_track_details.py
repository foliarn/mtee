"""The technical details of tracks without a file: the value, its storage and the interface row."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mtee.domain.metadata import MetadataSnapshot, TechnicalInfo
from mtee.domain.source_tracks import SourceTrack, decode_stored, encode_stored
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository
from mtee.persistence.source_track_repository import SourceTrackRepository

PLUGIN = "remote"


def _detailed(key: str = "item-1") -> SourceTrack:
    return SourceTrack(
        key,
        "Detailed",
        artists=("Ann",),
        album="Album",
        duration_us=215_000_000,
        format="flac",
        codec="flac",
        bitrate_kbps=900,
        sample_rate_hz=44_100,
        bit_depth=24,
        channels=2,
        size_bytes=12_345_678,
    )


def test_the_technical_fields_default_to_unknown() -> None:
    track = SourceTrack("k", "Plain")
    assert track.format == "" and track.codec == ""
    assert track.bitrate_kbps is None and track.sample_rate_hz is None
    assert track.bit_depth is None and track.channels is None and track.size_bytes is None


@pytest.mark.parametrize(
    "arguments",
    [
        {"bitrate_kbps": -1},
        {"sample_rate_hz": True},
        {"bit_depth": "16"},
        {"channels": -2},
        {"size_bytes": -5},
        {"format": "f" * 2001},
        {"codec": "c" * 2001},
    ],
)
def test_an_invalid_technical_value_is_refused(arguments: dict[str, Any]) -> None:
    with pytest.raises((ValueError, TypeError)):
        SourceTrack("k", "t", **arguments)


def test_the_snapshot_carries_the_technical_values_in_tag_units() -> None:
    technical = _detailed().snapshot().technical
    assert technical == TechnicalInfo(
        duration_us=215_000_000,
        container="flac",
        codec="flac",
        bitrate=900_000,
        sample_rate=44_100,
        bits_per_sample=24,
        size_bytes=12_345_678,
    )


def test_a_record_rebuilt_from_its_snapshot_keeps_every_technical_value() -> None:
    track = _detailed()
    rebuilt = SourceTrack.from_snapshot("item-1", track.snapshot(), "", track.channels)
    assert rebuilt == track


def test_the_stored_form_round_trips_the_channels_and_is_a_plain_snapshot_otherwise() -> None:
    track = _detailed()
    snapshot, channels = decode_stored(encode_stored(track))
    assert channels == 2
    assert snapshot == track.snapshot()
    # A track without channels stores no extra key at all.
    assert "source" not in json.loads(encode_stored(SourceTrack("k", "t")))


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "mtee.sqlite3")
    database.migrate()
    return database


def test_a_stored_track_reads_back_with_its_technical_details(database: Database) -> None:
    repository = SourceTrackRepository(database)
    keys, _changed = repository.upsert(PLUGIN, [_detailed()])
    entries = repository.entries(PLUGIN)
    assert [entry.track_id for entry in entries] == [keys["item-1"]]
    assert entries[0].track == _detailed()


def test_a_row_stored_before_the_details_still_reads(database: Database) -> None:
    repository = SourceTrackRepository(database)
    keys, _changed = repository.upsert(PLUGIN, [SourceTrack("old", "Old", duration_us=5)])
    old_style = json.dumps(MetadataSnapshot(title=("Old",)).to_dict(), sort_keys=True)
    with database.transaction() as connection:
        connection.execute(
            "UPDATE plugin_source_tracks SET metadata_json=? WHERE track_id=?",
            (old_style, keys["old"]),
        )
    entry = repository.entries(PLUGIN)[0]
    assert entry.track.title == "Old"
    assert entry.track.duration_us == 0
    assert entry.track.format == "" and entry.track.channels is None
    assert entry.track.size_bytes is None


def test_the_interface_row_shows_the_size_and_the_technical_details(database: Database) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [_detailed()])
    row = LibraryRepository(database).source_tracks_by_ids([keys["item-1"]])[keys["item-1"]]
    assert row["format"] == "flac"
    assert row["codec"] == "flac"
    assert row["bitrate"] == 900_000
    assert row["bitrateText"] == "900 kbps"
    assert row["sampleRate"] == 44_100
    assert row["bitsPerSample"] == 24
    assert row["sizeBytes"] == 12_345_678
    assert row["size"] == "11.8 MB"
    assert row["channels"] == 2
    assert row["sourcePluginId"] == PLUGIN and row["path"] == ""
    assert row["duration"] and row["durationUs"] == 215_000_000


def test_the_interface_row_of_a_track_without_details_shows_nothing(database: Database) -> None:
    keys, _changed = SourceTrackRepository(database).upsert(PLUGIN, [SourceTrack("bare", "Bare")])
    row = LibraryRepository(database).source_tracks_by_ids([keys["bare"]])[keys["bare"]]
    assert row["size"] == "" and row["sizeBytes"] == 0 and row["sizeMb"] == 0.0
    assert row["format"] == "" and row["bitrate"] == 0 and row["sampleRate"] == 0
    assert row["channels"] == 0
