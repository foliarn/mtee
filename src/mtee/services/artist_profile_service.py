"""Artist profiles on the graphical thread: image copies, source links, liked (plan 139).

The service wraps ``ArtistProfileRepository``. An image chosen by the user is byte-copied into
``<data dir>/artist-images/<uuid>.<ext>``; the source file is only read. When an image is replaced
or removed, its copy goes to the Recycle Bin through the trash service: nothing is ever deleted
permanently. If the bin is unavailable the old copy stays and a warning is returned, and the
change itself still happens.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QUrl, Signal

from mtee.domain.artist_links import normalize_link
from mtee.persistence.artist_profile_repository import (
    ArtistProfile,
    ArtistProfileRepository,
    ArtistProfileSnapshot,
)
from mtee.services.trash_service import TrashService, TrashServiceError

__all__ = [
    "ARTIST_IMAGE_DIRECTORY_NAME",
    "IMAGE_EXTENSIONS",
    "MAX_IMAGE_BYTES",
    "ArtistProfileService",
]

_LOGGER = logging.getLogger(__name__)

ARTIST_IMAGE_DIRECTORY_NAME = "artist-images"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
# Accepted extensions (lower case) and the extension of the stored copy.
IMAGE_EXTENSIONS: dict[str, str] = {
    ".png": ".png",
    ".jpg": ".jpg",
    ".jpeg": ".jpeg",
    ".webp": ".webp",
}


class ArtistProfileService(QObject):
    """Reads and writes the artist profiles; emits ``profilesChanged`` after each change."""

    profilesChanged = Signal()  # noqa: N815 - Qt signal name, read from QML

    def __init__(
        self,
        repository: ArtistProfileRepository,
        data_dir: Path,
        *,
        trash: TrashService | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._repository = repository
        self._image_dir = data_dir / ARTIST_IMAGE_DIRECTORY_NAME
        self._trash = trash if trash is not None else TrashService()

    @property
    def image_dir(self) -> Path:
        return self._image_dir

    # ------------------------------------------------------------------ reads

    def profile(self, key: str) -> ArtistProfile | None:
        return self._repository.profile(key)

    def profiles(self) -> dict[str, ArtistProfile]:
        return self._repository.profiles()

    def image_path(self, key: str) -> Path | None:
        """Return the stored image of ``key``, or ``None`` when there is none on disk."""
        profile = self._repository.profile(key)
        if (
            profile is None
            or not profile.image_file
            or Path(profile.image_file).name != profile.image_file
        ):
            return None
        path = self._image_dir / profile.image_file
        return path if path.is_file() else None

    def image_url(self, key: str) -> str:
        """Return the ``file:`` URL of the image of ``key``, or an empty string."""
        path = self.image_path(key)
        return QUrl.fromLocalFile(str(path)).toString() if path is not None else ""

    # ------------------------------------------------------------------ likes and links

    def set_liked(self, key: str, liked: bool) -> None:
        self._repository.set_liked(key, liked)
        self.profilesChanged.emit()

    def toggle_liked(self, key: str) -> bool:
        """Flip the liked mark of ``key`` and return the new value."""
        profile = self._repository.profile(key)
        liked = not (profile.liked if profile is not None else False)
        self.set_liked(key, liked)
        return liked

    def set_links(self, key: str, texts: list[str] | tuple[str, ...]) -> tuple[bool, str]:
        """Replace the links of ``key`` by the typed ``texts``.

        Blank entries are skipped and repeated addresses kept once, in the first order. An
        address that is not http(s) refuses the whole change and is named in the error.
        """
        urls: list[str] = []
        for text in texts:
            if not text.strip():
                continue
            url = normalize_link(text)
            if url is None:
                return False, f"Not a web address: {text.strip()}"
            if url not in urls:
                urls.append(url)
        self._repository.set_links(key, urls)
        self.profilesChanged.emit()
        return True, ""

    # ------------------------------------------------------------------ image

    def set_image(self, key: str, source_path: str | Path) -> tuple[bool, str]:
        """Copy ``source_path`` as the image of ``key``; return ``(ok, message)``.

        ``message`` is a warning when the change was made but the previous copy could not
        be sent to the Recycle Bin. The source is only read.
        """
        source = Path(source_path)
        extension = source.suffix.lower()
        if extension not in IMAGE_EXTENSIONS:
            return False, "Choose a PNG, JPEG or WebP image."
        if not source.is_file():
            return False, "The chosen image file does not exist."
        size = source.stat().st_size
        if size == 0 or size > MAX_IMAGE_BYTES:
            return False, "Choose an image of at most 10 MB."
        self._image_dir.mkdir(parents=True, exist_ok=True)
        name = f"{uuid4().hex}{IMAGE_EXTENSIONS[extension]}"
        destination = self._image_dir / name
        try:
            # A new name: the copy never overwrites an existing file.
            shutil.copyfile(source, destination)
        except OSError as error:
            return False, f"The image could not be copied: {error}"
        previous = self._repository.profile(key)
        self._repository.set_image(key, name)
        self.profilesChanged.emit()
        warning = self._recycle_previous(previous.image_file if previous else "", name)
        return True, warning

    def remove_image(self, key: str) -> tuple[bool, str]:
        """Remove the image of ``key``; the copy goes to the Recycle Bin."""
        previous = self._repository.profile(key)
        if previous is None or not previous.image_file:
            return True, ""
        self._repository.set_image(key, "")
        self.profilesChanged.emit()
        return True, self._recycle_previous(previous.image_file, "")

    def _recycle_previous(self, previous: str, current: str) -> str:
        """Send the copy ``previous`` to the Recycle Bin; return a warning when that fails."""
        if not previous or previous == current or Path(previous).name != previous:
            return ""
        path = self._image_dir / previous
        if not path.is_file():
            return ""
        try:
            self._trash.recycle(path)
        except (OSError, TrashServiceError) as error:
            _LOGGER.warning("The previous artist image was kept: %s", error)
            return f"The previous image was kept because the Recycle Bin is unavailable: {error}"
        return ""

    # ------------------------------------------------------------------ rename and undo

    def move(self, old_key: str, new_key: str) -> None:
        """Move the profile of a renamed or merged artist to its new key."""
        if old_key == new_key:
            return
        self._repository.move(old_key, new_key)
        self.profilesChanged.emit()

    def snapshot(self, keys: list[str] | tuple[str, ...]) -> ArtistProfileSnapshot:
        return self._repository.snapshot(keys)

    def restore(self, snapshot: ArtistProfileSnapshot) -> None:
        self._repository.restore(snapshot)
        self.profilesChanged.emit()
