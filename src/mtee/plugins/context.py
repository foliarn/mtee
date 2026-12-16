"""The services a plugin receives, built from the core services of the running application.

``PluginHost`` is created once the core services exist. It builds one ``PluginContext`` per
plugin, with adapters that expose only what the plugin interface lists: nothing else of the
core is reachable from a context.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, Qt, Signal, Slot

from mtee.domain.artist_index import OVERRIDE_MODES, split_credit_parts
from mtee.domain.artists import clean_name, normalize_key
from mtee.domain.job_summaries import SummaryFn
from mtee.domain.musical_key import MusicalKey
from mtee.domain.playback import PlaybackState
from mtee.domain.source_tracks import NonFileTrackError, SourceTrack, SourceTrackEntry
from mtee.domain.time import MICROSECONDS_PER_SECOND
from mtee.domain.tracks import TrackId
from mtee.domain.waveform import WaveformPoints
from mtee.models.status_bar_model import StatusBarModel, StatusState, make_status_state
from mtee.persistence.analysis_repository import AnalysisRepository
from mtee.persistence.credit_override_repository import CreditOverrideRepository
from mtee.persistence.database import Database
from mtee.persistence.library_repository import LibraryRepository, normalize_path
from mtee.persistence.play_log_repository import PlayLogEvent, PlayLogRepository
from mtee.persistence.settings_repository import SettingsRepository
from mtee.persistence.source_track_repository import SourceTrackRepository
from mtee.plugin_helper import HelperSetup
from mtee.plugins.api import (
    CapabilityUnavailableError,
    CreditCorrection,
    FileMoveResult,
    JobId,
    JobTask,
    LibraryRoot,
    LibraryTrack,
    PlayingTrack,
    PlaylistEntry,
    PlaylistInfo,
    PlaylistSnapshot,
    PluginContext,
    PluginManifest,
    SettingNotSyncedError,
    StartupTask,
    TrackAnalysisData,
    TrackData,
    TrackLoudnessData,
    TrackWaveform,
)
from mtee.plugins.loader import LoadedPlugin, PluginManager, PluginStatus
from mtee.plugins.synced_settings import (
    SYNCED_SETTING_KEYS,
    normalize_synced_value,
)
from mtee.services.content_replacement import ContentReplacement
from mtee.services.data_privacy import validate_backup
from mtee.services.ffmpeg_runtime import FfmpegRuntime, FfmpegRuntimeError
from mtee.services.file_access import FileAccessCoordinator
from mtee.services.file_move_service import FileMoveService
from mtee.services.jobs import JobService
from mtee.services.playlist_service import PlaylistService
from mtee.services.profile_service import ProfileService
from mtee.services.track_identity import TrackIdentity
from mtee.services.trash_service import TrashService, TrashServiceError

__all__ = ["PluginHost", "RecycleRequests", "RootActions"]

PLUGIN_DATA_DIRECTORY = "plugin-data"
SETTINGS_PREFIX = "plugins"


class RootActions(Protocol):
    """The library actions of the workspace; they run on the graphical thread."""

    def addRoot(self, selected: str) -> str: ...

    def rescanRoot(self, root_id: str) -> str: ...


class RecycleRequests(Protocol):
    """The trash flow of the core: it asks the user to confirm before any file is recycled."""

    def request_recycle(self, raw_track_ids: list) -> None: ...


class PluginHost(QObject):
    """Builds the context of each plugin and carries its notices to the workspace.

    ``noticeRaised`` is the workspace message line. It is safe to emit from a job thread:
    Qt queues the signal to the graphical thread.
    """

    noticeRaised = Signal(str)
    uiRefreshRequested = Signal()
    dialogRequested = Signal(str, str)
    tabRequested = Signal(str, str)
    # A plugin asked for its own page in Plugins: (plugin id, page id or "").
    pluginPageRequested = Signal(str, str)
    # The track identifiers whose availability changed, or None for every track (plan 125.3).
    availabilityChanged = Signal(object)
    # A plugin asked for a save dialog (plan 149, C8): plugin id, dialog title, suggested name,
    # the name filters, the folder ("" for the platform's), and the callback of the answer.
    saveFileRequested = Signal(str, str, str, object, str, object)
    _callRequested = Signal(object)

    def __init__(
        self,
        *,
        data_dir: Path,
        database: Database,
        settings: SettingsRepository,
        library: LibraryRepository,
        playlists: PlaylistService,
        jobs: JobService,
        file_moves: FileMoveService,
        recycle: RecycleRequests,
        roots: RootActions,
        refresh_playlists: Callable[[], None],
        play_log: PlayLogRepository | None = None,
        device_id: str = "",
        analysis: AnalysisRepository | None = None,
        credit_overrides: CreditOverrideRepository | None = None,
        play_log_changed: Callable[[], None] | None = None,
        settings_applied: Callable[[Sequence[str]], None] | None = None,
        restore_proposed: Callable[[Path], None] | None = None,
        source_tracks: SourceTrackRepository | None = None,
        source_tracks_changed: Callable[[Sequence[str]], None] | None = None,
        file_access: FileAccessCoordinator | None = None,
        ffmpeg: FfmpegRuntime | None = None,
        content_replacement: ContentReplacement | None = None,
        track_identity: TrackIdentity | None = None,
        track_files_changed: Callable[[Sequence[str]], None] | None = None,
        profile: ProfileService | None = None,
        trash: TrashService | None = None,
        playback: Callable[[], PlaybackState] | None = None,
        play_track_at: Callable[[str, float], None] | None = None,
        reveal_track: Callable[[str, str], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        # The player behind ``context.player`` (plan 148, C1): ``playback`` reads the immutable
        # state the player publishes, ``play_track_at`` is the workspace's play path for one track.
        # Without both, the capability raises CapabilityUnavailableError.
        self._playback = playback
        self._play_track_at = play_track_at
        # The workspace's "Show in folder" behind ``navigation.reveal_track`` (plan 149, C6): it
        # receives the track id and the source ("" for the folder of the file).
        self._reveal_track = reveal_track
        # The Recycle Bin behind ``files.recycle_file`` (plan 147). Without one, the call raises
        # CapabilityUnavailableError.
        self._trash = trash
        # The profile service behind ``context.profile`` (remote plan 143 G). It must be the one the
        # Profile page uses: its listeners tell the page about a plugin's change. Without one, the
        # capability raises CapabilityUnavailableError.
        self._profile = profile
        self._data_dir = data_dir
        self._database = database
        self._settings = settings
        self._library = library
        self._playlists = playlists
        self._jobs = jobs
        self._file_moves = file_moves
        self._recycle = recycle
        self._roots = roots
        self._refresh_playlists = refresh_playlists
        # The file-access coordinator behind ``files.read_lease`` (remote plan 126.1). Without one,
        # the lease raises CapabilityUnavailableError.
        self._file_access = file_access
        # The file replacement behind ``files.replace_content`` (remote plan 126.4). Without one,
        # the call raises CapabilityUnavailableError.
        self._content_replacement = content_replacement
        # Keeping a track's identity between a file and a plugin source (remote plan 126.5):
        # behind ``track_sources.adopt`` and ``files.attach_file``. Without one they raise
        # CapabilityUnavailableError. ``track_files_changed`` receives, on the graphical thread,
        # the track ids whose file or source changed, so the views read them again.
        self._track_identity = track_identity
        self._track_files_changed = track_files_changed
        # The pinned FFmpeg runtime behind ``ffmpeg_path()``: the core's own, never PATH.
        self._ffmpeg = FfmpegRuntime() if ffmpeg is None else ffmpeg
        # The store capabilities of plan 125.6. Each is optional: a host built without one
        # gives its plugins a capability that raises CapabilityUnavailableError.
        self._play_log = play_log
        self._device_id = device_id
        self._analysis = analysis
        self._credit_overrides = credit_overrides
        self._play_log_changed = play_log_changed
        self._settings_applied = settings_applied
        self._restore_proposed = restore_proposed
        # Tracks without a file (plan 125.2). ``source_tracks_changed`` receives the track ids
        # that were added, changed, restored or removed, on the graphical thread.
        self._source_tracks = source_tracks
        self._source_tracks_changed = source_tracks_changed
        self._manager: PluginManager | None = None
        # The status bar of the window (plan 125.5); set by ``attach_status_bar``.
        self._status_bar: StatusBarModel | None = None
        # The graphical thread is the one that builds the host. Compared by identifier: asking Qt
        # for the current thread from a plain Python thread adopts that thread into Qt.
        self._graphical_thread = threading.get_ident()
        self._callRequested.connect(self._run_call, Qt.ConnectionType.QueuedConnection)

    def attach_plugin_manager(self, manager: PluginManager) -> None:
        """Let the contexts read the helper setup of each plugin from ``manager``.

        The setup is read when a plugin asks for it, so it always matches the libraries that the
        manager chose. Call this before ``load_enabled``.
        """
        self._manager = manager

    def attach_status_bar(self, model: StatusBarModel) -> None:
        """Let the status items of the plugins reach ``model``, the status bar of the window."""
        self._status_bar = model

    def context_for(self, manifest: PluginManifest) -> PluginContext:
        """Return the context of one plugin."""
        plugin_id = manifest.plugin_id
        log = logging.getLogger(f"mtee.plugins.{plugin_id}")
        return PluginContext(
            plugin_id=plugin_id,
            database=self._database,
            library=_Library(self._library, self._roots, self._require_graphical_thread),
            playlists=_Playlists(self._playlists, self._later_refresh_playlists),
            jobs=_Jobs(self._jobs),
            files=_Files(
                self._file_moves,
                self._recycle,
                self._call_later,
                library=self._library,
                file_access=self._file_access,
                purpose=f"plugin {plugin_id}",
                require_job_thread=self._require_job_thread,
                replacement=self._content_replacement,
                identity=self._track_identity,
                plugin_id=plugin_id,
                changed=self._files_changed,
                trash=self._trash,
            ),
            settings=_ScopedSettings(self._settings, plugin_id),
            base_dir=self._data_dir / PLUGIN_DATA_DIRECTORY / plugin_id,
            notify=self.notify,
            log=log,
            refresh_ui=self._request_ui_refresh,
            run_on_gui=lambda call: self._run_on_gui(call, log),
            open_dialog=lambda dialog_id, ref="": self._open_dialog(plugin_id, dialog_id, ref),
            open_tab=lambda kind, ref="": self._open_tab(plugin_id, kind, ref, log),
            open_plugin_page=lambda tab="": self._open_plugin_page(plugin_id, tab),
            availability_changed=self._availability_changed,
            helper_setup=lambda: self._helper_setup(plugin_id),
            status_item=_StatusItem(plugin_id, self._call_later, self._set_status),
            ffmpeg_executable=lambda: _ffmpeg_executable(self._ffmpeg),
            **self._store_capabilities(plugin_id),
        )

    def _store_capabilities(self, plugin_id: str) -> dict[str, Any]:
        """Return the sync capabilities this host can provide, for the context of a plugin."""
        capabilities: dict[str, Any] = {
            "likes": _Likes(self._playlists, self._later_refresh_playlists, self._call_later),
            "synced_settings": _Synced(
                self._settings, self._call_later, self._settings_applied or _ignore_keys
            ),
            "database_snapshot": _Snapshots(
                self._database,
                self._data_dir / PLUGIN_DATA_DIRECTORY / plugin_id,
                plugin_id,
                self._require_job_thread,
                self._call_later,
                self.notify,
                self._restore_proposed,
            ),
        }
        if self._source_tracks is not None:
            capabilities["track_sources"] = _TrackSources(
                self._source_tracks,
                plugin_id,
                self._call_later,
                self._source_tracks_changed,
                identity=self._track_identity,
                files_changed=self._files_changed,
            )
        if self._play_log is not None:
            capabilities["play_log"] = _PlayLog(
                self._play_log, self._device_id, self._call_later, self._play_log_changed
            )
        if self._analysis is not None and self._credit_overrides is not None:
            capabilities["track_data"] = _TrackData(
                self._analysis, self._credit_overrides, self._library
            )
        if self._analysis is not None:
            capabilities["waveforms"] = _Waveforms(self._analysis, self._library)
        if self._profile is not None:
            capabilities["profile"] = _Profile(
                self._profile, self._call_later, self._require_job_thread
            )
        if self._playback is not None and self._play_track_at is not None:
            capabilities["player"] = _Player(
                self._playback, self._play_track_at, self._library, self._require_graphical_thread
            )
        if self._reveal_track is not None:
            capabilities["navigation"] = _Navigation(
                self._library, self._reveal_track, self._require_graphical_thread
            )
        capabilities["dialogs"] = _Dialogs(
            plugin_id, self._save_file, self._require_graphical_thread
        )
        return capabilities

    def _save_file(
        self,
        plugin_id: str,
        title: str,
        suggested_name: str,
        name_filters: Sequence[str],
        folder: str,
        on_chosen: Callable[[Path | None], None],
    ) -> None:
        """Hand a save dialog request to the window; graphical thread only (plan 149, C8)."""
        self.saveFileRequested.emit(
            plugin_id, title, suggested_name, list(name_filters), folder, on_chosen
        )

    def _helper_setup(self, plugin_id: str) -> HelperSetup:
        """Return the helper setup of ``plugin_id``; empty before a manager is attached."""
        if self._manager is None:
            return HelperSetup()
        return self._manager.helper_setup(plugin_id)

    def run_startup_tasks(self, plugins: Sequence[LoadedPlugin]) -> None:
        """Submit the ``StartupTask`` of every running plugin as a background job."""
        for record in plugins:
            if record.status is not PluginStatus.RUNNING:
                continue
            for task in record.contributions:
                if isinstance(task, StartupTask):
                    self._jobs.submit(
                        task.run, label=f"{record.title}: {task.task_id}", visible=False
                    )

    def notify(self, text: str) -> None:
        """Show ``text`` on the workspace message line, from any thread."""
        self.noticeRaised.emit(text)

    def _request_ui_refresh(self) -> None:
        self.uiRefreshRequested.emit()

    def _set_status(self, plugin_id: str, state: StatusState | None) -> None:
        """Show or hide the status item of ``plugin_id``; the graphical thread only."""
        if self._status_bar is not None:
            self._status_bar.set_state(plugin_id, state)

    def _open_dialog(self, plugin_id: str, dialog_id: str, ref: str) -> None:
        """Ask the window to open the dialog ``<plugin_id>.<dialog_id>``, from any thread."""
        self._call_later(lambda: self.dialogRequested.emit(f"{plugin_id}.{dialog_id}", ref))

    def _open_tab(self, plugin_id: str, kind: str, ref: str, log: logging.Logger) -> None:
        """Ask the window to open or focus a tab of the plugin's own kind, from any thread."""
        if not kind.startswith(f"{plugin_id}."):
            log.error("open_tab refused %r: a plugin opens only its own tab kinds.", kind)
            return
        self._call_later(lambda: self.tabRequested.emit(kind, ref))

    def _open_plugin_page(self, plugin_id: str, tab: str) -> None:
        """Ask the window to open the plugin's page in Plugins on ``tab``, from any thread."""
        self._call_later(lambda: self.pluginPageRequested.emit(plugin_id, tab))

    def _availability_changed(self, track_ids: Sequence[str] | None = None) -> None:
        """Tell the workspace that the availability of ``track_ids`` changed, from any thread."""
        ids = None if track_ids is None else [str(track_id) for track_id in track_ids]
        self._call_later(lambda: self.availabilityChanged.emit(ids))

    def _files_changed(self, track_ids: Sequence[str]) -> None:
        """Have the views read ``track_ids`` again after their file changed; any thread."""
        ids = tuple(str(track_id) for track_id in track_ids)
        notify = self._track_files_changed
        if ids and notify is not None:
            self._call_later(lambda: notify(ids))

    def _run_on_gui(self, call: Callable[[], None], log: logging.Logger) -> None:
        """Queue ``call`` for the graphical thread; a failure is logged, never raised there."""

        def guarded() -> None:
            try:
                call()
            except Exception:
                log.exception("A function queued with run_on_gui failed.")

        self._call_later(guarded)

    def _call_later(self, call: Callable[[], None]) -> None:
        """Run ``call`` on the graphical thread, after the current event."""
        self._callRequested.emit(call)

    def _later_refresh_playlists(self) -> None:
        self._call_later(self._refresh_playlists)

    def _require_graphical_thread(self, action: str) -> None:
        if threading.get_ident() != self._graphical_thread:
            raise RuntimeError(f"{action} must be called from the graphical thread.")

    def _require_job_thread(self, action: str) -> None:
        if threading.get_ident() == self._graphical_thread:
            raise RuntimeError(
                f"{action} takes time and must not run on the graphical thread; "
                "submit it with context.jobs."
            )

    @Slot(object)
    def _run_call(self, call: object) -> None:
        if callable(call):
            call()


