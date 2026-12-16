"""Core additions of plan 148: the track being played (C1), plugin shortcuts (C2), the actions of a
tracklist entry (C3), the replacement of a sidecar file (C4), and the ``ref`` of a chapter.

The Recycle Bin is a fake that moves the file into a bin folder, the player is a published state
read from a list, and the workspace's play path is a recording function. No audio file and no real
Recycle Bin is touched. Fixtures and helpers come from ``test_chapters_contract``.
"""

from __future__ import annotations

import dataclasses
import re
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from tests.plugins import test_chapters_contract as contract

import mtee.plugins.context as context_module
from mtee.domain.playback import PlaybackState, PlaybackStatus
from mtee.models.chapters_model import chapter_row
from mtee.models.plugin_ui_model import (
    CORE_SHORTCUT_SEQUENCES,
    PluginUiModel,
    _sequence_key,
)
from mtee.persistence.database import Database
from mtee.persistence.settings_repository import SettingsRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.plugins.api import (
    CapabilityUnavailableError,
    Chapter,
    ChapterAction,
    PlayingTrack,
    PluginContext,
    PluginManifest,
    Shortcut,
)
from mtee.plugins.context import PluginHost
from mtee.plugins.contributions import check_contributions
from mtee.plugins.loader import PluginStatus
from mtee.services.trash_service import TrashServiceError

# The fixtures and the record stand-in of the chapters tests, bound here under their own names.
database = contract.database
library_root = contract.library_root
_Record = contract._Record

_MANIFEST = PluginManifest("probe", "Probe", "", "1.0.0", 1, "mtee.plugins.probe:create")
_QML_SHORTCUTS = Path(__file__).resolve().parents[2] / "src/mtee/qml/components/AppShortcuts.qml"


class _BinTrash:
    """Stands for the TrashService: it moves the file into a bin folder, as the Recycle Bin does."""

    def __init__(self, bin_dir: Path, error: BaseException | None = None) -> None:
        self.bin_dir = bin_dir
        self.error = error
        self.recycled: list[Path] = []

    def recycle(self, path: Path | str) -> str:
        if self.error is not None:
            raise self.error
        source = Path(path)
        self.recycled.append(source)
        self.bin_dir.mkdir(exist_ok=True)
        shutil.move(str(source), str(self.bin_dir / source.name))
        return "item"


def _host(
    database: Database,
    base: Path,
    library_root: Path,
    *,
    trash: _BinTrash | None = None,
    playback: Callable[[], PlaybackState] | None = None,
    play_track_at: Callable[[str, float], None] | None = None,
    library_track: dict[str, Any] | None = None,
) -> PluginHost:
    library = MagicMock()
    library.roots.return_value = [{"path": str(library_root)}]
    library.track.return_value = library_track if library_track is not None else {}
    return PluginHost(
        data_dir=base / "data",
        database=database,
        settings=SettingsRepository(database),
        library=library,
        playlists=cast(Any, MagicMock()),
        jobs=cast(Any, MagicMock()),
        file_moves=cast(Any, MagicMock()),
        recycle=cast(Any, MagicMock()),
        roots=cast(Any, MagicMock()),
        refresh_playlists=lambda: None,
        source_tracks=SourceTrackRepository(database),
        trash=cast(Any, trash),
        playback=playback,
        play_track_at=play_track_at,
    )


def _context(host: PluginHost) -> PluginContext:
    return host.context_for(_MANIFEST)


def _in_worker(call: Callable[[], Any]) -> tuple[Any, BaseException | None]:
    """Run ``call`` on a thread of its own; return (its value, what it raised)."""
    outcome: list[tuple[Any, BaseException | None]] = []

    def run() -> None:
        try:
            outcome.append((call(), None))
        except BaseException as error:
            outcome.append((None, error))

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(10)
    return outcome[0] if outcome else (None, None)


def _no_play(track_id: str, seconds: float) -> None:
    """A play path that does nothing, for the tests that only read the player."""


def _state(**changes: Any) -> PlaybackState:
    return dataclasses.replace(PlaybackState(), **changes)


def _register(*records: _Record) -> PluginUiModel:
    shown = PluginUiModel()
    shown.register(cast(Any, list(records)))
    return shown


def _shortcut_rows(shown: PluginUiModel) -> list[dict[str, str]]:
    return cast(list[dict[str, str]], shown.shortcuts)


def _temporaries(folder: Path, name: str) -> list[Path]:
    return sorted(folder.glob(f".{name}.mtee-*.tmp"))


