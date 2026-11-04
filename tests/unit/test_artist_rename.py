"""Rename of an artist inside the credits that name it (plan 139.2)."""

from __future__ import annotations

import pytest

from mtee.domain.artist_index import CreditRules
from mtee.domain.artist_rename import rename_in_credit

NO_RULES = CreditRules()


def _rename(text: str, old: str, new: str, rules: CreditRules = NO_RULES) -> str:
    return rename_in_credit(text, old, new, rules)


def test_comma_separated_second_artist_is_renamed() -> None:
    assert _rename("A, B", "b", "C") == "A, C"


def test_feat_and_ft_names_are_renamed() -> None:
    assert _rename("A feat. B", "b", "C") == "A feat. C"
    assert _rename("A ft B", "b", "C") == "A ft C"


def test_ampersand_is_split_when_one_side_is_solo() -> None:
    rules = CreditRules(solo=frozenset({"a"}))
    assert _rename("A & B", "b", "C", rules) == "A & C"


def test_ampersand_kept_together_is_renamed_whole() -> None:
    assert _rename("A & B", "a & b", "C") == "C"
    # Not cut, so "A" is not an artist of its own here: the credit stays as it is.
    assert _rename("A & B", "a", "C") == "A & B"


def test_one_artist_override_keeps_the_credit_whole() -> None:
    rules = CreditRules(solo=frozenset({"chase", "status"}), one_names=("Chase & Status",))
    assert _rename("Chase & Status", "chase & status", "Rudimental", rules) == "Rudimental"


def test_case_only_rename_changes_the_spelling() -> None:
    assert _rename("deadmau5", "deadmau5", "Deadmau5") == "Deadmau5"
    assert _rename("Hedex, deadmau5", "deadmau5", "Deadmau5") == "Hedex, Deadmau5"


def test_name_inside_another_word_is_not_renamed() -> None:
    assert _rename("Banana, Ana", "ana", "Zoe") == "Banana, Zoe"
    assert _rename("Banana", "ana", "Zoe") == "Banana"


def test_same_name_twice_is_renamed_twice() -> None:
    assert _rename("B, A feat. B", "b", "C") == "C, A feat. C"


def test_text_without_the_artist_is_returned_unchanged() -> None:
    text = "Hedex,  Bou"
    assert _rename(text, "nikita", "Zoe") is text


def test_separators_and_other_names_stay_byte_for_byte() -> None:
    assert _rename("  A ,\tB  ", "b", "C") == "  A ,\tC  "
    rules = CreditRules(solo=frozenset({"b"}))
    assert _rename("A  &   B", "b", "C", rules) == "A  &   C"


def test_spaces_inside_the_renamed_name_are_one_span() -> None:
    assert _rename("A, Sub  Focus", "sub focus", "Zed") == "A, Zed"


def test_empty_inputs_change_nothing() -> None:
    assert _rename("A, B", "b", "   ") == "A, B"
    assert _rename("", "b", "C") == ""


@pytest.mark.parametrize(
    ("text", "old", "new", "expected"),
    [
        ("A, B", "a", "Z", "Z, B"),
        ("A feat. B feat. A", "a", "Z", "Z feat. B feat. Z"),
    ],
)
def test_each_occurrence_of_the_artist_is_renamed(
    text: str, old: str, new: str, expected: str
) -> None:
    assert _rename(text, old, new) == expected