class _ScopedSettings:
    """The settings of one plugin: its keys live under ``plugins.<id>.``."""

    def __init__(self, settings: SettingsRepository, plugin_id: str) -> None:
        self._settings = settings
        self._prefix = f"{SETTINGS_PREFIX}.{plugin_id}."

    def get(self, key: str, default: str | None = None) -> str | None:
        return self._settings.get(self._key(key), default)

    def set(self, key: str, value: str) -> None:
        self._settings.set(self._key(key), value)

    def get_json(self, key: str, default: Any = None) -> Any:
        return self._settings.get_json(self._key(key), default)

    def set_json(self, key: str, value: Any) -> None:
        self._settings.set_json(self._key(key), value)

    def delete(self, key: str) -> None:
        self._settings.delete(self._key(key))

    def _key(self, key: str) -> str:
        if not key:
            raise ValueError("a setting key is required")
        return self._prefix + key


class _Library:
    def __init__(
        self,
        library: LibraryRepository,
        roots: RootActions,
        require_graphical_thread: Callable[[str], None],
    ) -> None:
        self._library = library
        self._roots = roots
        self._require_graphical_thread = require_graphical_thread

    def track_ids(self) -> list[str]:
        identifiers: list[str] = []
        for root in self._library.roots():
            identifiers.extend(self._library.track_ids_in_tree(str(root["id"]), ""))
        return identifiers

    def tracks(self, track_ids: Sequence[str]) -> list[LibraryTrack]:
        found: list[LibraryTrack] = []
        for track_id in dict.fromkeys(track_ids):
            source = self._library.source_record(track_id)
            if source is None:
                continue
            snapshot = source.snapshot
            found.append(
                LibraryTrack(
                    track_id=track_id,
                    path=source.path,
                    title=snapshot.title[0] if snapshot.title else source.path.stem,
                    artists=snapshot.artist,
                    album=snapshot.album[0] if snapshot.album else "",
                    duration_us=snapshot.technical.duration_us or 0,
                    readable=source.status == "readable",
                    isrc=snapshot.isrc,
                    genres=snapshot.genre,
                    cover_url=f"image://artwork/{track_id}/{source.revision.generation}",
                )
            )
        return found

    def roots(self) -> list[LibraryRoot]:
        return [
            LibraryRoot(root_id=str(root["id"]), path=Path(str(root["path"])))
            for root in self._library.roots()
        ]

    def add_watched_folder(self, path: Path) -> str:
        self._require_graphical_thread("add_watched_folder")
        return self._roots.addRoot(str(path))

    def add_root(self, path: Path) -> LibraryRoot:
        self._require_graphical_thread("add_root")
        add = getattr(self._roots, "addRoot", None)
        if add is None:
            raise CapabilityUnavailableError("Library folders cannot be added in this context.")
        root_id = str(add(str(path)))
        if not root_id:
            raise ValueError(f"The library did not accept the folder {path}.")
        for root in self._library.roots():
            if str(root["id"]) == root_id:
                return LibraryRoot(root_id=root_id, path=Path(str(root["path"])))
        return LibraryRoot(root_id=root_id, path=path)

    def rescan(self, path: Path) -> bool:
        self._require_graphical_thread("rescan")
        wanted = Path(normalize_path(path))
        for root in self._library.roots():
            if wanted.is_relative_to(Path(normalize_path(str(root["path"])))):
                self._roots.rescanRoot(str(root["id"]))
                return True
        return False


