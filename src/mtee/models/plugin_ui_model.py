"""What the running plugins add to the interface, as the QML reads it.

``PluginUiModel`` holds the contributions of the plugins that run (activities, sidebar
sections, tab kinds, header buttons, columns, menu actions, Settings pages) and answers the
questions of the QML. It runs the plugin's functions inside a guard: a function that raises is
logged, announced once on the message line, and counts as "nothing to show" for that call.
With no plugin running every list is empty and the interface is the one of the core.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractItemModel,
    QObject,
    QStandardPaths,
    QUrl,
    Signal,
    Slot,
)

from mtee.domain.recycling import RecycleOutcome
from mtee.domain.source_tracks import is_non_file_row, row_is_available
from mtee.models.plugin_columns import (
    PluginColumnStore,
    RegisteredColumn,
    column_options,
    decorate_rows,
    effective_hidden,
    toggled_columns,
)
from mtee.persistence.settings_repository import SettingsRepository
from mtee.plugins.api import (
    Chapter,
    ChapterAction,
    DeleteChoice,
    DeleteChoices,
    DeleteRequest,
    JobContext,
    LibraryScanned,
    LibraryTracks,
    PaneAction,
    PlaylistExportTarget,
    PlaylistMeta,
    PluginActivity,
    PluginDialog,
    ProfileSection,
    SettingsPage,
    Shortcut,
    SidebarSection,
    TabAction,
    TabHeader,
    TabKind,
    TrackAction,
    TrackColumn,
    TrackListRow,
    WaitingItems,
)
from mtee.plugins.loader import LoadedPlugin, PluginStatus

__all__ = ["PluginUiModel"]

_LOGGER = logging.getLogger(__name__)
SETTINGS_PAGE_PREFIX = "plugin:"


@dataclass(frozen=True, slots=True)
class _Owned[T]:
    """A contribution with the plugin that made it."""

    plugin_id: str
    plugin_title: str
    item: T


class PluginUiModel(QObject):
    """The contributions of the running plugins; empty until ``register`` is called."""

    changed = Signal()
    tabRequested = Signal(str, str)
    refreshRequested = Signal()
    noticeRaised = Signal(str)
    waitingChanged = Signal()
    dialogRequested = Signal(str, str)
    # A plugin asked for one of its pages in Plugins; the open detail tab takes it.
    pageRequested = Signal(str)
    # A plugin asks for a save dialog (plan 149, C8): request id, title, suggested name, the Qt
    # name filters, and the folder as a URL ("" when the dialog starts where the platform starts).
    saveFileRequested = Signal(str, str, str, list, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._activities: dict[str, _Owned[PluginActivity]] = {}
        self._sections: dict[str, _Owned[SidebarSection]] = {}
        self._kinds: dict[str, _Owned[TabKind]] = {}
        self._tab_actions: list[_Owned[TabAction]] = []
        self._columns: list[RegisteredColumn] = []
        self._track_actions: dict[str, _Owned[TrackAction]] = {}
        self._pages: dict[str, _Owned[SettingsPage]] = {}
        # The Profile page blocks, by plugin id: a plugin declares at most one (remote plan 143 G).
        self._profile_sections: dict[str, _Owned[ProfileSection]] = {}
        self._scan_hooks: list[_Owned[LibraryScanned]] = []
        self._playlist_meta: list[_Owned[PlaylistMeta]] = []
        # The "Export playlist to" targets, by ``<plugin id>.<target id>`` (plan 147).
        self._export_targets: dict[str, _Owned[PlaylistExportTarget]] = {}
        # The plugin shortcuts and the tracklist entry actions, by ``<plugin id>.<id>`` (plan 148).
        self._shortcuts: dict[str, _Owned[Shortcut]] = {}
        self._chapter_actions: dict[str, _Owned[ChapterAction]] = {}
        self._waiting: dict[str, _Owned[WaitingItems]] = {}
        self._dialogs: dict[str, _Owned[PluginDialog]] = {}
        self._delete_choices: dict[str, _Owned[DeleteChoices]] = {}
        # The save dialogs waiting for the window, by request identifier (plan 149, C8).
        self._save_requests: dict[str, _SaveRequest] = {}
        self._save_sequence = 0
        # The titles of the running plugins, and the page each one asked for in Plugins.
        self._titles: dict[str, str] = {}
        self._page_requests: dict[str, str] = {}
        # Read on registration and on refresh: the counts, badges and button visibilities.
        self._section_counts: dict[str, int] = {}
        self._activity_badges: dict[str, int] = {}
        self._action_shown: dict[str, bool] = {}
        self._waiting_count = 0
        self._columns_store = PluginColumnStore(None)
        self._revision = 0
        self._reported: set[str] = set()

    # ------------------------------------------------------------------ registration

    def register(
        self, plugins: Sequence[LoadedPlugin], settings: SettingsRepository | None = None
    ) -> None:
        """Take the contributions of the plugins that run; the others contribute nothing."""
        self._columns_store = PluginColumnStore(settings)
        # The key sequences in use, as ``_sequence_key`` writes them, and who uses each (plan 148).
        taken = {_sequence_key(sequence): "MTEE" for sequence in CORE_SHORTCUT_SEQUENCES}
        for record in plugins:
            if record.status is not PluginStatus.RUNNING:
                continue
            plugin_id, title = record.plugin_id, record.title
            self._titles[plugin_id] = title
            for item in record.contributions:
                if isinstance(item, PluginActivity):
                    self._activities[f"{plugin_id}.{item.activity_id}"] = _Owned(
                        plugin_id, title, item
                    )
                elif isinstance(item, SidebarSection):
                    self._sections[f"{plugin_id}.{item.section_id}"] = _Owned(
                        plugin_id, title, item
                    )
                elif isinstance(item, TabKind):
                    self._kinds[item.kind] = _Owned(plugin_id, title, item)
                    self._adopt(item.backend)
                elif isinstance(item, TabAction):
                    self._tab_actions.append(_Owned(plugin_id, title, item))
                elif isinstance(item, TrackColumn):
                    self._columns.append(
                        RegisteredColumn(f"{plugin_id}.{item.column_id}", plugin_id, title, item)
                    )
                elif isinstance(item, TrackAction):
                    self._track_actions[f"{plugin_id}.{item.action_id}"] = _Owned(
                        plugin_id, title, item
                    )
                elif isinstance(item, WaitingItems):
                    self._waiting[f"{plugin_id}.{item.section_id}"] = _Owned(plugin_id, title, item)
                elif isinstance(item, LibraryScanned):
                    self._scan_hooks.append(_Owned(plugin_id, title, item))
                elif isinstance(item, PlaylistMeta):
                    self._playlist_meta.append(_Owned(plugin_id, title, item))
                elif isinstance(item, PlaylistExportTarget):
                    self._export_targets[f"{plugin_id}.{item.target_id}"] = _Owned(
                        plugin_id, title, item
                    )
                elif isinstance(item, Shortcut):
                    self._add_shortcut(plugin_id, title, item, taken)
                elif isinstance(item, ChapterAction):
                    self._chapter_actions[f"{plugin_id}.{item.action_id}"] = _Owned(
                        plugin_id, title, item
                    )
                elif isinstance(item, DeleteChoices):
                    self._delete_choices[plugin_id] = _Owned(plugin_id, title, item)
                elif isinstance(item, PluginDialog):
                    self._dialogs[f"{plugin_id}.{item.dialog_id}"] = _Owned(plugin_id, title, item)
                    self._adopt(item.backend)
                elif isinstance(item, SettingsPage):
                    self._pages[f"{SETTINGS_PAGE_PREFIX}{plugin_id}.{item.page_id}"] = _Owned(
                        plugin_id, title, item
                    )
                    self._adopt(item.backend)
                elif isinstance(item, ProfileSection):
                    self._profile_sections[plugin_id] = _Owned(plugin_id, title, item)
                    self._adopt(item.backend)
        for section in self._sections.values():
            self._adopt(section.item.model)
        for activity in self._activities.values():
            self._adopt(activity.item.foot)
        for group in self._waiting.values():
            self._adopt(group.item.model)
            self._watch_waiting(group.item.model)
        self._update_waiting()
        self._read_dynamic()
        self._revision += 1
        self.changed.emit()

    def _add_shortcut(
        self, plugin_id: str, title: str, shortcut: Shortcut, taken: dict[str, str]
    ) -> None:
        """Register a shortcut unless its sequence is in use; a refusal is logged and announced."""
        key = f"{plugin_id}.{shortcut.shortcut_id}"
        owner = taken.get(_sequence_key(shortcut.sequence))
        if owner is not None:
            _LOGGER.warning(
                "Plugin %s: the shortcut %s is refused, %s already uses it.",
                title,
                shortcut.sequence,
                owner,
            )
            marker = f"shortcut:{key}"
            if marker not in self._reported:
                self._reported.add(marker)
                self.noticeRaised.emit(
                    f"The plugin {title} cannot use the shortcut {shortcut.sequence}: "
                    f"{owner} already uses it."
                )
            return
        taken[_sequence_key(shortcut.sequence)] = title
        self._shortcuts[key] = _Owned(plugin_id, title, shortcut)

    def _adopt(self, model: QObject | None) -> None:
        """Give a plugin object to this model, so the QML never takes ownership of it."""
        if model is not None and model.parent() is None:
            model.setParent(self)

    @Property(int, notify=changed)
    def revision(self) -> int:
        return self._revision

    @Property(bool, notify=changed)
    def active(self) -> bool:
        """Whether any plugin contributes to the interface."""
        return bool(
            self._activities
            or self._sections
            or self._kinds
            or self._tab_actions
            or self._columns
            or self._track_actions
            or self._pages
            or self._profile_sections
            or self._waiting
            or self._export_targets
            or self._shortcuts
            or self._chapter_actions
        )

    @Property(list, notify=changed)
    def exportTargets(self) -> list[dict[str, str]]:
        """The "Export playlist to" entries of the plugins: ``id`` and ``label``."""
        return [
            {"id": key, "label": owned.item.label} for key, owned in self._export_targets.items()
        ]

    @Slot(str, str)
    def runExportTarget(self, key: str, playlist_id: str) -> None:
        """Run an export target on a local playlist; a failure is announced, never raised."""
        owned = self._export_targets.get(key)
        if owned is not None:
            self._guard(owned.plugin_title, "exporting a playlist", owned.item.run, playlist_id)

    @Property(list, notify=changed)
    def shortcuts(self) -> list[dict[str, str]]:
        """The registered plugin shortcuts: ``id``, ``sequence``, ``label`` and ``plugin``."""
        return [
            {
                "id": key,
                "sequence": owned.item.sequence,
                "label": owned.item.label,
                "plugin": owned.plugin_title,
            }
            for key, owned in self._shortcuts.items()
        ]

    @Slot(str)
    def runShortcut(self, key: str) -> None:
        """Run a plugin shortcut on the graphical thread; a failure is announced, never raised."""
        owned = self._shortcuts.get(key)
        if owned is not None:
            self._guard(owned.plugin_title, "running a shortcut", owned.item.run)

    @Slot(str, dict, result=list)
    def chapterActions(self, track_id: str, entry: Any) -> list[dict[str, str]]:
        """The actions of the plugins for one entry of a tracklist: ``id`` and ``label``.

        ``entry`` is the dictionary the QML holds for the entry. An action whose ``enabled`` is not
        true for it, or raises, is left out.
        """
        chapter = _chapter_from_entry(entry)
        shown: list[dict[str, str]] = []
        for key, owned in self._chapter_actions.items():
            if owned.item.enabled is not None:
                enabled = self._guard(
                    owned.plugin_title,
                    "reading a chapter action",
                    owned.item.enabled,
                    track_id,
                    chapter,
                )
                if not enabled:
                    continue
            shown.append({"id": key, "label": owned.item.label})
        return shown

    @Slot(str, str, int, dict)
    def runChapterAction(self, key: str, track_id: str, index: int, entry: Any) -> None:
        """Run a plugin's tracklist entry action; a failure is announced, never raised."""
        owned = self._chapter_actions.get(key)
        if owned is not None:
            self._guard(
                owned.plugin_title,
                "running a chapter action",
                owned.item.run,
                track_id,
                int(index),
                _chapter_from_entry(entry),
            )

    @Slot()
    def refresh(self) -> None:
        """The data of a plugin changed: counts, badges and buttons are read again, lists reload."""
        self._read_dynamic()
        self._revision += 1
        self.changed.emit()
        self.refreshRequested.emit()

    def _read_dynamic(self) -> None:
        """Read the counts, badges and visibilities the plugins declared; a failure gives none."""
        self._section_counts = {}
        self._activity_badges = {}
        self._action_shown = {}
        for key, section in self._sections.items():
            if section.item.count is not None:
                value = self._guard(section.plugin_title, "counting a section", section.item.count)
                self._section_counts[key] = _as_count(value)
            self._read_action_visibility(
                f"section:{key}", section.plugin_title, section.item.actions
            )
        for key, activity in self._activities.items():
            if activity.item.badge is not None:
                value = self._guard(
                    activity.plugin_title, "counting an activity", activity.item.badge
                )
                self._activity_badges[key] = _as_count(value)
            self._read_action_visibility(
                f"activity:{key}", activity.plugin_title, activity.item.actions
            )

    def _read_action_visibility(
        self, scope: str, plugin_title: str, actions: Sequence[PaneAction]
    ) -> None:
        for action in actions:
            if action.visible is not None:
                shown = self._guard(plugin_title, "reading a button", action.visible)
                self._action_shown[f"{scope}|{action.action_id}"] = bool(shown)

    @Slot(str, int, result=int)
    def sectionCount(self, key: str, _revision: int = 0) -> int:
        """The badge of a section title; 0 hides it. Read again on ``refresh``."""
        return self._section_counts.get(key, 0)

    @Slot(str, int, result=int)
    def activityBadge(self, activity: str, _revision: int = 0) -> int:
        """The badge of an activity-bar button; 0 hides it. Read again on ``refresh``."""
        return self._activity_badges.get(activity, 0)

    @Slot(str, str, int, result=bool)
    def actionShown(self, scope: str, action_id: str, _revision: int = 0) -> bool:
        """Whether a header button is drawn (``scope``: ``activity:<key>`` or ``section:<key>``)."""
        return self._action_shown.get(f"{scope}|{action_id}", True)

    @Slot(str, result=bool)
    def sectionStartsExpanded(self, key: str) -> bool:
        """The state of a section the first time it is shown (read once by the QML)."""
        owned = self._sections.get(key)
        if owned is None:
            return True
        expanded = owned.item.expanded
        if isinstance(expanded, bool):
            return expanded
        value = self._guard(owned.plugin_title, "reading a section", expanded)
        return True if value is None else bool(value)

    @Slot(str, str, bool)
    def foldRow(self, key: str, row_id: str, expanded: bool) -> None:
        """A group row of a section was folded or unfolded by the user: tell the plugin."""
        owned = self._sections.get(key)
        if owned is not None and owned.item.on_fold is not None:
            self._guard(owned.plugin_title, "folding an item", owned.item.on_fold, row_id, expanded)

    # ------------------------------------------------------------------ activities

    @Property(list, notify=changed)
    def activities(self) -> list[dict[str, str]]:
        """The bar buttons of the plugins: ``id``, ``tip``, ``icon`` and ``side``."""
        return [
            {
                "id": key,
                "tip": owned.item.title,
                "icon": owned.item.icon,
                "side": owned.item.side,
            }
            for key, owned in self._activities.items()
        ]

    def has_activity(self, activity: str) -> bool:
        return activity in self._activities

    @Slot(str, result=dict)
    def activityInfo(self, activity: str) -> dict[str, Any]:
        """The header of a plugin activity: its ``title`` and ``actions``."""
        owned = self._activities.get(activity)
        if owned is None:
            return {"title": "", "actions": []}
        return {"title": owned.item.title, "actions": _pane_actions(owned.item.actions)}

    @Slot(str, result=QObject)
    def activityFoot(self, activity: str) -> QObject | None:
        owned = self._activities.get(activity)
        return owned.item.foot if owned is not None else None

    @Slot(str, str)
    def runActivityAction(self, activity: str, action_id: str) -> None:
        owned = self._activities.get(activity)
        if owned is not None:
            self._run_pane_action(owned.plugin_title, owned.item.actions, action_id)

    # ------------------------------------------------------------------ sidebar sections

    @Slot(str, result=list)
    def sections(self, activity: str) -> list[dict[str, Any]]:
        """The sections shown in an activity: ``key``, ``title``, ``actions``, ``plugin``."""
        found: list[dict[str, Any]] = []
        for key, owned in self._sections.items():
            target = owned.item.activity
            wanted = (
                target if target in {"explorer", "playlists"} else f"{owned.plugin_id}.{target}"
            )
            if wanted == activity:
                found.append(
                    {
                        "key": key,
                        "title": owned.item.title,
                        "plugin": owned.plugin_title,
                        "actions": _pane_actions(owned.item.actions),
                        "dropKeys": list(owned.item.drop_keys),
                    }
                )
        return found

    @Slot(str, result=QObject)
    def sectionModel(self, key: str) -> QObject | None:
        owned = self._sections.get(key)
        return owned.item.model if owned is not None else None

    @Slot(str, str)
    def runSectionAction(self, key: str, action_id: str) -> None:
        owned = self._sections.get(key)
        if owned is not None:
            self._run_pane_action(owned.plugin_title, owned.item.actions, action_id)

    @Slot(str, str, str)
    def dropOnSectionRow(self, key: str, row_id: str, payload: str) -> None:
        """A drag of a plugin with one of the section's ``drop_keys`` landed on a row (plan 149)."""
        owned = self._sections.get(key)
        if owned is None or owned.item.on_drop is None:
            return
        self._guard(owned.plugin_title, "dropping on an item", owned.item.on_drop, row_id, payload)

    @Slot(str, str)
    def activateRow(self, key: str, row_id: str) -> None:
        """A row of a section was clicked: ask the plugin which tab to open."""
        owned = self._sections.get(key)
        if owned is None or owned.item.activate is None:
            return
        request = self._guard(owned.plugin_title, "opening an item", owned.item.activate, row_id)
        if request is not None and request.kind in self._kinds:
            self.tabRequested.emit(request.kind, request.ref)

    def _run_pane_action(
        self, plugin_title: str, actions: Sequence[PaneAction], action_id: str
    ) -> None:
        for action in actions:
            if action.action_id == action_id:
                self._guard(plugin_title, action.tip, action.run)
                return

    # ------------------------------------------------------------------ tab kinds

    def is_plugin_kind(self, kind: str) -> bool:
        return kind in self._kinds

    @Slot(str, result=bool)
    def isTrackList(self, kind: str) -> bool:
        """Whether ``kind`` is a plugin tab shown with the core track list."""
        return self.is_track_list_kind(kind)

    def is_track_list_kind(self, kind: str) -> bool:
        owned = self._kinds.get(kind)
        return owned is not None and not isinstance(owned.item.content, Path | LibraryTracks)

    @Slot(str, result=bool)
    def isLibraryList(self, kind: str) -> bool:
        """Whether ``kind`` is a plugin tab shown in the local folder view (``LibraryTracks``)."""
        return self.is_library_list_kind(kind)

    def is_library_list_kind(self, kind: str) -> bool:
        """Whether ``kind`` is a plugin tab shown in the local folder view (``LibraryTracks``)."""
        owned = self._kinds.get(kind)
        return owned is not None and isinstance(owned.item.content, LibraryTracks)

    def library_track_ids(self, kind: str, ref: str) -> list[str]:
        """The library track ids of a ``LibraryTracks`` tab (job thread); none when it fails."""
        owned = self._kinds.get(kind)
        if owned is None or not isinstance(owned.item.content, LibraryTracks):
            return []
        given = self._guard(owned.plugin_title, "reading a list", owned.item.content.track_ids, ref)
        return [str(identity) for identity in given or () if identity]

    @Slot(str, result=bool)
    def hasTabHeader(self, kind: str) -> bool:
        """Whether the plugin gave a ``TabKind.header``, which the folder view heading then uses."""
        owned = self._kinds.get(kind)
        return owned is not None and owned.item.header is not None

    def plugin_title(self, plugin_id: str) -> str:
        """The title of a running plugin, or an empty string."""
        return self._titles.get(plugin_id, "")

    def request_page(self, plugin_id: str, tab: str) -> None:
        """Remember the page a plugin asked for in Plugins; an unknown page opens About."""
        key = f"{SETTINGS_PAGE_PREFIX}{plugin_id}.{tab}" if tab else "about"
        if tab and key not in self._pages:
            logging.getLogger(f"mtee.plugins.{plugin_id}").error(
                "open_plugin_page refused %r: the plugin has no such Settings page; About opens.",
                tab,
            )
            key = "about"
        self._page_requests[plugin_id] = key
        self.pageRequested.emit(plugin_id)

    @Slot(str, result=str)
    def takePageRequest(self, plugin_id: str) -> str:
        """The page key a plugin asked for and not yet taken, or an empty string; then cleared."""
        return self._page_requests.pop(plugin_id, "")

    def tab_title(self, kind: str, ref: str) -> str:
        owned = self._kinds.get(kind)
        if owned is None:
            return ref
        title = self._guard(owned.plugin_title, "naming a tab", owned.item.title_fn, ref)
        return str(title) if title else owned.plugin_title

    def tab_icon(self, kind: str) -> str:
        owned = self._kinds.get(kind)
        return owned.item.icon if owned is not None else ""

    @Slot(str, result=str)
    def tabQml(self, kind: str) -> str:
        """The URL of the QML file of a tab kind, or an empty string for a track list."""
        owned = self._kinds.get(kind)
        if owned is None or not isinstance(owned.item.content, Path):
            return ""
        return QUrl.fromLocalFile(str(owned.item.content)).toString()

    @Slot(str, result=QObject)
    def tabBackend(self, kind: str) -> QObject | None:
        owned = self._kinds.get(kind)
        return owned.item.backend if owned is not None else None

    @Slot(str, str, int, result=dict)
    def tabHeader(self, kind: str, ref: str, _revision: int = 0) -> dict[str, str]:
        """The header of a plugin track list: ``title``, ``kindLabel``, ``description``, ..."""
        owned = self._kinds.get(kind)
        header = TabHeader(title=self.tab_title(kind, ref))
        if owned is not None and owned.item.header is not None:
            given = self._guard(owned.plugin_title, "drawing a header", owned.item.header, ref)
            if isinstance(given, TabHeader):
                header = given
        return {
            "name": header.title,
            "kindLabel": header.kind_label,
            "description": header.description,
            "creator": header.creator,
            "metaText": header.meta,
        }

    def track_rows(
        self, kind: str, ref: str, library_track: Callable[[str], dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The rows of a plugin track list as the list model shows them (job thread).

        A row with a ``track_id`` found in the library takes the library values (path, cover,
        format…) under the title, artist, album and duration of the plugin; a row without
        one, or whose file is not readable, is unavailable.
        """
        owned = self._kinds.get(kind)
        if owned is None or isinstance(owned.item.content, Path | LibraryTracks):
            return []
        given = self._guard(owned.plugin_title, "reading a list", owned.item.content, ref)
        rows: list[dict[str, Any]] = []
        for item in given or ():
            if isinstance(item, TrackListRow):
                rows.append(_list_row(item, library_track(item.track_id) if item.track_id else {}))
        return rows

    # ------------------------------------------------------------------ header buttons

    @Slot(str, str, int, result=list)
    def headerActions(self, kind: str, ref: str, _revision: int = 0) -> list[dict[str, Any]]:
        """The buttons beside Play and Shuffle of a tab: ``id``, ``label``, ``icon``, ``kind``..."""
        buttons: list[dict[str, Any]] = []
        for owned in self._tab_actions:
            action = owned.item
            if action.tab_kind != kind:
                continue
            label = action.label
            if callable(label):
                label = self._guard(owned.plugin_title, "naming a button", label, ref)
            enabled = True
            if action.enabled is not None:
                enabled = bool(
                    self._guard(owned.plugin_title, "reading a button", action.enabled, ref)
                )
            reason = ""
            if action.disabled_reason is not None:
                reason = str(
                    self._guard(owned.plugin_title, "reading a button", action.disabled_reason, ref)
                    or ""
                )
                enabled = enabled and not reason
            checked = False
            if action.checked is not None:
                checked = bool(
                    self._guard(owned.plugin_title, "reading a button", action.checked, ref)
                )
            buttons.append(
                {
                    "id": f"{owned.plugin_id}.{action.action_id}",
                    "label": str(label or ""),
                    "icon": action.icon,
                    "kind": action.kind,
                    "checked": checked,
                    "enabled": enabled,
                    "reason": reason,
                }
            )
        return buttons

    @Slot(str, int, result=str)
    def playlistMeta(self, playlist_id: str, _revision: int = 0) -> str:
        """The phrases plugins add to the meta line of a local playlist, joined with `` · ``."""
        phrases = [
            str(
                self._guard(
                    owned.plugin_title, "describing a playlist", owned.item.text, playlist_id
                )
                or ""
            )
            for owned in self._playlist_meta
        ]
        return " · ".join(phrase for phrase in phrases if phrase)

    @Slot(str, str)
    def runHeaderAction(self, action_key: str, ref: str) -> None:
        for owned in self._tab_actions:
            if f"{owned.plugin_id}.{owned.item.action_id}" == action_key:
                self._guard(owned.plugin_title, "running a button", owned.item.run, ref)
                self.refresh()
                return

    # ------------------------------------------------------------------ columns

    @Property(list, notify=changed)
    def columnOptions(self) -> list[dict[str, Any]]:
        """The entries the column picker adds: ``key``, ``label``, ``plugin`` and ``width``."""
        return column_options(self._columns)

    def has_column(self, key: str) -> bool:
        return any(item.key == key for item in self._columns)

    def decorate(
        self, rows: list[dict[str, Any]], kind: str = "", ref: str = ""
    ) -> list[dict[str, Any]]:
        """Add the plugin cells to the rows of the list ``kind``/``ref`` (job thread)."""
        return decorate_rows(rows, self._columns, kind, ref)

    def sort_text(self, key: str, row: Mapping[str, Any]) -> str:
        """The text a plugin column shows for a row, to sort by it."""
        cell = (row.get("plugin") or {}).get(key) or {}
        return str(cell.get("text", ""))

    @Slot(str, dict, result=list)
    def hiddenColumns(self, kind: str, preferences: dict[str, Any]) -> list[str]:
        """The hidden columns of a layout, adding the plugin columns that start hidden."""
        return effective_hidden(preferences, self._columns, kind)

    @Slot(str, dict, str, result=dict)
    def toggledColumns(self, kind: str, preferences: dict[str, Any], key: str) -> dict[str, Any]:
        return toggled_columns(preferences, self._columns, kind, key)

    @Slot(str, int, result=dict)
    def tabColumns(self, kind: str, _revision: int = 0) -> dict[str, Any]:
        """The saved column layout of a plugin tab kind."""
        return self._columns_store.preferences(kind)

    @Slot(str, dict)
    def setTabColumns(self, kind: str, preferences: dict[str, Any]) -> None:
        self._columns_store.save(kind, preferences)
        self.changed.emit()

    @Slot(str)
    def resetTabColumns(self, kind: str) -> None:
        self._columns_store.reset(kind)
        self.changed.emit()

    def resize_column(self, kind: str, key: str, width: int) -> None:
        self._columns_store.resize(kind, key, width)
        self.changed.emit()

    def move_column(self, kind: str, key: str, offset: int) -> None:
        self._columns_store.move(kind, key, offset, self._column_keys())
        self.changed.emit()

    def move_column_relative(self, kind: str, key: str, target: str, after: bool) -> None:
        self._columns_store.move_relative(kind, key, target, after, self._column_keys())
        self.changed.emit()

    def _column_keys(self) -> list[str]:
        return [item.key for item in self._columns]

    @Slot(dict)
    def runRowAction(self, row: dict[str, Any]) -> None:
        """The inline button of a row was pressed: the column that named it handles it."""
        key = str(row.get("rowActionColumn", ""))
        for registered in self._columns:
            if registered.key == key and registered.column.run_action is not None:
                self._guard(
                    registered.plugin_title,
                    "running a row button",
                    registered.column.run_action,
                    row,
                )
                self.refresh()
                return

    # ------------------------------------------------------------------ track menu

    def track_action_items(self, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """The menu entries for the selected rows: captions (``header``) and actions (``key``)."""
        groups: dict[str, list[dict[str, Any]]] = {}
        for key, owned in self._track_actions.items():
            action = owned.item
            if action.enabled_fn is not None and not self._guard(
                owned.plugin_title, "reading a menu entry", action.enabled_fn, rows
            ):
                continue
            groups.setdefault(action.group, []).append({"key": key, "label": action.label})
        items: list[dict[str, Any]] = []
        for group, entries in groups.items():
            items.append({"header": True, "label": group, "key": ""})
            items.extend({"header": False, **entry} for entry in entries)
        return items

    def run_track_action(self, key: str, rows: Sequence[Mapping[str, Any]]) -> None:
        owned = self._track_actions.get(key)
        if owned is not None:
            self._guard(owned.plugin_title, owned.item.label, owned.item.run, rows)

    # ------------------------------------------------------------------ settings pages

    @Slot(str, result=list)
    def settingsPagesFor(self, plugin_id: str) -> list[dict[str, str]]:
        """The Settings pages of one running plugin, ``key`` and ``label``, in declaration order.

        They are the tabs of the plugin's page (plan 138). A plugin that is not running has none.
        """
        return [
            {"key": key, "label": owned.item.label}
            for key, owned in self._pages.items()
            if owned.plugin_id == plugin_id
        ]

    @Slot(str, result=str)
    def settingsPageQml(self, key: str) -> str:
        owned = self._pages.get(key)
        return QUrl.fromLocalFile(str(owned.item.content)).toString() if owned else ""

    @Slot(str, result=QObject)
    def settingsPageBackend(self, key: str) -> QObject | None:
        owned = self._pages.get(key)
        return owned.item.backend if owned is not None else None

    # ------------------------------------------------------------------ profile sections

    @Slot(result=list)
    def profileSections(self) -> list[dict[str, str]]:
        """The Profile page blocks of the running plugins: ``key`` (the plugin id) and ``title``."""
        return [
            {"key": plugin_id, "title": owned.item.title}
            for plugin_id, owned in self._profile_sections.items()
        ]

    @Slot(str, result=str)
    def profileSectionQml(self, key: str) -> str:
        owned = self._profile_sections.get(key)
        return QUrl.fromLocalFile(str(owned.item.content)).toString() if owned else ""

    @Slot(str, result=QObject)
    def profileSectionBackend(self, key: str) -> QObject | None:
        owned = self._profile_sections.get(key)
        return owned.item.backend if owned is not None else None

    # ------------------------------------------------------------------ waiting for the user

    def _watch_waiting(self, model: QAbstractItemModel) -> None:
        """Count again whenever the plugin changes the rows of a waiting group."""
        for signal in (
            model.modelReset,
            model.rowsInserted,
            model.rowsRemoved,
            model.layoutChanged,
        ):
            signal.connect(self._update_waiting)

    def _update_waiting(self) -> None:
        count = sum(group.item.model.rowCount() for group in self._waiting.values())
        if count != self._waiting_count:
            self._waiting_count = count
            self.waitingChanged.emit()

    @Property(int, notify=waitingChanged)
    def waitingCount(self) -> int:
        """How many items wait for the user in all groups: they count in the bell badge."""
        return self._waiting_count

    @Property(list, notify=changed)
    def waitingGroups(self) -> list[dict[str, str]]:
        """The groups of the Tasks page and pane: ``key``, ``title`` and ``plugin``."""
        return [
            {"key": key, "title": owned.item.title, "plugin": owned.plugin_title}
            for key, owned in self._waiting.items()
        ]

    @Slot(str, result=QObject)
    def waitingModel(self, key: str) -> QObject | None:
        """The rows of a group: ``id``, ``title``, ``subtitle`` and ``action``."""
        owned = self._waiting.get(key)
        return owned.item.model if owned is not None else None

    @Slot(str, str)
    def runWaiting(self, key: str, row_id: str) -> None:
        """The primary button of an item was pressed: the plugin may name a tab to open."""
        owned = self._waiting.get(key)
        if owned is None:
            return
        request = self._guard(
            owned.plugin_title, "answering a waiting item", owned.item.run, row_id
        )
        if request is not None and request.kind in self._kinds:
            self.tabRequested.emit(request.kind, request.ref)

    @Slot(str, str)
    def dismissWaiting(self, key: str, row_id: str) -> None:
        owned = self._waiting.get(key)
        if owned is not None:
            self._guard(owned.plugin_title, "dismissing a waiting item", owned.item.dismiss, row_id)

    # ------------------------------------------------------------------ save dialogs

    def request_save_file(
        self,
        plugin_id: str,
        title: str,
        suggested_name: str,
        name_filters: Sequence[str],
        folder: str,
        on_chosen: Callable[[Path | None], None],
    ) -> None:
        """Ask the window for a save dialog; ``on_chosen`` gets the path or ``None`` (plan 149, C8).

        The folder is used when it exists; otherwise the dialog starts in the Documents folder.
        """
        self._save_sequence += 1
        request_id = str(self._save_sequence)
        self._save_requests[request_id] = _SaveRequest(
            self._titles.get(plugin_id, plugin_id), on_chosen
        )
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        start = Path(folder) if folder and Path(folder).is_dir() else Path(documents)
        self.saveFileRequested.emit(
            request_id,
            title,
            suggested_name,
            list(name_filters),
            QUrl.fromLocalFile(str(start)).toString(),
        )

    @Slot(str, str)
    def saveFileChosen(self, request_id: str, url: str) -> None:
        """The answer of the save dialog: a file URL, or "" for a cancel (plan 149, C8)."""
        request = self._save_requests.pop(request_id, None)
        if request is None:
            return
        local = QUrl(url).toLocalFile() if url else ""
        path = Path(local) if local else None
        self._guard(request.plugin_title, "saving a file", request.on_chosen, path)

    # ------------------------------------------------------------------ dialogs

    def open_dialog(self, key: str, ref: str) -> None:
        """Ask the window to show the dialog ``key`` (``<plugin_id>.<dialog_id>``)."""
        if key in self._dialogs:
            self.dialogRequested.emit(key, ref)

    @Slot(str, result=str)
    def dialogQml(self, key: str) -> str:
        """The URL of the QML file of a dialog, or an empty text."""
        owned = self._dialogs.get(key)
        return QUrl.fromLocalFile(str(owned.item.content)).toString() if owned else ""

    @Slot(str, result=QObject)
    def dialogBackend(self, key: str) -> QObject | None:
        owned = self._dialogs.get(key)
        return owned.item.backend if owned is not None else None

    @Slot(str, result=int)
    def dialogWidth(self, key: str) -> int:
        """The width in pixels the plugin asked for its dialog ``key`` (480 when unknown)."""
        owned = self._dialogs.get(key)
        return owned.item.width if owned is not None else 480

    # ------------------------------------------------------------------ delete choices

    def delete_choices(self, track_ids: Sequence[str]) -> list[dict[str, Any]]:
        """The choices the running plugins add to the delete confirmation for ``track_ids``.

        One group per plugin that offers something, in the order the plugins were registered:
        ``plugin`` (its title), ``pluginId`` and ``choices``, each ``key``, ``label``,
        ``description``, ``tone`` (``normal`` or ``danger``) and ``replaces``. A plugin whose
        ``offer`` fails, or that returns nothing usable, is left out: the confirmation of the
        core is never held back by a plugin. Graphical thread.
        """
        groups: list[dict[str, Any]] = []
        for owned in self._delete_choices.values():
            offered = self._guard(
                owned.plugin_title, "offering delete choices", owned.item.offer, tuple(track_ids)
            )
            choices: list[dict[str, Any]] = []
            seen: set[str] = set()
            for choice in offered or ():
                if (
                    not isinstance(choice, DeleteChoice)
                    or not choice.choice_id
                    or not choice.label.strip()
                    or choice.choice_id in seen
                ):
                    continue
                seen.add(choice.choice_id)
                choices.append(
                    {
                        "key": f"{owned.plugin_id}.{choice.choice_id}",
                        "label": choice.label,
                        "description": choice.description,
                        "tone": "danger" if choice.tone == "danger" else "normal",
                        "replaces": bool(choice.replaces_recycle),
                    }
                )
            if choices:
                groups.append(
                    {
                        "plugin": owned.plugin_title,
                        "pluginId": owned.plugin_id,
                        "choices": choices,
                    }
                )
        return groups

    def run_delete_choice(
        self,
        key: str,
        track_ids: Sequence[str],
        job: JobContext,
        recycle: Callable[[Sequence[str]], RecycleOutcome],
    ) -> str:
        """Run the choice ``key`` of a plugin and return the sentence to show; job thread.

        ``recycle`` is what the request's ``recycle`` calls: the core's recycle of the files the
        user confirmed. The plugin's exception is not caught here: the caller shows it. Raises
        ``LookupError`` when the plugin or its choices are gone.
        """
        plugin_id, _, choice_id = key.partition(".")
        owned = self._delete_choices.get(plugin_id)
        if owned is None or not choice_id:
            raise LookupError("The plugin that offered this choice is no longer running.")
        request = DeleteRequest(choice_id, tuple(track_ids), job, recycle)
        done = owned.item.run(request)
        return done if isinstance(done, str) and done.strip() else "Done."

    # ------------------------------------------------------------------ library scans

    def library_scanned(self, root: Path) -> None:
        """Tell the running plugins that the scan of the library folder ``root`` finished."""
        for owned in self._scan_hooks:
            self._guard(owned.plugin_title, "reading a scanned folder", owned.item.callback, root)

    # ------------------------------------------------------------------ guard

    def _guard(self, plugin_title: str, what: str, call: Callable[..., Any], *args: Any) -> Any:
        """Run a function of a plugin; a failure is logged, announced once, and gives ``None``."""
        try:
            return call(*args)
        except Exception as error:
            _LOGGER.error("Plugin %s failed while %s.", plugin_title, what, exc_info=error)
            marker = f"{plugin_title}:{what}"
            if marker not in self._reported:
                self._reported.add(marker)
                self.noticeRaised.emit(f"The plugin {plugin_title} failed while {what}: {error}")
            return None


# The shortcuts of the core, as Qt writes them: a plugin shortcut may not reuse one of them. Keep in
# step with components/AppShortcuts.qml, the Keyboard shortcuts page of Settings, and the keys the
# core handles in its text fields and views (Ctrl+S saves the info panel, Ctrl+A selects all).
CORE_SHORTCUT_SEQUENCES: tuple[str, ...] = (
    "Space",
    "Ctrl+Right",
    "Ctrl+Left",
    "Ctrl+B",
    "Ctrl+Alt+B",
    "Ctrl+Shift+E",
    "Ctrl+,",
    "Ctrl+\\",
    "Ctrl+Shift+\\",
    "Ctrl+I",
    "Alt+Q",
    "Alt+H",
    "Ctrl+Tab",
    "Ctrl+Shift+Tab",
    "Ctrl+Alt+Left",
    "Ctrl+Alt+Right",
    "Ctrl+Alt+Up",
    "Ctrl+Alt+Down",
    "Ctrl+W",
    "Ctrl+Shift+W",
    "Ctrl+Shift+Left",
    "Ctrl+Shift+Right",
    "Alt+Left",
    "Alt+Right",
    "Ctrl+Z",
    "Ctrl+S",
    "Ctrl+A",
    "Del",
    "F11",
    "PgDown",
    "Down",
    "PgUp",
    "Up",
    "Esc",
    *(f"Alt+{number}" for number in range(1, 6)),
    *(f"Ctrl+{number}" for number in range(1, 10)),
)
_KEY_ALIASES = {
    "control": "ctrl",
    "esc": "escape",
    "del": "delete",
    "pgup": "pageup",
    "pgdown": "pagedown",
}


@dataclass(frozen=True)
class _SaveRequest:
    """A save dialog a plugin asked for: the title of the plugin and where the answer goes."""

    plugin_title: str
    on_chosen: Callable[[Path | None], None]


def _sequence_key(sequence: str) -> str:
    """The comparable form of a key sequence: lowercase, with the usual aliases of Qt's names."""
    parts = (part.strip().lower() for part in sequence.split("+"))
    return "+".join(_KEY_ALIASES.get(part, part) for part in parts)


def _chapter_from_entry(entry: Any) -> Chapter:
    """Rebuild the ``Chapter`` of a tracklist entry from the dictionary the QML holds for it."""
    data: Mapping[str, Any] = entry if isinstance(entry, Mapping) else {}
    try:
        start = float(data.get("start", 0.0))
    except (TypeError, ValueError):
        start = 0.0
    return Chapter(
        start_seconds=start,
        title=str(data.get("title", "")),
        artist=str(data.get("artist", "")),
        track_id=str(data.get("trackId", "")),
        ref=str(data.get("ref", "")),
    )


def _pane_actions(actions: Sequence[PaneAction]) -> list[dict[str, str]]:
    return [
        {"id": item.action_id, "tip": item.tip, "icon": item.icon, "label": item.label}
        for item in actions
    ]


def _as_count(value: Any) -> int:
    """A count read from a plugin, never negative; anything that is not a number is 0."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _list_row(item: TrackListRow, library: dict[str, Any]) -> dict[str, Any]:
    """Build the row dictionary of the track list for one ``TrackListRow``."""
    if library and is_non_file_row(library):
        available = row_is_available(library)  # a track a plugin provides has no file to find
    else:
        available = bool(
            library
            and library.get("rootId")
            and library.get("status") == "readable"
            and library.get("path")
            and Path(str(library["path"])).is_file()
        )
    seconds = round(item.duration_seconds)
    row: dict[str, Any] = dict(library) if available else {}
    row.update(
        {
            "id": item.row_id,
            "trackId": item.track_id if available else "",
            "available": available,
            "title": item.title,
            "artist": item.artist,
            "album": item.album,
            "seconds": seconds,
            "duration": f"{seconds // 60}:{seconds % 60:02d}" if seconds else "",
            "cover": row.get("cover", -1),
            "coverUrl": row.get("coverUrl", "") if available else "",
            "key": row.get("key", ""),
            "data": dict(item.data),
        }
    )
    return row