# --- C0: Chapter.ref ----------------------------------------------------------------------


def test_chapter_ref_is_carried_through_the_chapter_row() -> None:
    row = chapter_row(Chapter(12.5, "Song", "Artist", "lib-1", ref="7"))

    assert row == {
        "start": 12.5,
        "title": "Song",
        "artist": "Artist",
        "trackId": "lib-1",
        "time": "0:12",
        "ref": "7",
    }
    assert chapter_row(Chapter(0.0, "Plain"))["ref"] == ""


# --- C1: the player -----------------------------------------------------------------------


def test_current_is_none_when_nothing_is_loaded(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    context = _context(
        _host(
            database,
            tmp_path,
            library_root,
            playback=lambda: PlaybackState(),
            play_track_at=_no_play,
        )
    )

    assert context.player.current() is None


def test_current_reads_the_track_position_and_state_from_any_thread(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    state = _state(status=PlaybackStatus.PLAYING, current_id="lib-1", position_us=12_500_000)
    context = _context(
        _host(database, tmp_path, library_root, playback=lambda: state, play_track_at=_no_play)
    )

    assert context.player.current() == PlayingTrack("lib-1", 12.5, True)
    seen, error = _in_worker(context.player.current)
    assert error is None
    assert seen == PlayingTrack("lib-1", 12.5, True)

    paused = _state(status=PlaybackStatus.PAUSED, current_id="lib-1", position_us=3_000_000)
    context = _context(
        _host(database, tmp_path, library_root, playback=lambda: paused, play_track_at=_no_play)
    )
    assert context.player.current() == PlayingTrack("lib-1", 3.0, False)


def test_play_at_refuses_a_worker_thread_and_changes_nothing(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    calls: list[tuple[str, float]] = []
    context = _context(
        _host(
            database,
            tmp_path,
            library_root,
            playback=lambda: PlaybackState(),
            play_track_at=lambda track_id, seconds: calls.append((track_id, seconds)),
            library_track={"id": "lib-1"},
        )
    )

    _, error = _in_worker(lambda: context.player.play_at("lib-1", 10.0))

    assert isinstance(error, RuntimeError)
    assert "graphical thread" in str(error)
    assert calls == []


def test_play_at_on_the_graphical_thread_calls_the_play_path(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    calls: list[tuple[str, float]] = []
    context = _context(
        _host(
            database,
            tmp_path,
            library_root,
            playback=lambda: PlaybackState(),
            play_track_at=lambda track_id, seconds: calls.append((track_id, seconds)),
            library_track={"id": "lib-1"},
        )
    )

    context.player.play_at("lib-1", 15.0)
    context.player.play_at("lib-1", -4.0)

    assert calls == [("lib-1", 15.0), ("lib-1", 0.0)]


def test_play_at_refuses_an_unknown_track_with_a_lookup_error(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    calls: list[tuple[str, float]] = []
    context = _context(
        _host(
            database,
            tmp_path,
            library_root,
            playback=lambda: PlaybackState(),
            play_track_at=lambda track_id, seconds: calls.append((track_id, seconds)),
            library_track={},
        )
    )

    with pytest.raises(LookupError, match="not in the library"):
        context.player.play_at("missing", 1.0)
    assert calls == []


def test_the_player_is_unavailable_without_a_player(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    context = _context(_host(database, tmp_path, library_root))

    with pytest.raises(CapabilityUnavailableError):
        context.player.current()
    with pytest.raises(CapabilityUnavailableError):
        context.player.play_at("lib-1", 1.0)


# --- C2: shortcuts ------------------------------------------------------------------------


def test_a_shortcut_is_checked_before_it_is_registered() -> None:
    def run() -> None:
        return None

    check_contributions("p", [Shortcut("save_transition", "Ctrl+T", "Save transition", run)])

    with pytest.raises(ValueError, match="lowercase snake_case"):
        check_contributions("p", [Shortcut("Save-It", "Ctrl+T", "Save", run)])
    with pytest.raises(ValueError, match="has no sequence"):
        check_contributions("p", [Shortcut("save_it", "  ", "Save", run)])
    with pytest.raises(ValueError, match="has no label"):
        check_contributions("p", [Shortcut("save_it", "Ctrl+T", "", run)])
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("p", [Shortcut("save_it", "Ctrl+T", "Save", "run")])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="declared twice"):
        check_contributions(
            "p",
            [
                Shortcut("save_it", "Ctrl+T", "Save", run),
                Shortcut("save_it", "Ctrl+Y", "Again", run),
            ],
        )


def test_a_registered_shortcut_is_listed_with_its_plugin_name(qtbot: Any) -> None:
    runs: list[str] = []
    shown = _register(
        _Record(
            "rekordbox",
            PluginStatus.RUNNING,
            [
                Shortcut(
                    "save_transition", "Ctrl+T", "Save transition", lambda: runs.append("saved")
                )
            ],
        )
    )

    assert shown.active is True
    assert shown.shortcuts == [
        {
            "id": "rekordbox.save_transition",
            "sequence": "Ctrl+T",
            "label": "Save transition",
            "plugin": "Rekordbox",
        }
    ]
    shown.runShortcut("rekordbox.save_transition")
    assert runs == ["saved"]
    shown.runShortcut("rekordbox.unknown")
    assert runs == ["saved"]


def test_a_shortcut_of_a_stopped_plugin_is_not_registered() -> None:
    shown = _register(
        _Record(
            "rekordbox", PluginStatus.DISABLED, [Shortcut("save", "Ctrl+T", "Save", lambda: None)]
        )
    )

    assert shown.shortcuts == []


def test_a_shortcut_with_a_core_sequence_is_refused_and_announced_once(qtbot: Any) -> None:
    runs: list[str] = []
    shown = PluginUiModel()
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)
    shown.register(
        cast(
            Any,
            [
                _Record(
                    "greedy",
                    PluginStatus.RUNNING,
                    [
                        Shortcut("undo_it", "Ctrl+Z", "Undo", lambda: runs.append("undo")),
                        Shortcut("back_it", "ctrl+z", "Back", lambda: runs.append("back")),
                        Shortcut("leave_it", "Escape", "Leave", lambda: runs.append("leave")),
                        Shortcut("fine_it", "Ctrl+Alt+T", "Fine", lambda: runs.append("fine")),
                    ],
                )
            ],
        )
    )

    assert [item["id"] for item in _shortcut_rows(shown)] == ["greedy.fine_it"]
    shown.runShortcut("greedy.undo_it")
    assert runs == []
    assert len(notices) == 3
    assert "Ctrl+Z" in notices[0] and "MTEE already uses it" in notices[0]
    assert "Escape" in notices[2]


def test_a_shortcut_of_an_earlier_plugin_refuses_the_same_sequence(qtbot: Any) -> None:
    shown = PluginUiModel()
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)
    shown.register(
        cast(
            Any,
            [
                _Record(
                    "alpha",
                    PluginStatus.RUNNING,
                    [Shortcut("open_it", "Ctrl+T", "Open", lambda: None)],
                ),
                _Record(
                    "beta",
                    PluginStatus.RUNNING,
                    [Shortcut("save_it", "ctrl+t", "Save", lambda: None)],
                ),
            ],
        )
    )

    assert [item["plugin"] for item in _shortcut_rows(shown)] == ["Alpha"]
    assert len(notices) == 1
    assert notices[0] == "The plugin Beta cannot use the shortcut ctrl+t: Alpha already uses it."


def test_a_failing_shortcut_is_announced_and_does_not_raise(qtbot: Any) -> None:
    def fail() -> None:
        raise RuntimeError("the library is locked")

    shown = PluginUiModel()
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)
    shown.register(
        cast(
            Any,
            [
                _Record(
                    "rekordbox", PluginStatus.RUNNING, [Shortcut("save", "Ctrl+T", "Save", fail)]
                )
            ],
        )
    )

    shown.runShortcut("rekordbox.save")
    shown.runShortcut("rekordbox.save")

    assert len(notices) == 1
    assert "running a shortcut" in notices[0]
    assert "the library is locked" in notices[0]


def test_the_core_sequences_list_matches_the_app_shortcuts_file() -> None:
    text = _QML_SHORTCUTS.read_text(encoding="utf-8")
    values: set[str] = set(re.findall(r'\bsequence:\s*"((?:[^"\\]|\\.)*)"', text))
    for group in re.findall(r"\bsequences:\s*\[([^\]]*)\]", text):
        values.update(re.findall(r'"((?:[^"\\]|\\.)*)"', group))
    # "Alt+" + (index + 1) and "Ctrl+" + (index + 1) are numbered: the list holds their numbers.
    values = {value for value in values if not value.endswith("+")}
    listed = {_sequence_key(sequence) for sequence in CORE_SHORTCUT_SEQUENCES}

    assert values, "no shortcut was read from AppShortcuts.qml"
    for value in values:
        # QML writes a backslash as \\ inside its strings.
        sequence = value.replace("\\\\", "\\")
        assert _sequence_key(sequence) in listed, f"{sequence} is missing from the core list"
    assert _sequence_key("Ctrl+S") in listed and _sequence_key("Ctrl+A") in listed


# --- C3: actions of a tracklist entry -----------------------------------------------------


def _entry(ref: str = "5") -> dict[str, Any]:
    return {
        "start": 12.5,
        "title": "Song",
        "artist": "Artist",
        "trackId": "lib-1",
        "time": "0:12",
        "ref": ref,
    }


def test_chapter_actions_are_listed_for_an_entry_when_enabled(qtbot: Any) -> None:
    runs: list[tuple[str, int, Chapter]] = []
    remove = ChapterAction(
        "remove_entry",
        "Remove from tracklist",
        lambda track_id, index, chapter: runs.append((track_id, index, chapter)),
        enabled=lambda track_id, chapter: chapter.ref == "5",
    )
    plain = ChapterAction("plain", "Plain", lambda track_id, index, chapter: None)
    shown = _register(_Record("probe", PluginStatus.RUNNING, [remove, plain]))

    assert shown.chapterActions("rec-1", _entry("5")) == [
        {"id": "probe.remove_entry", "label": "Remove from tracklist"},
        {"id": "probe.plain", "label": "Plain"},
    ]
    assert shown.chapterActions("rec-1", _entry("6")) == [{"id": "probe.plain", "label": "Plain"}]

    shown.runChapterAction("probe.remove_entry", "rec-1", 3, _entry("5"))
    assert runs == [("rec-1", 3, Chapter(12.5, "Song", "Artist", "lib-1", ref="5"))]
    shown.runChapterAction("probe.unknown", "rec-1", 3, _entry("5"))
    assert len(runs) == 1


def test_an_enabled_test_that_raises_hides_the_action_and_is_announced(qtbot: Any) -> None:
    def broken(track_id: str, chapter: Chapter) -> bool:
        raise ValueError("no ref")

    shown = PluginUiModel()
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)
    shown.register(
        cast(
            Any,
            [
                _Record(
                    "probe",
                    PluginStatus.RUNNING,
                    [ChapterAction("remove_entry", "Remove", lambda *_: None, enabled=broken)],
                )
            ],
        )
    )

    assert shown.chapterActions("rec-1", _entry()) == []
    assert shown.chapterActions("rec-1", _entry()) == []
    assert len(notices) == 1
    assert "reading a chapter action" in notices[0]


def test_a_chapter_action_that_raises_is_announced_and_does_not_raise(qtbot: Any) -> None:
    def fail(track_id: str, index: int, chapter: Chapter) -> None:
        raise OSError("the cue is locked")

    shown = PluginUiModel()
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)
    shown.register(
        cast(
            Any,
            [
                _Record(
                    "probe", PluginStatus.RUNNING, [ChapterAction("remove_entry", "Remove", fail)]
                )
            ],
        )
    )

    shown.runChapterAction("probe.remove_entry", "rec-1", 0, _entry())

    assert len(notices) == 1
    assert "the cue is locked" in notices[0]