class _Playlists:
    def __init__(self, service: PlaylistService, changed: Callable[[], None]) -> None:
        self._service = service
        self._changed = changed

    def create(self, name: str, track_ids: Sequence[str] = ()) -> str:
        identity = self._service.create_playlist(name, tuple(track_ids))
        self._changed()
        return identity

    def replace_entries(
        self,
        playlist_id: str,
        track_ids: Sequence[str],
        expected_revision: int | None = None,
    ) -> int:
        revision = self._service.replace_entries(
            playlist_id, tuple(track_ids), expected_revision=expected_revision
        )
        self._changed()
        return revision

    def revision(self, playlist_id: str) -> int | None:
        return self._service.revision(playlist_id)

    def read(self, playlist_id: str) -> PlaylistSnapshot | None:
        revision = self._service.revision(playlist_id)  # before the entries, see the protocol
        name = self._service.playlist_name(playlist_id)
        if revision is None or name is None:
            return None
        return PlaylistSnapshot(
            playlist_id=playlist_id,
            name=name,
            revision=revision,
            entries=tuple(self.entries(playlist_id)),
        )

    def rename(self, playlist_id: str, name: str, expected_revision: int | None = None) -> int:
        revision = self._service.rename(playlist_id, name, expected_revision)
        self._changed()
        return revision

    def name(self, playlist_id: str) -> str | None:
        return self._service.playlist_name(playlist_id)

    def exists(self, playlist_id: str) -> bool:
        return self._service.playlist_name(playlist_id) is not None

    def entries(self, playlist_id: str) -> list[PlaylistEntry]:
        return [
            PlaylistEntry(
                entry_id=str(row["entryId"]),
                track_id=str(row["trackId"]),
                title=str(row["title"]),
                artist=str(row["artist"]),
                available=bool(row["available"]),
            )
            for row in self._service.rows(playlist_id)
        ]

    def list(self) -> list[PlaylistInfo]:
        return [
            PlaylistInfo(
                playlist_id=identity,
                name=playlist_name,
                revision=revision,
                entry_count=count,
            )
            for identity, playlist_name, revision, count in self._service.summaries()
        ]


