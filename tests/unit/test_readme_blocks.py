"""The README blocks of the plugin page (plan 138, feedback round 1): kinds, nesting, text."""

from __future__ import annotations

from mtee.models.readme_blocks import readme_blocks


def test_headings_keep_their_level_and_text() -> None:
    blocks = readme_blocks("# Top\n\n## Second\n\n### Third\n")
    assert [(b["kind"], b["level"], b["text"]) for b in blocks] == [
        ("heading", 1, "Top"),
        ("heading", 2, "Second"),
        ("heading", 3, "Third"),
    ]


def test_consecutive_lines_form_one_paragraph_joined_with_a_space() -> None:
    blocks = readme_blocks("First line\nsecond line\n\nAnother paragraph.")
    assert [(b["kind"], b["text"]) for b in blocks] == [
        ("paragraph", "First line second line"),
        ("paragraph", "Another paragraph."),
    ]


def test_bullets_get_a_dot_marker_and_nest_by_indentation() -> None:
    blocks = readme_blocks("- one\n  - two\n    - three\n- four\n")
    assert [(b["kind"], b["level"], b["marker"], b["text"]) for b in blocks] == [
        ("bullet", 0, "•", "one"),
        ("bullet", 1, "•", "two"),
        ("bullet", 2, "•", "three"),
        ("bullet", 0, "•", "four"),
    ]


def test_star_and_plus_bullets_are_bullets_too() -> None:
    blocks = readme_blocks("* star\n+ plus\n")
    assert [b["kind"] for b in blocks] == ["bullet", "bullet"]
    assert [b["text"] for b in blocks] == ["star", "plus"]


def test_a_four_space_nesting_is_level_one_not_two() -> None:
    blocks = readme_blocks("- one\n    - two\n")
    assert [b["level"] for b in blocks] == [0, 1]


def test_numbered_items_keep_their_number_as_marker() -> None:
    blocks = readme_blocks("1. first\n2. second\n")
    assert [(b["kind"], b["marker"], b["text"]) for b in blocks] == [
        ("bullet", "1.", "first"),
        ("bullet", "2.", "second"),
    ]


def test_a_wrapped_list_line_continues_its_item() -> None:
    blocks = readme_blocks("- one\n  continued\n- two\n")
    assert [b["text"] for b in blocks] == ["one continued", "two"]


def test_a_fenced_code_block_keeps_its_raw_text_and_lines() -> None:
    blocks = readme_blocks("Before\n\n```python\nx = a < b\n  indented\n```\nAfter")
    assert [b["kind"] for b in blocks] == ["paragraph", "code", "paragraph"]
    assert blocks[1]["text"] == "x = a < b\n  indented"


def test_a_horizontal_rule_is_a_rule_block() -> None:
    blocks = readme_blocks("Above\n\n---\n\nBelow")
    assert [b["kind"] for b in blocks] == ["paragraph", "rule", "paragraph"]


def test_html_comments_and_images_are_left_out() -> None:
    markdown = (
        "<!-- hidden\nsecond line -->\n"
        "![logo](https://example.com/logo.png)\n"
        "Text with ![badge](https://example.com/b.svg) inside.\n"
        "[![Build](https://example.com/b.svg)](https://example.com/build)\n"
    )
    blocks = readme_blocks(markdown)
    assert [(b["kind"], b["text"]) for b in blocks] == [("paragraph", "Text with inside.")]


def test_a_leading_heading_equal_to_the_title_is_dropped() -> None:
    blocks = readme_blocks("# Hello  \n\nDoes things.", title=" hello ")
    assert [b["kind"] for b in blocks] == ["paragraph"]


def test_a_heading_that_differs_from_the_title_is_kept() -> None:
    blocks = readme_blocks("# Usage\n\nText.", title="Hello")
    assert blocks[0] == {"kind": "heading", "level": 1, "marker": "", "text": "Usage"}


def test_only_a_leading_level_one_heading_is_dropped() -> None:
    blocks = readme_blocks("Intro.\n\n# Hello\n", title="Hello")
    assert [b["kind"] for b in blocks] == ["paragraph", "heading"]


def test_angle_brackets_and_ampersands_are_escaped() -> None:
    blocks = readme_blocks("Use a<b> & c > d.")
    assert blocks[0]["text"] == "Use a&lt;b&gt; &amp; c &gt; d."


def test_bold_italic_and_strong_underscores_become_tags() -> None:
    blocks = readme_blocks("**bold** and *it* and __strong__ and _em_ and snake_case_name")
    assert (
        blocks[0]["text"]
        == "<b>bold</b> and <i>it</i> and <b>strong</b> and <i>em</i> and snake_case_name"
    )


def test_inline_code_is_coloured_and_keeps_its_markup_as_text() -> None:
    blocks = readme_blocks("Run `a <b>` now.")
    assert blocks[0]["text"] == 'Run <font color="#E4E4E7">a &lt;b&gt;</font> now.'


def test_an_http_link_becomes_an_anchor() -> None:
    blocks = readme_blocks("See [the docs](https://example.com/docs).")
    assert blocks[0]["text"] == 'See <a href="https://example.com/docs">the docs</a>.'


def test_a_javascript_link_keeps_only_its_label() -> None:
    blocks = readme_blocks("Click [here](javascript:alert(1)) now.")
    assert "<a" not in blocks[0]["text"]
    assert blocks[0]["text"] == "Click here now."


def test_a_relative_link_keeps_only_its_label() -> None:
    blocks = readme_blocks("See [the file](docs/plugins.md).")
    assert blocks[0]["text"] == "See the file."


def test_an_empty_readme_has_no_blocks() -> None:
    assert readme_blocks("") == []
    assert readme_blocks("\n\n  \n") == []
