"""Core additions of plan 149: drops on sidebar rows (C5), navigation to a track (C6) and the save
dialog (C8). The workspace's revealTrack is a recording function and the window's save dialog is the
signal the UI model emits: no window is shown here (the live drop is in ``test_sidebar_drop_149``).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QStandardPaths, QUrl
from tests.plugins import test_chapters_contract as contract

from mtee.models.plugin_rows_model import PluginRowsModel
from mtee.models.plugin_ui_model import PluginUiModel
from mtee.persistence.database import Database
from mtee.persistence.settings_repository import SettingsRepository
from mtee.plugins.api import (
    CapabilityUnavailableError,
    PluginContext,
    PluginManifest,
    SidebarSection,
)
from mtee.plugins.context import PluginHost
from mtee.plugins.contributions import check_contributions
from mtee.plugins.loader import PluginStatus

# The database fixture and the record stand-in of the chapters tests.
database = contract.database
_Record = contract._Record
_MANIFEST = PluginManifest("probe", "Probe", "", "1.0.0", 1, "mtee.plugins.probe:create")


def _host(
    database: Database,
    base: Path,
    *,
    library_track: dict[str, Any] | None = None,
    reveal_track: Callable[[str, str], None] | None = None,
) -> PluginHost:
    library = MagicMock()
    library.roots.return_value = []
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
        reveal_track=reveal_track,
    )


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


def _section(
    on_drop: Callable[[str, str], None] | None, keys: tuple[str, ...] = ("probe.item",)
) -> SidebarSection:
    return SidebarSection(
        "lists",
        "Lists",
        "explorer",
        PluginRowsModel([{"id": "r1", "name": "Row one"}]),
        drop_keys=keys,
        on_drop=on_drop,
    )


def _shown(*contributions: Any) -> PluginUiModel:
    shown = PluginUiModel()
    shown.register(cast(Any, [_Record("probe", PluginStatus.RUNNING, list(contributions))]))
    return shown


# --- C5: drops on the rows of a sidebar section -------------------------------------------


def test_drop_keys_and_on_drop_are_checked_before_they_are_registered() -> None:
    def on_drop(row_id: str, payload: str) -> None:
        pass

    check_contributions("probe", [_section(on_drop)])
    check_contributions("probe", [_section(None, ())])

    with pytest.raises(ValueError, match="has drop keys and no on_drop"):
        check_contributions("probe", [_section(None)])
    with pytest.raises(ValueError, match="has an on_drop and no drop keys"):
        check_contributions("probe", [_section(on_drop, ())])
    with pytest.raises(ValueError, match="not a non-empty text"):
        check_contributions("probe", [_section(on_drop, ("  ",))])
    with pytest.raises(ValueError, match="not a non-empty text"):
        check_contributions("probe", [_section(on_drop, (3,))])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="not a tuple"):
        check_contributions(
            "probe",
            [
                SidebarSection(
                    "lists",
                    "Lists",
                    "explorer",
                    PluginRowsModel([]),
                    drop_keys=["probe.item"],  # type: ignore[arg-type]
                    on_drop=on_drop,
                )
            ],
        )
    with pytest.raises(ValueError, match="needs a function that is not callable"):
        check_contributions("probe", [_section("not a function")])  # type: ignore[arg-type]


def test_the_drop_keys_are_listed_with_the_section() -> None:
    shown = _shown(_section(lambda row_id, payload: None))

    sections = cast(list[dict[str, Any]], shown.sections("explorer"))

    assert sections[0]["key"] == "probe.lists"
    assert sections[0]["dropKeys"] == ["probe.item"]


def test_drop_on_section_row_calls_on_drop_with_the_row_and_the_payload() -> None:
    calls: list[tuple[str, str]] = []
    shown = _shown(_section(lambda row_id, payload: calls.append((row_id, payload))))

    shown.dropOnSectionRow("probe.lists", "r1", "transition-7")

    assert calls == [("r1", "transition-7")]


def test_a_raising_on_drop_is_announced_once_and_does_not_raise() -> None:
    def broken(row_id: str, payload: str) -> None:
        raise RuntimeError("no room in the group")

    shown = _shown(_section(broken))
    notices: list[str] = []
    shown.noticeRaised.connect(notices.append)

    shown.dropOnSectionRow("probe.lists", "r1", "transition-7")
    shown.dropOnSectionRow("probe.lists", "r1", "transition-7")

    assert len(notices) == 1
    assert "Probe" in notices[0] and "no room in the group" in notices[0]


def test_a_drop_on_an_unknown_section_does_nothing() -> None:
    calls: list[tuple[str, str]] = []
    shown = _shown(_section(lambda row_id, payload: calls.append((row_id, payload))))

    shown.dropOnSectionRow("probe.missing", "r1", "transition-7")

    assert calls == []


# --- C6: navigation to a track ------------------------------------------------------------


def test_reveal_track_calls_the_workspace_with_an_empty_source(
    database: Database, tmp_path: Path
) -> None:
    calls: list[tuple[str, str]] = []
    host = _host(
        database,
        tmp_path,
        library_track={"id": "lib-1"},
        reveal_track=lambda track_id, source: calls.append((track_id, source)),
    )
    context = host.context_for(_MANIFEST)

    context.navigation.reveal_track("lib-1")

    assert calls == [("lib-1", "")]


def test_reveal_track_refuses_a_worker_thread_and_changes_nothing(
    database: Database, tmp_path: Path
) -> None:
    calls: list[tuple[str, str]] = []
    host = _host(
        database,
        tmp_path,
        library_track={"id": "lib-1"},
        reveal_track=lambda track_id, source: calls.append((track_id, source)),
    )
    context = host.context_for(_MANIFEST)

    _, error = _in_worker(lambda: context.navigation.reveal_track("lib-1"))

    assert isinstance(error, RuntimeError)
    assert "graphical thread" in str(error)
    assert calls == []


def test_reveal_track_refuses_an_unknown_track_with_a_lookup_error(
    database: Database, tmp_path: Path
) -> None:
    calls: list[tuple[str, str]] = []
    host = _host(
        database,
        tmp_path,
        library_track={},
        reveal_track=lambda track_id, source: calls.append((track_id, source)),
    )
    context = host.context_for(_MANIFEST)

    with pytest.raises(LookupError, match="not in the library"):
        context.navigation.reveal_track("missing")
    assert calls == []


def test_navigation_is_unavailable_without_a_workspace(database: Database, tmp_path: Path) -> None:
    context = _host(database, tmp_path).context_for(_MANIFEST)

    with pytest.raises(CapabilityUnavailableError):
        context.navigation.reveal_track("lib-1")


# --- C8: the save dialog ------------------------------------------------------------------


def _wired(
    database: Database, tmp_path: Path
) -> tuple[PluginContext, PluginUiModel, list[tuple[Any, ...]]]:
    """A context, the UI model that answers its dialog requests, and what the window was asked."""
    host = _host(database, tmp_path)
    shown = PluginUiModel()
    shown.register(cast(Any, []))
    host.saveFileRequested.connect(shown.request_save_file)
    asked: list[tuple[Any, ...]] = []
    shown.saveFileRequested.connect(lambda *args: asked.append(args))
    return host.context_for(_MANIFEST), shown, asked


def test_save_file_asks_the_window_and_the_chosen_path_reaches_the_callback(
    database: Database, tmp_path: Path
) -> None:
    context, shown, asked = _wired(database, tmp_path)
    folder = tmp_path / "exports"
    folder.mkdir()
    chosen: list[Path | None] = []

    context.dialogs.save_file(
        "Export to Rekordbox",
        "My set.xml",
        ["Rekordbox XML (*.xml)"],
        chosen.append,
        folder=str(folder),
    )

    assert len(asked) == 1
    request_id, title, name, filters, folder_url = asked[0]
    assert (title, name, filters) == (
        "Export to Rekordbox",
        "My set.xml",
        ["Rekordbox XML (*.xml)"],
    )
    assert Path(QUrl(folder_url).toLocalFile()) == folder
    assert chosen == []

    shown.saveFileChosen(request_id, QUrl.fromLocalFile(str(folder / "My set.xml")).toString())

    assert chosen == [folder / "My set.xml"]


def test_save_file_cancelled_calls_the_callback_with_none(
    database: Database, tmp_path: Path
) -> None:
    context, shown, asked = _wired(database, tmp_path)
    chosen: list[Path | None] = []

    context.dialogs.save_file("Export", "set.xml", ["XML (*.xml)"], chosen.append)
    shown.saveFileChosen(asked[0][0], "")
    shown.saveFileChosen(asked[0][0], "")  # an answer that came twice is ignored

    assert chosen == [None]


def test_save_file_starts_in_the_documents_folder_when_the_folder_is_missing(
    database: Database, tmp_path: Path
) -> None:
    context, _shown, asked = _wired(database, tmp_path)

    context.dialogs.save_file(
        "Export", "set.xml", ["XML (*.xml)"], lambda path: None, folder=str(tmp_path / "gone")
    )

    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    assert Path(QUrl(asked[0][4]).toLocalFile()) == Path(documents)


def test_save_file_refuses_a_worker_thread_and_asks_nothing(
    database: Database, tmp_path: Path
) -> None:
    context, _shown, asked = _wired(database, tmp_path)

    _, error = _in_worker(
        lambda: context.dialogs.save_file("Export", "set.xml", ["XML (*.xml)"], lambda path: None)
    )

    assert isinstance(error, RuntimeError)
    assert "graphical thread" in str(error)
    assert asked == []


def test_a_failing_save_callback_is_logged_and_does_not_raise(
    database: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    context, shown, asked = _wired(database, tmp_path)

    def broken(path: Path | None) -> None:
        raise OSError("disk gone")

    context.dialogs.save_file("Export", "set.xml", ["XML (*.xml)"], broken)
    with caplog.at_level(logging.ERROR):
        shown.saveFileChosen(asked[0][0], "")

    assert any("saving a file" in record.getMessage() for record in caplog.records)


def test_the_dialogs_and_navigation_are_unavailable_in_a_bare_context(tmp_path: Path) -> None:
    bare = PluginContext(
        plugin_id="probe",
        database=cast(Any, MagicMock()),
        library=cast(Any, MagicMock()),
        playlists=cast(Any, MagicMock()),
        jobs=cast(Any, MagicMock()),
        files=cast(Any, MagicMock()),
        settings=cast(Any, MagicMock()),
        base_dir=tmp_path,
        notify=lambda text: None,
        log=logging.getLogger("mtee.plugins.probe"),
    )

    with pytest.raises(CapabilityUnavailableError):
        bare.navigation.reveal_track("lib-1")
    with pytest.raises(CapabilityUnavailableError):
        bare.dialogs.save_file("Export", "set.xml", [], lambda path: None)