class _Likes:
    """The liked tracks, through the playlist service: the rules and the notice of the interface."""

    def __init__(
        self,
        service: PlaylistService,
        changed: Callable[[], None],
        call_later: Callable[[Callable[[], None]], None],
    ) -> None:
        self._service = service
        self._changed = changed
        self._call_later = call_later

    def liked_ids(self) -> set[str]:
        return self._service.liked_ids()

    def set_liked(self, track_ids: Sequence[str], liked: bool) -> None:
        if isinstance(track_ids, str):
            raise TypeError("set_liked takes a sequence of track ids, not one string.")
        self._service.set_liked([str(track_id) for track_id in track_ids], bool(liked))
        self._changed()  # the playlists views read the likes again, as after a like here

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        def announce() -> None:
            self._call_later(callback)

        return self._service.add_like_listener(announce)


class _Jobs:
    def __init__(self, jobs: JobService) -> None:
        self._jobs = jobs

    def submit(
        self,
        task: JobTask,
        *,
        label: str = "Background task",
        visible: bool = True,
        summary: SummaryFn | None = None,
    ) -> JobId:
        return self._jobs.submit(task, label=label, visible=visible, summary=summary)

    def cancel(self, job_id: JobId) -> None:
        self._jobs.cancel(job_id)


class _Files:
    def __init__(
        self,
        file_moves: FileMoveService,
        recycle: RecycleRequests,
        call_later: Callable[[Callable[[], None]], None],
        *,
        library: LibraryRepository,
        file_access: FileAccessCoordinator | None,
        purpose: str,
        require_job_thread: Callable[[str], None],
        replacement: ContentReplacement | None = None,
        identity: TrackIdentity | None = None,
        plugin_id: str = "",
        changed: Callable[[Sequence[str]], None] = lambda track_ids: None,
        trash: TrashService | None = None,
    ) -> None:
        self._trash = trash
        self._file_moves = file_moves
        self._recycle = recycle
        self._call_later = call_later
        self._library = library
        self._file_access = file_access
        self._purpose = purpose
        self._require_job_thread = require_job_thread
        self._replacement = replacement
        self._identity = identity
        self._plugin_id = plugin_id
        self._changed = changed

    def move_track(self, track_id: str, root_id: str, relative_folder: str) -> FileMoveResult:
        folder = self._file_moves.resolve_folder(root_id, relative_folder)
        return self._file_moves.move(track_id, folder)

    def recycle(self, track_ids: Sequence[str]) -> None:
        identifiers = list(track_ids)
        self._call_later(lambda: self._recycle.request_recycle(identifiers))

    def import_file(self, source: Path, folder: Path) -> Path:
        return self._file_moves.import_file(source, folder)

    def replace_content(self, track_id: str, source: Path) -> Path:
        replacement = self._replacement
        if replacement is None:
            raise CapabilityUnavailableError("Replacing a track's file is not available here.")
        self._require_job_thread("replace_content")
        try:
            return replacement.replace(track_id, Path(source))
        finally:
            # Also when it fails after the old file went to the Recycle Bin: the track changed.
            self._changed([track_id])

    def attach_file(self, track_id: str, source: Path, folder: Path) -> Path:
        identity = self._identity
        if identity is None:
            raise CapabilityUnavailableError("Attaching a file to a track is not available here.")
        self._require_job_thread("attach_file")
        path = identity.attach(self._plugin_id, track_id, Path(source), Path(folder))
        self._changed([track_id])
        return path

    def read_lease(self, track_id: str) -> AbstractContextManager[Path]:
        coordinator = self._file_access
        if coordinator is None:
            raise CapabilityUnavailableError("Read leases are not available in this context.")
        self._require_job_thread("read_lease")
        return _hold_read_lease(coordinator, self._library, track_id, self._purpose)

    def recycle_file(self, path: Path) -> None:
        trash = self._trash
        if trash is None:
            raise CapabilityUnavailableError(
                "Sending a file to the Recycle Bin is not available here."
            )
        self._require_job_thread("recycle_file")
        target = Path(path)
        if not target.exists():
            raise FileNotFoundError(f"The file to recycle is missing: {target}")
        if target.is_symlink() or not target.is_file():
            raise ValueError(f"Only a regular file can be recycled this way: {target}")
        if _inside_a_root(target, self._library.roots()):
            raise ValueError(
                f"The file {target} is in a library folder; remove it through the library instead."
            )
        try:
            trash.recycle(target)
        except TrashServiceError as error:
            raise OSError(f"The file could not be sent to the Recycle Bin: {error}") from error

    def replace_sidecar(self, path: Path, data: bytes) -> Path:
        trash = self._trash
        if trash is None:
            raise CapabilityUnavailableError("Replacing a sidecar file is not available here.")
        self._require_job_thread("replace_sidecar")
        target = Path(path)
        if not target.exists():
            raise FileNotFoundError(f"The file to replace is missing: {target}")
        if target.is_symlink() or not target.is_file():
            raise ValueError(f"Only a regular file can be replaced this way: {target}")
        if not _inside_a_root(target, self._library.roots()):
            raise ValueError(
                f"The file {target} is outside the library folders; only a library sidecar "
                "can be replaced this way."
            )
        if target.suffix.lower() not in SIDECAR_SUFFIXES:
            allowed = ", ".join(sorted(SIDECAR_SUFFIXES))
            raise ValueError(f"Only a sidecar file of {allowed} can be replaced: {target}")
        temporary = target.parent / f".{target.name}.mtee-{uuid.uuid4()}.tmp"
        _write_synced(temporary, bytes(data))
        try:
            trash.recycle(target)
        except TrashServiceError as error:
            _remove_quietly(temporary)
            raise OSError(f"The file could not be sent to the Recycle Bin: {error}") from error
        try:
            os.replace(temporary, target)
        except OSError as error:
            # The old file is in the bin already: the temporary file stays, with the new content.
            raise OSError(
                f"The previous file {target} is in the Recycle Bin, and the new content is at "
                f"{temporary}; it was not put in place: {error}"
            ) from error
        return target