def test_chapter_actions_are_checked_before_they_are_registered() -> None:
    def run(track_id: str, index: int, chapter: Chapter) -> None:
        return None

    check_contributions("p", [ChapterAction("remove_entry", "Remove", run)])

    with pytest.raises(ValueError, match="lowercase snake_case"):
        check_contributions("p", [ChapterAction("Remove", "Remove", run)])
    with pytest.raises(ValueError, match="has no label"):
        check_contributions("p", [ChapterAction("remove_entry", " ", run)])
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("p", [ChapterAction("remove_entry", "Remove", run, enabled="yes")])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="declared twice"):
        check_contributions(
            "p",
            [
                ChapterAction("remove_entry", "Remove", run),
                ChapterAction("remove_entry", "Again", run),
            ],
        )


# --- C4: files.replace_sidecar ------------------------------------------------------------


def test_replace_sidecar_replaces_the_content_and_sends_the_old_file_to_the_bin(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _BinTrash(tmp_path / "bin")
    context = _context(_host(database, tmp_path, library_root, trash=trash))
    cue = library_root / "album" / "recording.cue"
    cue.parent.mkdir()
    cue.write_bytes(b"OLD")

    result, error = _in_worker(lambda: context.files.replace_sidecar(cue, b"NEW"))

    assert error is None
    assert result == cue
    assert cue.read_bytes() == b"NEW"
    assert (tmp_path / "bin" / "recording.cue").read_bytes() == b"OLD"
    assert trash.recycled == [cue]
    assert _temporaries(cue.parent, "recording.cue") == []


def test_replace_sidecar_refuses_what_is_not_a_library_sidecar(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _BinTrash(tmp_path / "bin")
    context = _context(_host(database, tmp_path, library_root, trash=trash))
    outside = tmp_path / "exports" / "recording.cue"
    outside.parent.mkdir()
    outside.write_bytes(b"OLD")
    audio = library_root / "album" / "song.wav"
    audio.parent.mkdir()
    audio.write_bytes(b"audio")
    flac = library_root / "album" / "song.flac"
    flac.write_bytes(b"audio")
    folder = library_root / "album" / "folder.cue"
    folder.mkdir()
    missing = library_root / "album" / "gone.cue"

    _, outside_error = _in_worker(lambda: context.files.replace_sidecar(outside, b"NEW"))
    _, audio_error = _in_worker(lambda: context.files.replace_sidecar(audio, b"NEW"))
    _, flac_error = _in_worker(lambda: context.files.replace_sidecar(flac, b"NEW"))
    _, folder_error = _in_worker(lambda: context.files.replace_sidecar(folder, b"NEW"))
    _, missing_error = _in_worker(lambda: context.files.replace_sidecar(missing, b"NEW"))

    assert isinstance(outside_error, ValueError) and "outside the library" in str(outside_error)
    assert isinstance(audio_error, ValueError) and "Only a sidecar" in str(audio_error)
    assert isinstance(flac_error, ValueError)
    assert isinstance(folder_error, ValueError)
    assert isinstance(missing_error, FileNotFoundError)
    assert outside.read_bytes() == b"OLD"
    assert audio.read_bytes() == b"audio"
    assert trash.recycled == []


def test_replace_sidecar_refuses_the_graphical_thread(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _BinTrash(tmp_path / "bin")
    context = _context(_host(database, tmp_path, library_root, trash=trash))
    cue = library_root / "recording.cue"
    cue.write_bytes(b"OLD")

    with pytest.raises(RuntimeError, match="graphical thread"):
        context.files.replace_sidecar(cue, b"NEW")
    assert cue.read_bytes() == b"OLD"
    assert trash.recycled == []


def test_replace_sidecar_keeps_the_old_file_when_the_bin_refuses(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    trash = _BinTrash(tmp_path / "bin", error=TrashServiceError("the bin is unavailable"))
    context = _context(_host(database, tmp_path, library_root, trash=trash))
    cue = library_root / "recording.cue"
    cue.write_bytes(b"OLD")

    _, error = _in_worker(lambda: context.files.replace_sidecar(cue, b"NEW"))

    assert isinstance(error, OSError)
    assert "Recycle Bin" in str(error)
    assert cue.read_bytes() == b"OLD"
    assert _temporaries(library_root, "recording.cue") == []


def test_replace_sidecar_says_where_the_content_is_when_the_rename_fails(
    database: Database, tmp_path: Path, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trash = _BinTrash(tmp_path / "bin")
    context = _context(_host(database, tmp_path, library_root, trash=trash))
    cue = library_root / "recording.cue"
    cue.write_bytes(b"OLD")

    def refuse(source: Any, target: Any) -> None:
        raise OSError("the file is locked")

    monkeypatch.setattr(context_module.os, "replace", refuse)

    _, error = _in_worker(lambda: context.files.replace_sidecar(cue, b"NEW"))

    assert isinstance(error, OSError)
    assert "Recycle Bin" in str(error)
    temporaries = _temporaries(library_root, "recording.cue")
    assert len(temporaries) == 1
    assert temporaries[0].name in str(error)
    assert temporaries[0].read_bytes() == b"NEW"
    assert (tmp_path / "bin" / "recording.cue").read_bytes() == b"OLD"


def test_replace_sidecar_is_unavailable_without_the_bin(
    database: Database, tmp_path: Path, library_root: Path
) -> None:
    context = _context(_host(database, tmp_path, library_root, trash=None))
    cue = library_root / "recording.cue"
    cue.write_bytes(b"OLD")

    _, error = _in_worker(lambda: context.files.replace_sidecar(cue, b"NEW"))

    assert isinstance(error, CapabilityUnavailableError)
    assert cue.read_bytes() == b"OLD"
