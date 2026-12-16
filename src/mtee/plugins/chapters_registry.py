"""The ``TrackChapters`` of the running plugins, as the track lists ask for them (plan 147)."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence

from mtee.plugins.api import Chapter, TrackChapters
from mtee.plugins.loader import LoadedPlugin, PluginStatus

__all__ = ["TrackChaptersRegistry"]

_LOGGER = logging.getLogger(__name__)


class TrackChaptersRegistry:
    """Asks the running plugins that provide ``TrackChapters`` which tracks have a tracklist.

    The providers are kept in load order. Both methods run on a job thread, never on the graphical
    one. For a list of tracks, each provider is asked only about the tracks no earlier provider
    named, so the first one that names a track owns it. A provider that raises counts as naming
    nothing, and its failure is logged.
    """

    def __init__(self) -> None:
        self._providers: list[tuple[str, TrackChapters]] = []

    def register(self, records: Sequence[LoadedPlugin]) -> None:
        """Remember the ``TrackChapters`` of the running plugins, in load order."""
        self._providers = []
        for record in records:
            if record.status is not PluginStatus.RUNNING:
                continue
            for contribution in record.contributions:
                if isinstance(contribution, TrackChapters):
                    self._providers.append((record.plugin_id, contribution))

    @property
    def provided(self) -> bool:
        """Return whether a running plugin provides tracklists."""
        return bool(self._providers)

    def with_chapters(self, track_ids: Sequence[str]) -> frozenset[str]:
        """Return the identifiers among ``track_ids`` that have a tracklist."""
        remaining = list(dict.fromkeys(str(track_id) for track_id in track_ids if track_id))
        found: set[str] = set()
        for plugin_id, provider in self._providers:
            if not remaining:
                break
            named = self._named_by(plugin_id, provider, remaining)
            if named:
                found |= named
                remaining = [track_id for track_id in remaining if track_id not in named]
        return frozenset(found)

    def chapters(self, track_id: str) -> list[Chapter]:
        """Return the entries of ``track_id``, sorted by start, from the provider that owns it.

        Entries with a negative or non-finite start are dropped. No owner, or a failing
        provider, gives an empty list.
        """
        if not track_id:
            return []
        for plugin_id, provider in self._providers:
            if track_id in self._named_by(plugin_id, provider, [track_id]):
                return self._read(plugin_id, provider, track_id)
        return []

    def _named_by(
        self, plugin_id: str, provider: TrackChapters, track_ids: Sequence[str]
    ) -> set[str]:
        try:
            named = {str(track_id) for track_id in provider.has_chapters(track_ids)}
        except Exception:
            _LOGGER.exception("Plugin %s could not tell which tracks have a tracklist.", plugin_id)
            return set()
        return named & set(track_ids)

    def _read(self, plugin_id: str, provider: TrackChapters, track_id: str) -> list[Chapter]:
        try:
            given = list(provider.chapters(track_id))
        except Exception:
            _LOGGER.exception("Plugin %s could not give the tracklist of %s.", plugin_id, track_id)
            return []
        entries = [
            item
            for item in given
            if isinstance(item, Chapter)
            and isinstance(item.start_seconds, (int, float))
            and math.isfinite(item.start_seconds)
            and item.start_seconds >= 0
        ]
        return sorted(entries, key=lambda item: item.start_seconds)