# The sidecar files a plugin may replace with files.replace_sidecar (never an audio suffix).
SIDECAR_SUFFIXES = frozenset({".cue"})


def _write_synced(path: Path, content: bytes) -> None:
    """Create ``path`` (never over an existing file), write ``content`` and sync it to disk."""
    try:
        with path.open("xb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        _remove_quietly(path)
        raise


def _remove_quietly(path: Path) -> None:
    """Remove a temporary file of ours; a failure to remove it is not the error to report."""
    with suppress(OSError):
        path.unlink(missing_ok=True)


def _inside_a_root(path: Path, roots: Sequence[Mapping[str, Any]]) -> bool:
    """Return whether ``path`` lies inside one of the library folders ``roots``."""
    wanted = Path(normalize_path(str(path)))
    return any(wanted.is_relative_to(Path(normalize_path(str(root["path"])))) for root in roots)


@contextmanager
def _hold_read_lease(
    coordinator: FileAccessCoordinator,
    library: LibraryRepository,
    track_id: str,
    purpose: str,
) -> Iterator[Path]:
    """Hold the coordinator's shared read lease of a track and yield its file.

    The path is read while the lease is held, so a move (which takes the exclusive lease)
    cannot change it in between.
    """
    with coordinator.acquire_read(TrackId.parse(track_id), purpose):
        record = library.source_record(track_id)
        if record is None:
            if library.source_origin(track_id) is not None:
                raise NonFileTrackError(library.non_file_refusal(track_id, "read"))
            raise LookupError(f"Track {track_id} is not in the library.")
        if not record.path.is_file():
            raise FileNotFoundError(f"The file of track {track_id} is missing.")
        yield record.path


def _ffmpeg_executable(runtime: FfmpegRuntime) -> Path:
    """Return the pinned ``ffmpeg`` of the runtime; a missing one is a ``FileNotFoundError``."""
    try:
        return runtime.executable("ffmpeg")
    except FfmpegRuntimeError as error:
        raise FileNotFoundError(str(error)) from error


# ------------------------------------------------------- store access for sync (plan 125.6)


def _ignore_keys(keys: Sequence[str]) -> None:
    """Stand in for the application's reaction to synced settings written by a plugin."""


class _PlayLog:
    """The play log through its repository; this device's identifier comes from the host."""

    def __init__(
        self,
        repository: PlayLogRepository,
        device_id: str,
        call_later: Callable[[Callable[[], None]], None],
        changed: Callable[[], None] | None,
    ) -> None:
        self._repository = repository
        self._device_id = device_id
        self._call_later = call_later
        self._changed = changed

    @property
    def device_id(self) -> str:
        return self._device_id

    def events_since(self, cursor: str | None, limit: int) -> tuple[list[PlayLogEvent], str | None]:
        return self._repository.events_since(cursor, limit)

    def append_remote(self, events: Sequence[PlayLogEvent]) -> int:
        inserted = self._repository.insert_remote_events(events)
        if inserted and self._changed is not None:
            self._call_later(self._changed)  # the Profile statistics read the log again
        return inserted


class _TrackSources:
    """The tracks of one plugin that have no file; the plugin only reaches its own keys."""

    def __init__(
        self,
        repository: SourceTrackRepository,
        plugin_id: str,
        call_later: Callable[[Callable[[], None]], None],
        changed: Callable[[Sequence[str]], None] | None,
        *,
        identity: TrackIdentity | None = None,
        files_changed: Callable[[Sequence[str]], None] = lambda track_ids: None,
    ) -> None:
        self._repository = repository
        self._plugin_id = plugin_id
        self._call_later = call_later
        self._changed = changed
        self._identity = identity
        self._files_changed = files_changed

    def adopt(self, track_id: str, entry: SourceTrack) -> str:
        identity = self._identity
        if identity is None:
            raise CapabilityUnavailableError("Adopting tracks is not available in this context.")
        if not isinstance(entry, SourceTrack):
            raise TypeError("adopt takes a SourceTrack value.")
        adopted = identity.adopt(self._plugin_id, track_id, entry)
        self._files_changed([adopted])
        return adopted

    def upsert(self, tracks: Sequence[SourceTrack]) -> dict[str, str]:
        for track in tracks:
            if not isinstance(track, SourceTrack):
                raise TypeError("upsert takes SourceTrack values.")
        identities, changed = self._repository.upsert(self._plugin_id, tracks)
        self._announce(changed)
        return identities

    def remove(self, source_keys: Sequence[str]) -> int:
        if isinstance(source_keys, str):
            raise TypeError("remove takes a sequence of keys, not one string.")
        changed = self._repository.remove(self._plugin_id, source_keys)
        self._announce(changed)
        return len(changed)

    def list(self, *, available_only: bool = False) -> list[SourceTrackEntry]:
        return self._repository.entries(self._plugin_id, available_only=available_only)

    def _announce(self, track_ids: list[str]) -> None:
        notify = self._changed
        if track_ids and notify is not None:
            self._call_later(lambda: notify(tuple(track_ids)))


class _Waveforms:
    """The stored waveform of a track, in the core's format (the table the waveform view reads)."""

    def __init__(self, analysis: AnalysisRepository, library: LibraryRepository) -> None:
        self._analysis = analysis
        self._library = library

    def read(self, track_id: str) -> TrackWaveform | None:
        stored = self._analysis.load_waveform(track_id, None)
        if stored is None:
            return None
        return TrackWaveform(duration_us=stored.duration_us, points=stored.to_bytes())

    def store(self, track_id: str, waveform: TrackWaveform) -> None:
        if self._library.snapshot_of(track_id) is None:
            raise LookupError("This track is not in the library.")
        points = WaveformPoints.from_bytes(waveform.duration_us, bytes(waveform.points))
        self._analysis.save_waveform(track_id, points, None)

    def changed_since(self, cursor: str | None) -> tuple[list[str], str | None]:
        return self._analysis.waveforms_computed_since(cursor)


class _TrackData:
    """Analysis, loudness and credit corrections of a track; each goes to its own store."""

    def __init__(
        self,
        analysis: AnalysisRepository,
        overrides: CreditOverrideRepository,
        library: LibraryRepository,
    ) -> None:
        self._analysis = analysis
        self._overrides = overrides
        self._library = library

    def read(self, track_id: str) -> TrackData:
        stored = self._analysis.get(track_id)
        analysis: TrackAnalysisData | None = None
        loudness: TrackLoudnessData | None = None
        if stored is not None:
            has_tempo_or_key = (
                stored.bpm is not None
                or stored.key is not None
                or stored.analyzed_at_utc is not None
                or stored.bpm_user_edited
                or stored.key_user_edited
            )
            if has_tempo_or_key:
                analysis = TrackAnalysisData(
                    bpm=stored.bpm,
                    key_tonic=stored.key.tonic if stored.key is not None else None,
                    key_minor=stored.key.minor if stored.key is not None else None,
                    bpm_user_edited=stored.bpm_user_edited,
                    key_user_edited=stored.key_user_edited,
                    source_duration_us=stored.source_duration_us,
                    algorithm_version=stored.algorithm_version,
                    analyzed_at_utc=stored.analyzed_at_utc,
                )
            if stored.loudness_version is not None:
                loudness = TrackLoudnessData(
                    integrated_lufs=stored.integrated_lufs,
                    sample_peak_dbfs=stored.sample_peak_dbfs,
                    loudness_version=stored.loudness_version,
                    source_duration_us=stored.source_duration_us,
                )
        keys = self._credit_keys(track_id)
        chosen = self._overrides.modes()
        corrections = tuple(
            CreditCorrection(credit_text=text, mode=mode)
            for key, (text, mode) in sorted(chosen.items())
            if key in keys
        )
        return TrackData(track_id, analysis, loudness, corrections)

    def write_analysis(self, track_id: str, analysis: TrackAnalysisData) -> None:
        self._require_track(track_id)
        if (analysis.key_tonic is None) != (analysis.key_minor is None):
            raise ValueError("a key needs both key_tonic and key_minor, or neither")
        key = (
            MusicalKey(analysis.key_tonic, analysis.key_minor)
            if analysis.key_tonic is not None and analysis.key_minor is not None
            else None
        )
        if analysis.bpm is not None and not (math.isfinite(analysis.bpm) and analysis.bpm > 0):
            raise ValueError("bpm must be a positive number")
        _check_optional_count("source_duration_us", analysis.source_duration_us)
        _check_optional_count("algorithm_version", analysis.algorithm_version)
        if analysis.analyzed_at_utc is not None:
            datetime.fromisoformat(analysis.analyzed_at_utc)  # ValueError when not a date
        self._analysis.import_analysis(
            track_id,
            bpm=analysis.bpm,
            key=key,
            bpm_user_edited=analysis.bpm_user_edited,
            key_user_edited=analysis.key_user_edited,
            source_duration_us=analysis.source_duration_us,
            algorithm_version=analysis.algorithm_version,
            analyzed_at_utc=analysis.analyzed_at_utc,
        )

    def write_loudness(self, track_id: str, loudness: TrackLoudnessData) -> None:
        self._require_track(track_id)
        for name, value in (
            ("integrated_lufs", loudness.integrated_lufs),
            ("sample_peak_dbfs", loudness.sample_peak_dbfs),
        ):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be a finite number")
        _check_optional_count("source_duration_us", loudness.source_duration_us)
        _check_optional_count("loudness_version", loudness.loudness_version)
        self._analysis.import_loudness(
            track_id,
            integrated_lufs=loudness.integrated_lufs,
            sample_peak_dbfs=loudness.sample_peak_dbfs,
            loudness_version=loudness.loudness_version,
            source_duration_us=loudness.source_duration_us,
        )

    def write_corrections(self, track_id: str, corrections: Sequence[CreditCorrection]) -> None:
        self._require_track(track_id)
        keys = self._credit_keys(track_id)
        for correction in corrections:
            if correction.mode not in OVERRIDE_MODES:
                raise ValueError(f"Unknown credit override mode: {correction.mode}")
            if normalize_key(correction.credit_text) not in keys:
                raise ValueError(
                    f"{correction.credit_text!r} is not an artist credit of this track."
                )
        for correction in corrections:
            self._overrides.set_mode(correction.credit_text, correction.mode)

    def _require_track(self, track_id: str) -> None:
        if self._library.snapshot_of(track_id) is None:
            raise LookupError("This track is not in the library.")

    def _credit_keys(self, track_id: str) -> set[str]:
        snapshot = self._library.snapshot_of(track_id)
        return credit_keys_of(snapshot.artist if snapshot is not None else ())

    def changed_since(self, cursor: str | None, limit: int) -> tuple[list[str], str | None]:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a whole number of at least 1")
        after = _log_position(cursor)
        if after > self._analysis.latest_change():
            raise ValueError("The cursor is not from this change log; start again from None.")
        rows = self._analysis.changes_after(after, limit)
        if not rows:
            return [], cursor
        credits = {credit for _seq, _track, credit in rows if credit is not None}
        holders = self._holders_of(credits) if credits else {}
        tracks: dict[str, None] = {}
        for _seq, track_id, credit in rows:
            if track_id is not None:
                tracks[track_id] = None
            for holder in holders.get(credit or "", ()):
                tracks[holder] = None
        return list(tracks), str(rows[-1][0])

    def _holders_of(self, credits: set[str]) -> dict[str, list[str]]:
        """The tracks of the library that hold each of the credit keys, in track order."""
        holders: dict[str, list[str]] = {}
        for track_id, values in sorted(self._library.artist_credit_rows()):
            for key in credit_keys_of(values) & credits:
                holders.setdefault(key, []).append(track_id)
        return holders


def credit_keys_of(values: Iterable[str]) -> set[str]:
    """Return the normalized credits of a track: each Artist value and its strong segments.

    The user's choices are stored by credit text, and the Artists view looks them up by the whole
    value and by each segment cut at a comma or ``feat``.
    """
    keys: set[str] = set()
    for value in values:
        if not clean_name(value):
            continue
        keys.add(normalize_key(value))
        keys.update(normalize_key(part.origin) for part in split_credit_parts(value))
    return keys


def _log_position(cursor: str | None) -> int:
    """The sequence number a track data cursor stands for; ``None`` is the start of the log."""
    if cursor is None:
        return 0
    if not (cursor.isascii() and cursor.isdecimal()):
        raise ValueError("The cursor is not one that the track data gave.")
    return int(cursor)


def _check_optional_count(name: str, value: int | None) -> None:
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{name} must be a whole number, zero or more")


class _Synced:
    """The allow-listed settings of ``mtee.plugins.synced_settings``; one object per plugin."""

    def __init__(
        self,
        settings: SettingsRepository,
        call_later: Callable[[Callable[[], None]], None],
        applied: Callable[[Sequence[str]], None],
    ) -> None:
        self._settings = settings
        self._call_later = call_later
        self._applied = applied
        self._subscribers: list[Callable[[Sequence[str]], None]] = []
        self._removers: list[Callable[[], None]] = []
        self._writing = threading.local()

    @property
    def keys(self) -> frozenset[str]:
        return SYNCED_SETTING_KEYS

    def read(self) -> dict[str, str]:
        stored = self._settings.all()
        return {key: stored[key] for key in sorted(SYNCED_SETTING_KEYS) if key in stored}

    def write(self, values: Mapping[str, str]) -> None:
        refused = sorted(set(values) - SYNCED_SETTING_KEYS)
        if refused:
            raise SettingNotSyncedError(
                f"{', '.join(refused)} cannot be synchronized between devices."
            )
        checked: dict[str, str] = {}
        for key, value in values.items():
            try:
                checked[key] = normalize_synced_value(key, value)
            except ValueError as error:
                raise ValueError(f"The value of {key} is not valid: {error}") from error
        self._writing.active = True
        try:
            self._settings.set_many(checked)
        finally:
            self._writing.active = False
        if checked:
            keys = tuple(checked)
            self._call_later(lambda: self._applied(keys))

    def subscribe(self, callback: Callable[[Sequence[str]], None]) -> Callable[[], None]:
        if not self._removers:
            self._removers.append(self._settings.add_listener(self._changed))
        self._subscribers.append(callback)

        def cancel() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)
            if not self._subscribers:
                for remove in self._removers:
                    remove()
                self._removers.clear()

        return cancel

    def _changed(self, key: str) -> None:
        if key not in SYNCED_SETTING_KEYS or getattr(self._writing, "active", False):
            return
        for callback in list(self._subscribers):
            self._call_later(_announce(callback, key))


