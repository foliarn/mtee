"""Permanent storage of the calculated tempo, key and waveform of tracks.

Results live beside, never inside, the tags written in the audio files. A value
the user edited is flagged; the flag keeps a later analysis from replacing it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime

from mtee.domain.analysis import (
    ANALYSIS_ALGORITHM_VERSION,
    LOUDNESS_ALGORITHM_VERSION,
    WAVEFORM_ALGORITHM_VERSION,
    TrackAnalysis,
    durations_agree,
)
from mtee.domain.loudness import LoudnessResult
from mtee.domain.musical_key import MusicalKey
from mtee.domain.waveform import WaveformPoints
from mtee.persistence.database import Database

__all__ = ["AnalysisRepository"]

_CHUNK = 500
_FIELDS = {"bpm": "bpm_user_edited", "key": "key_user_edited"}


class AnalysisRepository:
    """Reads and writes the ``track_analysis`` and ``track_waveforms`` tables."""

    def __init__(self, database: Database) -> None:
        self._database = database

    # ------------------------------------------------------- tempo and key

    def get(self, track_id: str) -> TrackAnalysis | None:
        row = (
            self._database.connection()
            .execute("SELECT * FROM track_analysis WHERE track_id = ?", (track_id,))
            .fetchone()
        )
        return _analysis_from_row(row) if row is not None else None

    def get_many(self, track_ids: Iterable[str]) -> dict[str, TrackAnalysis]:
        identities = list(dict.fromkeys(track_ids))
        found: dict[str, TrackAnalysis] = {}
        connection = self._database.connection()
        for start in range(0, len(identities), _CHUNK):
            chunk = identities[start : start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            for row in connection.execute(
                f"SELECT * FROM track_analysis WHERE track_id IN ({marks})", chunk
            ):
                found[str(row["track_id"])] = _analysis_from_row(row)
        return found

    def save_result(
        self,
        track_id: str,
        *,
        bpm: float | None,
        key: MusicalKey | None,
        source_duration_us: int | None,
    ) -> TrackAnalysis:
        """Store a fresh analysis; a value the user edited is left untouched."""
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO track_analysis (track_id, bpm, key_tonic, key_minor, "
                "source_duration_us, algorithm_version, analyzed_at_utc) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET "
                "bpm = CASE WHEN bpm_user_edited = 1 THEN bpm ELSE excluded.bpm END, "
                "key_tonic = CASE WHEN key_user_edited = 1 THEN key_tonic "
                "ELSE excluded.key_tonic END, "
                "key_minor = CASE WHEN key_user_edited = 1 THEN key_minor "
                "ELSE excluded.key_minor END, "
                "source_duration_us = excluded.source_duration_us, "
                "algorithm_version = excluded.algorithm_version, "
                "analyzed_at_utc = excluded.analyzed_at_utc",
                (
                    track_id,
                    round(bpm, 3) if bpm is not None else None,
                    key.tonic if key is not None else None,
                    int(key.minor) if key is not None else None,
                    source_duration_us,
                    ANALYSIS_ALGORITHM_VERSION,
                    _now(),
                ),
            )
        stored = self.get(track_id)
        assert stored is not None
        return stored

    def save_loudness(
        self, track_id: str, loudness: LoudnessResult, source_duration_us: int | None
    ) -> None:
        """Store the loudness of a track, leaving its tempo, key and flags as they are.

        A silent track is stored with NULL values and the current version: it is analyzed,
        and it plays with no gain.
        """
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO track_analysis (track_id, integrated_lufs, sample_peak_dbfs, "
                "loudness_version, source_duration_us) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET "
                "integrated_lufs = excluded.integrated_lufs, "
                "sample_peak_dbfs = excluded.sample_peak_dbfs, "
                "loudness_version = excluded.loudness_version, "
                "source_duration_us = excluded.source_duration_us",
                (
                    track_id,
                    loudness.integrated_lufs,
                    loudness.sample_peak_dbfs,
                    LOUDNESS_ALGORITHM_VERSION,
                    source_duration_us,
                ),
            )

    def import_analysis(
        self,
        track_id: str,
        *,
        bpm: float | None,
        key: MusicalKey | None,
        bpm_user_edited: bool,
        key_user_edited: bool,
        source_duration_us: int | None,
        algorithm_version: int | None,
        analyzed_at_utc: str | None,
    ) -> None:
        """Store an analysis computed elsewhere, as it was, without the loudness columns.

        Unlike ``save_result`` this keeps the algorithm version and the date of the result,
        so a result of an older algorithm still reads as outdated here. A value the user
        edited on this computer wins: its value and flag stay, whatever is imported. The
        loudness columns are not touched. The track must exist in the library.
        """
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO track_analysis (track_id, bpm, key_tonic, key_minor, "
                "bpm_user_edited, key_user_edited, source_duration_us, algorithm_version, "
                "analyzed_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET "
                "bpm = CASE WHEN bpm_user_edited = 1 THEN bpm ELSE excluded.bpm END, "
                "bpm_user_edited = MAX(bpm_user_edited, excluded.bpm_user_edited), "
                "key_tonic = CASE WHEN key_user_edited = 1 THEN key_tonic "
                "ELSE excluded.key_tonic END, "
                "key_minor = CASE WHEN key_user_edited = 1 THEN key_minor "
                "ELSE excluded.key_minor END, "
                "key_user_edited = MAX(key_user_edited, excluded.key_user_edited), "
                "source_duration_us = COALESCE(excluded.source_duration_us, source_duration_us), "
                "algorithm_version = excluded.algorithm_version, "
                "analyzed_at_utc = excluded.analyzed_at_utc",
                (
                    track_id,
                    round(bpm, 3) if bpm is not None else None,
                    key.tonic if key is not None else None,
                    int(key.minor) if key is not None else None,
                    int(bpm_user_edited),
                    int(key_user_edited),
                    source_duration_us,
                    algorithm_version,
                    analyzed_at_utc,
                ),
            )

    def import_loudness(
        self,
        track_id: str,
        *,
        integrated_lufs: float | None,
        sample_peak_dbfs: float | None,
        loudness_version: int | None,
        source_duration_us: int | None,
    ) -> None:
        """Store a loudness measured elsewhere, with its version, leaving tempo and key alone."""
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO track_analysis (track_id, integrated_lufs, sample_peak_dbfs, "
                "loudness_version, source_duration_us) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET "
                "integrated_lufs = excluded.integrated_lufs, "
                "sample_peak_dbfs = excluded.sample_peak_dbfs, "
                "loudness_version = excluded.loudness_version, "
                "source_duration_us = COALESCE(excluded.source_duration_us, source_duration_us)",
                (track_id, integrated_lufs, sample_peak_dbfs, loudness_version, source_duration_us),
            )

    def mark_user_edited(self, track_ids: Iterable[str], field: str) -> None:
        """Flag ``field`` (``bpm`` or ``key``) as edited by the user for these tracks."""
        column = _FIELDS.get(field)
        if column is None:
            raise ValueError(f"only {sorted(_FIELDS)} can be flagged as edited")
        with self._database.transaction() as connection:
            for track_id in dict.fromkeys(track_ids):
                connection.execute(
                    f"INSERT INTO track_analysis (track_id, {column}) VALUES (?, 1) "
                    f"ON CONFLICT(track_id) DO UPDATE SET {column} = 1",
                    (track_id,),
                )

    def latest_change(self) -> int:
        """Return the sequence number of the newest row of the track data change log (0 if none)."""
        row = (
            self._database.connection()
            .execute("SELECT COALESCE(MAX(seq), 0) FROM track_data_changes")
            .fetchone()
        )
        return int(row[0])

    def changes_after(self, after: int, limit: int) -> list[tuple[int, str | None, str | None]]:
        """Return up to ``limit`` rows ``(seq, track_id, credit_key)`` with ``seq`` above ``after``.

        Oldest first. A row names a track (its tempo, key or loudness changed) or a credit (its
        correction changed); see migration 031.
        """
        rows = (
            self._database.connection()
            .execute(
                "SELECT seq, track_id, credit_key FROM track_data_changes "
                "WHERE seq > ? ORDER BY seq LIMIT ?",
                (after, limit),
            )
            .fetchall()
        )
        return [
            (
                int(row["seq"]),
                str(row["track_id"]) if row["track_id"] is not None else None,
                str(row["credit_key"]) if row["credit_key"] is not None else None,
            )
            for row in rows
        ]

    def is_current(self, analysis: TrackAnalysis | None, current_duration_us: int | None) -> bool:
        """Return whether ``analysis`` is a complete result that still fits the audio."""
        return (
            analysis is not None
            and analysis.analyzed
            and analysis.algorithm_version == ANALYSIS_ALGORITHM_VERSION
            and durations_agree(analysis.source_duration_us, current_duration_us)
        )

    def loudness_is_current(
        self, analysis: TrackAnalysis | None, current_duration_us: int | None
    ) -> bool:
        """Return whether the loudness of ``analysis`` was measured and still fits the audio.

        A track without it (analyzed before loudness existed, or never analyzed) is not
        fully analyzed: Analyze measures it.
        """
        return (
            analysis is not None
            and analysis.loudness_version == LOUDNESS_ALGORITHM_VERSION
            and durations_agree(analysis.source_duration_us, current_duration_us)
        )

    # ------------------------------------------------------------ waveform

    def save_waveform(
        self, track_id: str, points: WaveformPoints, source_duration_us: int | None
    ) -> None:
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO track_waveforms (track_id, duration_us, source_duration_us, "
                "points, algorithm_version, computed_at_utc) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET duration_us = excluded.duration_us, "
                "source_duration_us = excluded.source_duration_us, points = excluded.points, "
                "algorithm_version = excluded.algorithm_version, "
                "computed_at_utc = excluded.computed_at_utc",
                (
                    track_id,
                    points.duration_us,
                    source_duration_us,
                    points.to_bytes(),
                    WAVEFORM_ALGORITHM_VERSION,
                    _now(),
                ),
            )

    def waveforms_computed_since(self, cursor: str | None) -> tuple[list[str], str | None]:
        """Return the tracks whose waveform was computed at or after ``cursor``, and the new cursor.

        The cursor is the ``computed_at_utc`` of the newest row returned (``cursor`` again when
        none is newer). A row at exactly the cursor is returned again: the caller compares what it
        already sent, so a repeat costs a read and sends nothing.
        """
        connection = self._database.connection()
        if cursor is None:
            rows = connection.execute(
                "SELECT track_id, computed_at_utc FROM track_waveforms "
                "ORDER BY computed_at_utc, track_id"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT track_id, computed_at_utc FROM track_waveforms "
                "WHERE computed_at_utc >= ? ORDER BY computed_at_utc, track_id",
                (cursor,),
            ).fetchall()
        if not rows:
            return [], cursor
        return [str(row["track_id"]) for row in rows], str(rows[-1]["computed_at_utc"])

    def has_current_waveform(self, track_id: str, current_duration_us: int | None) -> bool:
        """Return whether a waveform of the current version fits the audio, without reading it."""
        row = (
            self._database.connection()
            .execute(
                "SELECT source_duration_us, algorithm_version, length(points) AS size "
                "FROM track_waveforms WHERE track_id = ?",
                (track_id,),
            )
            .fetchone()
        )
        return (
            row is not None
            and int(row["algorithm_version"]) == WAVEFORM_ALGORITHM_VERSION
            and durations_agree(row["source_duration_us"], current_duration_us)
            and int(row["size"] or 0) > 0
        )

    def load_waveform(
        self, track_id: str, current_duration_us: int | None
    ) -> WaveformPoints | None:
        """Return the stored waveform when it still fits the audio, else ``None``."""
        row = (
            self._database.connection()
            .execute(
                "SELECT duration_us, source_duration_us, points, algorithm_version "
                "FROM track_waveforms WHERE track_id = ?",
                (track_id,),
            )
            .fetchone()
        )
        if row is None or int(row["algorithm_version"]) != WAVEFORM_ALGORITHM_VERSION:
            return None
        if not durations_agree(row["source_duration_us"], current_duration_us):
            return None
        try:
            return WaveformPoints.from_bytes(int(row["duration_us"]), bytes(row["points"]))
        except ValueError:
            return None


def _analysis_from_row(row: sqlite3.Row) -> TrackAnalysis:
    tonic = row["key_tonic"]
    minor = row["key_minor"]
    key = MusicalKey(int(tonic), bool(minor)) if tonic is not None and minor is not None else None
    return TrackAnalysis(
        track_id=str(row["track_id"]),
        bpm=float(row["bpm"]) if row["bpm"] is not None else None,
        key=key,
        bpm_user_edited=bool(row["bpm_user_edited"]),
        key_user_edited=bool(row["key_user_edited"]),
        source_duration_us=row["source_duration_us"],
        algorithm_version=row["algorithm_version"],
        analyzed_at_utc=row["analyzed_at_utc"],
        integrated_lufs=_optional_float(row["integrated_lufs"]),
        sample_peak_dbfs=_optional_float(row["sample_peak_dbfs"]),
        loudness_version=row["loudness_version"],
    )


def _optional_float(value: float | None) -> float | None:
    return float(value) if value is not None else None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
