"""Rename of an artist inside the credits that name it (plan 139.2).

A rename rewrites only the part of a credit that names the artist: ``A, B`` renamed ``B`` to
``C`` gives ``A, C``, and ``A feat. B`` gives ``A feat. C``. The credit is cut with the same
rules as the artist index (``split_credit_parts``), so a name is renamed exactly where the
index sees it as an artist. Separators, the other names and the spacing around them stay
byte for byte.
"""

from __future__ import annotations

import unicodedata

from mtee.domain.artist_index import CreditRules, split_credit_parts
from mtee.domain.artists import clean_name, normalize_key

__all__ = ["rename_in_credit"]

# A name is a whole name only when it is bounded by the ends of the credit or by a separator
# or a space. ``Ana`` inside ``Banana`` is not bounded, so it is never renamed.
_BOUNDARIES = frozenset(" ,&.")


def _collapse(text: str) -> tuple[str, list[int]]:
    """Return ``text`` with its spaces collapsed and trimmed, and where each character was.

    The collapsed text is the one ``clean_name`` gives; the positions map every character of
    it back to its index in ``text``, so a span can be replaced in the original.
    """
    characters: list[str] = []
    positions: list[int] = []
    pending_space: int | None = None
    for index, character in enumerate(text):
        if character.isspace():
            if characters and pending_space is None:
                pending_space = index
            continue
        if pending_space is not None:
            characters.append(" ")
            positions.append(pending_space)
            pending_space = None
        characters.append(character)
        positions.append(index)
    return "".join(characters), positions


def _find_name(collapsed: str, name: str, start: int) -> tuple[int, int] | None:
    """Return the span of the first bounded occurrence of ``name`` at or after ``start``."""
    index = start
    while True:
        index = collapsed.find(name, index)
        if index < 0:
            return None
        end = index + len(name)
        before_ok = index == 0 or collapsed[index - 1] in _BOUNDARIES
        after_ok = end == len(collapsed) or collapsed[end] in _BOUNDARIES
        if before_ok and after_ok:
            return index, end
        index += 1


def rename_in_credit(text: str, old_key: str, new_name: str, rules: CreditRules) -> str:
    """Return ``text`` with the artist ``old_key`` renamed to ``new_name``.

    ``old_key`` is compared with ``normalize_key`` (case and spacing are not significant).
    Each part of the credit whose key is ``old_key`` is replaced by ``new_name``; a credit kept
    whole by the rules is replaced whole, keeping its outer spaces. Text that does not name
    the artist is returned unchanged, as the same object.
    """
    new_text = clean_name(new_name)
    key = normalize_key(old_key)
    if not key or not new_text:
        return text
    # Work on the composed form, as the index does; positions then map back to ``source``.
    source = unicodedata.normalize("NFC", text)
    collapsed, positions = _collapse(source)
    if not collapsed:
        return text
    parts = split_credit_parts(
        collapsed,
        solo=rules.solo,
        one_names=rules.one_names,
        split_keys=rules.split_keys,
    )
    spans: list[tuple[int, int]] = []
    cursor = 0
    for part in parts:
        if normalize_key(part.name) != key:
            continue
        found = _find_name(collapsed, part.name, cursor)
        if found is None:
            continue
        start, end = found
        cursor = end
        spans.append((positions[start], positions[end - 1] + 1))
    if not spans:
        return text
    pieces: list[str] = []
    last = 0
    for start, end in spans:
        pieces.append(source[last:start])
        pieces.append(new_text)
        last = end
    pieces.append(source[last:])
    return "".join(pieces)