def _announce(callback: Callable[[Sequence[str]], None], key: str) -> Callable[[], None]:
    return lambda: callback((key,))


class _Profile:
    """The display name and the avatar of the profile, through the profile service (plan 143 G).

    The rules of the Profile page apply: an avatar is a picture of at most 5 MB in png, jpg, jpeg or
    webp, and the change reaches the page at once. ``subscribe`` calls the plugin on the graphical
    thread.
    """

    def __init__(
        self,
        service: ProfileService,
        call_later: Callable[[Callable[[], None]], None],
        require_job_thread: Callable[[str], None],
    ) -> None:
        self._service = service
        self._call_later = call_later
        self._require_job_thread = require_job_thread

    def display_name(self) -> str:
        return self._service.display_name()

    def avatar(self) -> bytes | None:
        self._require_job_thread("profile.avatar")
        path = self._service.avatar_path()
        if path is None:
            return None
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None  # removed between the check and the read: there is no avatar now

    def set_avatar(self, data: bytes, extension: str) -> None:
        self._require_job_thread("profile.set_avatar")
        self._service.set_avatar_bytes(bytes(data), str(extension))

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        def announce() -> None:
            self._call_later(callback)

        return self._service.add_listener(announce)


class _Player:
    """The player of the plugin (plan 148, C1).

    ``current`` reads the state the player publishes: an immutable snapshot that the player
    replaces on the graphical thread, so any thread may read it. ``play_at`` hands the track to the
    workspace's play path, the one of a double-click, and runs on the graphical thread only.
    """

    def __init__(
        self,
        playback: Callable[[], PlaybackState],
        play_track_at: Callable[[str, float], None],
        library: LibraryRepository,
        require_graphical_thread: Callable[[str], None],
    ) -> None:
        self._playback = playback
        self._play_track_at = play_track_at
        self._library = library
        self._require_graphical_thread = require_graphical_thread

    def current(self) -> PlayingTrack | None:
        state = self._playback()
        if not state.current_id:
            return None
        return PlayingTrack(
            track_id=state.current_id,
            position_seconds=state.position_us / MICROSECONDS_PER_SECOND,
            playing=state.is_playing,
        )

    def play_at(self, track_id: str, seconds: float) -> None:
        self._require_graphical_thread("player.play_at")
        wanted = str(track_id)
        if not self._library.track(wanted):
            raise LookupError(f"Track {wanted} is not in the library.")
        self._play_track_at(wanted, max(0.0, float(seconds)))


