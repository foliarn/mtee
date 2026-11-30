"""What the player needs to reach the audio of a track that has no file (plan 125.2)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from mtee.domain.source_tracks import PlayableSource

__all__ = ["SourceOpenError", "SourceTagAccess", "SourceWriteError", "TrackSourceOpener"]


class SourceOpenError(RuntimeError):
    """The audio of a plugin track could not be reached; the message names the plugin."""

    readable = True


class SourceWriteError(RuntimeError):
    """A tag write or a rename of a plugin track failed; the message names the plugin."""

    readable = True


class SourceTagAccess(Protocol):
    """Writes the tags and the name of a plugin track, through the plugin's ``TrackSource``.

    ``supports_*`` tells whether the running plugin offers the hook, so the core shows the
    fields as editable or the rename as available. The writes run on a job thread and raise
    ``SourceWriteError`` with a sentence that names the plugin.
    """

    def supports_write_tags(self, plugin_id: str) -> bool: ...

    def supports_rename(self, plugin_id: str) -> bool: ...

    def write_tags(
        self, plugin_id: str, source_key: str, changes: Mapping[str, str | None]
    ) -> None: ...

    def rename(self, plugin_id: str, source_key: str, new_name: str) -> None: ...


class TrackSourceOpener(Protocol):
    """Resolves a plugin track into something the player can load.

    ``open`` may take a network round trip: the player calls it off the graphical thread.
    It raises ``SourceOpenError`` with a sentence that names the plugin.
    """

    def open(self, plugin_id: str, source_key: str) -> PlayableSource: ...

    def open_seekable(self, plugin_id: str, source_key: str) -> PlayableSource:
        """A source the player can seek in; raises ``SourceOpenError`` when there is none."""
        ...

    def plugin_title(self, plugin_id: str) -> str: ...
