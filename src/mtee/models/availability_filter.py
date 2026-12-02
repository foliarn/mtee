"""The availability choice of the track lists: "All", "On this PC" or "Only on the server".

One stored choice serves every track list (plan 125.3, three states since plan 145). The choice
is in force only while a plugin provides ``TrackAvailability``; without one, no track is asked
about and nothing changes on screen. With a provider, every refresh of a track list asks it once,
for all the rows together, which tracks are remote: the answer hides rows (per the choice) and
marks the remote ones, which the rows draw with a cloud.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from mtee.plugins.availability_registry import TrackAvailabilityRegistry

__all__ = [
    "MODE_ALL",
    "MODE_LOCAL",
    "MODE_REMOTE",
    "SETTING_AVAILABILITY_MODE",
    "SETTING_HIDE_NOT_ON_DEVICE",
    "AvailabilityFilter",
]

MODE_ALL = "all"
MODE_LOCAL = "local"
MODE_REMOTE = "remote"
_MODES = (MODE_ALL, MODE_LOCAL, MODE_REMOTE)

SETTING_AVAILABILITY_MODE = "library/availability_filter"
# The boolean this choice replaces; read once to migrate it (true meant "On this PC").
SETTING_HIDE_NOT_ON_DEVICE = "library/hide_not_on_device"


class _Settings(Protocol):
    def get_json(self, key: str, default: Any = None) -> Any: ...

    def set_json(self, key: str, value: Any) -> None: ...


class AvailabilityFilter:
    """The stored choice, the provider that answers, and the tracks to leave out or mark."""

    def __init__(self) -> None:
        self._registry: TrackAvailabilityRegistry | None = None
        self._settings: _Settings | None = None
        self._mode = MODE_ALL

    def attach(self, registry: TrackAvailabilityRegistry, settings: _Settings) -> None:
        """Use ``registry`` for the answers and ``settings`` for the stored choice."""
        self._registry = registry
        self._settings = settings
        stored = settings.get_json(SETTING_AVAILABILITY_MODE, None)
        if stored in _MODES:
            self._mode = str(stored)
            return
        # First start with this choice: carry the old "Hide tracks not on this device" over.
        legacy = settings.get_json(SETTING_HIDE_NOT_ON_DEVICE, False)
        self._mode = MODE_LOCAL if legacy is True else MODE_ALL
        if legacy is True:
            settings.set_json(SETTING_AVAILABILITY_MODE, self._mode)

    @property
    def provided(self) -> bool:
        """Return whether a running plugin provides track availability."""
        return self._registry is not None and self._registry.provided

    @property
    def mode(self) -> str:
        """Return the stored choice, whether or not a plugin answers for it."""
        return self._mode

    @property
    def hiding(self) -> bool:
        """Return whether rows are being left out: a provider exists and the choice is not All."""
        return self.provided and self._mode != MODE_ALL

    def set_mode(self, mode: str) -> None:
        """Store the choice for every track list; an unknown value counts as "all"."""
        self._mode = mode if mode in _MODES else MODE_ALL
        if self._settings is not None:
            self._settings.set_json(SETTING_AVAILABILITY_MODE, self._mode)

    def classify(self, track_ids: Sequence[str]) -> tuple[frozenset[str], frozenset[str]]:
        """Return ``(hidden, remote)`` among ``track_ids`` with one question to the provider.

        ``remote`` is every track the provider reports as remote; ``hidden`` is the tracks to
        leave out for the choice: the remote ones for "On this PC", the others for "Only on the
        server". Nothing is asked without a provider.
        """
        if self._registry is None or not self._registry.provided:
            return frozenset(), frozenset()
        remote = self._registry.remote_ids(track_ids)
        if self._mode == MODE_LOCAL:
            return remote, remote
        if self._mode == MODE_REMOTE:
            return frozenset(item for item in track_ids if item not in remote), remote
        return frozenset(), remote