class _Navigation:
    """``PluginContext.navigation`` (plan 149, C6): shows a library track as "Show in folder" does.

    ``reveal_track`` is the workspace's ``revealTrack``; the source is empty, so the folder of the
    file is shown. It runs on the graphical thread only.
    """

    def __init__(
        self,
        library: LibraryRepository,
        reveal_track: Callable[[str, str], None],
        require_graphical_thread: Callable[[str], None],
    ) -> None:
        self._library = library
        self._reveal_track = reveal_track
        self._require_graphical_thread = require_graphical_thread

    def reveal_track(self, track_id: str) -> None:
        self._require_graphical_thread("navigation.reveal_track")
        wanted = str(track_id)
        if not self._library.track(wanted):
            raise LookupError(f"Track {wanted} is not in the library.")
        self._reveal_track(wanted, "")


class _Dialogs:
    """``PluginContext.dialogs`` (plan 149, C8): the native save dialog, opened by the window.

    The request goes to the window through ``save_file_requested``; the answer comes back on the
    graphical thread through the callback. It runs on the graphical thread only.
    """

    def __init__(
        self,
        plugin_id: str,
        save_file_requested: Callable[
            [str, str, str, Sequence[str], str, Callable[[Path | None], None]], None
        ],
        require_graphical_thread: Callable[[str], None],
    ) -> None:
        self._plugin_id = plugin_id
        self._save_file_requested = save_file_requested
        self._require_graphical_thread = require_graphical_thread

    def save_file(
        self,
        title: str,
        suggested_name: str,
        name_filters: Sequence[str],
        on_chosen: Callable[[Path | None], None],
        folder: str | Path = "",
    ) -> None:
        self._require_graphical_thread("dialogs.save_file")
        self._save_file_requested(
            self._plugin_id,
            str(title),
            str(suggested_name),
            list(name_filters),
            str(folder),
            on_chosen,
        )


