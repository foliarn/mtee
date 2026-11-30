"""The ``ProfileSection`` contribution (remote plan 143 G) is checked before the core draws it."""

from __future__ import annotations

from pathlib import Path

import pytest

from mtee.plugins.api import ProfileSection
from mtee.plugins.contributions import check_contributions


def _page(folder: Path, name: str = "section.qml") -> Path:
    path = folder / name
    path.write_text("import QtQuick\n", encoding="utf-8")
    return path


def test_a_valid_profile_section_passes(tmp_path: Path) -> None:
    check_contributions("probe", [ProfileSection("account", "Probe account", _page(tmp_path))])


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda folder: [ProfileSection("Account", "Probe", _page(folder))], "snake_case"),
        (lambda folder: [ProfileSection("account", "  ", _page(folder))], "has no title"),
        (
            lambda folder: [ProfileSection("account", "Probe", folder / "missing.qml")],
            "does not exist",
        ),
        (
            lambda folder: [
                ProfileSection("account", "One", _page(folder, "a.qml")),
                ProfileSection("other", "Two", _page(folder, "b.qml")),
            ],
            "at most one profile section",
        ),
    ],
)
def test_a_broken_profile_section_is_refused_with_a_reason(
    tmp_path: Path, make: object, reason: str
) -> None:
    assert callable(make)
    with pytest.raises(ValueError, match=reason):
        check_contributions("probe", make(tmp_path))  # type: ignore[operator]