class _Snapshots:
    """Consistent copies of the database, and the offer of one to the restore of Settings."""

    def __init__(
        self,
        database: Database,
        base_dir: Path,
        plugin_id: str,
        require_job_thread: Callable[[str], None],
        call_later: Callable[[Callable[[], None]], None],
        notify: Callable[[str], None],
        propose: Callable[[Path], None] | None,
    ) -> None:
        self._database = database
        self._base_dir = base_dir
        self._plugin_id = plugin_id
        self._require_job_thread = require_job_thread
        self._call_later = call_later
        self._notify = notify
        self._propose = propose

    def snapshot(self, target_path: Path) -> Path:
        self._require_job_thread("snapshot")
        target = Path(target_path).resolve()
        if not target.is_relative_to(self._base_dir.resolve()):
            raise ValueError("A snapshot is written inside the plugin's own folder (base_dir).")
        return self._database.backup_to(target)

    def request_restore(self, path: Path) -> None:
        self._require_job_thread("request_restore")
        propose = self._propose
        if propose is None:
            raise CapabilityUnavailableError("This application cannot offer a restore.")
        source = Path(path).resolve()
        validate_backup(
            source,
            supported_version=self._database.supported_version,
            migrations=self._database.migrations,
            database_path=self._database.path,
        )
        self._notify(
            f"The plugin {self._plugin_id} offers a database backup to restore. "
            "Confirm it in Settings, Data & privacy."
        )
        self._call_later(lambda: propose(source))


class _StatusItem:
    """``PluginContext.status_item``: checks a change on the calling thread, applies it on the GUI.

    A bad value raises in the plugin's thread; a good one is queued to the graphical thread,
    where ``PluginHost`` hands it to the status bar.
    """

    def __init__(
        self,
        plugin_id: str,
        call_later: Callable[[Callable[[], None]], None],
        apply: Callable[[str, StatusState | None], None],
    ) -> None:
        self._plugin_id = plugin_id
        self._call_later = call_later
        self._apply = apply

    def update(
        self,
        text: str,
        tone: str = "neutral",
        progress: float | None = None,
        tooltip: str = "",
        icon: str | None = None,
    ) -> None:
        state = make_status_state(text, tone, progress, tooltip, icon)
        self._call_later(lambda: self._apply(self._plugin_id, state))

    def clear(self) -> None:
        self._call_later(lambda: self._apply(self._plugin_id, None))
