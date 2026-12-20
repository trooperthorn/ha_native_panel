"""The E16 markdown tokenizer (GUI-DESIGN.md M3.6): block table, hostile input, bounds."""

import pytest

from hapanel.engine import markdown as md
from hapanel.engine.markdown import MAX_SOURCE_CHARS, MarkdownDoc, MdBlock, MdWord, tokenize

BULLET = "\u2022"
ALLOWED = (
    "h1",
    "h2",
    "h3",
    "p",
    "center",
    "br",
    "b",
    "strong",
    "i",
    "em",
    "ul",
    "ol",
    "li",
    "code",
)


def shape(doc: MarkdownDoc) -> list[tuple[str, str, int, str, str]]:
    """(kind, align, depth, marker, words joined) per block; a break shows as a pipe."""
    return [
        (
            b.kind,
            b.align,
            b.depth,
            b.marker,
            "".join("|" if w.text == "\n" else w.text for w in b.words),
        )
        for b in doc.blocks
    ]


def styled(block: MdBlock) -> list[str]:
    """Each word's text with b, i or c flags: `hi/b`."""
    out = []
    for w in block.words:
        flags = ("b" if w.bold else "") + ("i" if w.italic else "") + ("c" if w.code else "")
        out.append(w.text.strip(" ") + (f"/{flags}" if flags else ""))
    return out


def text_of(doc: MarkdownDoc) -> str:
    return "".join(w.text for b in doc.blocks for w in b.words)


def words_of(doc: MarkdownDoc) -> list[MdWord]:
    return [w for b in doc.blocks for w in b.words]


def p(text: str, align: str = "left") -> tuple[str, str, int, str, str]:
    return ("p", align, 0, "", text)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", []),
        ("   \n\n  ", []),
        ("hello world", [p("hello world")]),
        ("a\n\nb", [p("a"), p("b")]),
        ("a\nb", [p("a|b")]),
        ("a<br>b", [p("a|b")]),
        ("a<br/>b<br />c<BR>d", [p("a|b|c|d")]),
        ("<br>a<br>", [p("a")]),
        ("# One", [("h1", "left", 0, "", "One")]),
        ("## Two ##", [("h2", "left", 0, "", "Two")]),
        ("### Three", [("h3", "left", 0, "", "Three")]),
        ("#### Four", [p("#### Four")]),
        ("#NoSpace", [p("#NoSpace")]),
        ("Title\n=====", [p("Title|=====")]),
        ("> quote", [p("> quote")]),
        ("| a | b |\n|---|---|", [p("| a | b |||---|---|")]),
        ("- a\n- b", [("li", "left", 0, BULLET, "a"), ("li", "left", 0, BULLET, "b")]),
        ("* a\n+ b", [("li", "left", 0, BULLET, "a"), ("li", "left", 0, BULLET, "b")]),
        ("1. a\n2. b", [("li", "left", 0, "1.", "a"), ("li", "left", 0, "2.", "b")]),
        (
            "- a\n  - b\n    - c\n- d",
            [
                ("li", "left", 0, BULLET, "a"),
                ("li", "left", 1, BULLET, "b"),
                ("li", "left", 2, BULLET, "c"),
                ("li", "left", 0, BULLET, "d"),
            ],
        ),
        ("- a\n  more", [("li", "left", 0, BULLET, "a|more")]),
        ("**bold** text", [p("bold text")]),
        ("*it*", [p("it")]),
        (
            "```\ncode here\n\n  indented\n```\nafter",
            [
                ("code", "left", 0, "", "code here"),
                ("code", "left", 0, "", " "),
                ("code", "left", 0, "", "  indented"),
                p("after"),
            ],
        ),
        ("~~~\n# not a heading\n~~~", [("code", "left", 0, "", "# not a heading")]),
        ("```\nunclosed", [("code", "left", 0, "", "unclosed")]),
        ("<center>hi</center>", [p("hi", "center")]),
        ("<h2>T</h2>after", [("h2", "left", 0, "", "T"), p("after")]),
        (
            "<ul><li>a</li><li>b</li></ul>",
            [("li", "left", 0, BULLET, "a"), ("li", "left", 0, BULLET, "b")],
        ),
        (
            "<ol><li>a</li><li>b<ul><li>c</li></ul></li></ol>",
            [
                ("li", "left", 0, "1.", "a"),
                ("li", "left", 0, "2.", "b"),
                ("li", "left", 1, BULLET, "c"),
            ],
        ),
        ("<p>a</p><p>b</p>", [p("a"), p("b")]),
        ("\\*not\\* \\# \\\\ \\a", [p("*not* # \\ \\a")]),
        ("&amp; &lt; &gt; &quot; &#39; &#x41; &#65;", [p("& < > \" ' A A")]),
        ("a&nbsp;b", [p("a\xa0b")]),
        (
            "&copy; &bogus; &#0; &#xD800; &#x110000; &#10; &",
            [p("&copy; &bogus; &#0; &#xD800; &#x110000; &#10; &")],
        ),
        ("&lt;b&gt;x&lt;/b&gt;", [p("<b>x</b>")]),
    ],
)
def test_block_table(source: str, expected: list[tuple[str, str, int, str, str]]) -> None:
    assert shape(tokenize(source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("**b** *i* `c`", ["b/b", "i/i", "c/c"]),
        ("__b__ _i_", ["b/b", "i/i"]),
        (
            "<b>b</b> <strong>s</strong> <i>i</i> <em>e</em> <code>c</code>",
            ["b/b", "s/b", "i/i", "e/i", "c/c"],
        ),
        ("***bi***", ["bi/bi"]),
        ("**unclosed", ["**unclosed"]),
        ("*unclosed", ["*unclosed"]),
        ("**unclosed*", ["**unclosed*"]),
        ("a ** b", ["a", "**", "b"]),
        ("snake_case_name", ["snake_case_name"]),
        ("2 * 3 * 4", ["2", "*", "3", "*", "4"]),
        ("*a _b* c_", ["a/i", "b/i", "c/i"]),
        ("*a _b_ c*", ["a/i", "b/i", "c/i"]),
        ("**a *b* c**", ["a/b", "b/bi", "c/b"]),
        ("`a b`", ["a/c", "b/c"]),
        ("``a ` b``", ["a/c", "`/c", "b/c"]),
        ("`unclosed", ["`unclosed"]),
        ("`**not bold**`", ["**not/c", "bold**/c"]),
        ("<b>x", ["x/b"]),
        ("<b><i>x</b>y", ["x/bi", "y"]),
        ("</b>x", ["</b>x"]),
        ("<B>Up</B>", ["Up/b"]),
    ],
)
def test_inline_styles(source: str, expected: list[str]) -> None:
    doc = tokenize(source)
    assert len(doc.blocks) == 1
    assert styled(doc.blocks[0]) == expected


def test_each_word_keeps_one_trailing_space() -> None:
    doc = tokenize("one   two  three")
    assert [w.text for w in words_of(doc)] == ["one ", "two ", "three"]
    doc = tokenize("**a** b")
    assert [w.text for w in words_of(doc)] == ["a ", "b"]


def test_blocks_are_frozen_hashable_data() -> None:
    doc = tokenize("# a\n- b")
    assert isinstance(doc.blocks, tuple)
    assert hash(doc) == hash(tokenize("# a\n- b"))
    with pytest.raises(AttributeError):
        doc.truncated = True  # type: ignore[misc]


HOSTILE_LITERALS = [
    "<img src=x onerror=alert(1)>",
    '<a href="http://evil.example/x">link</a>',
    "[x](javascript:alert(1))",
    "![a](http://evil.example/p.png)",
    "<http://evil.example/auto>",
    "<b onclick=alert(1)>bold</b>",
    "<script>alert(1)</script>",
    "<style>*{display:none}</style>",
    "<svg onload=alert(1)></svg>",
    "<iframe src=//evil.example></iframe>",
    "<ha-icon icon=mdi:home></ha-icon>",
    "{{ raw }}",
    "<p align=center>x</p>",
    "</b>",
    "</center>",
    "<br x>",
    "</br>",
    "<b >x</b>",
    "< b>x",
    "<h4>x</h4>",
]


@pytest.mark.parametrize("source", HOSTILE_LITERALS)
def test_hostile_text_shows_literally(source: str) -> None:
    doc = tokenize(source)
    shown = text_of(doc).replace(" ", "")
    assert shown == source.replace(" ", "")
    assert all(not w.bold and not w.italic and not w.code for w in words_of(doc))
    assert {b.kind for b in doc.blocks} == {"p"}
    assert not doc.truncated


def test_hostile_inside_allowed_markup_stays_literal() -> None:
    doc = tokenize("<b><img src=x onerror=1></b> and <i>[a](javascript:x)</i>")
    assert text_of(doc) == "<img src=x onerror=1> and [a](javascript:x)"
    assert [w.bold for w in words_of(doc)][:2] == [True, True]


def test_hostile_entities_never_make_tags_or_controls() -> None:
    doc = tokenize("&lt;script&gt; &#60;b&#62; &#x202E; &#0; &#127; &#x85; &#xFFFFFFFF;")
    text = text_of(doc)
    assert "<script> <b>" in text
    assert "\u202e" not in text
    assert "&#x202E;" in text
    assert not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text if c != "\n")


def test_control_and_bidi_characters_are_cleaned() -> None:
    doc = tokenize("a\x00b\x01c\x7fd\x85e\u2028f\u202eg\u2066h\u2069i\u200ej\ud800k\r\nl\rm")
    assert shape(doc) == [p("a b c d e fghij k|l|m")]
    doc = tokenize("tab\there")
    assert shape(doc) == [p("tab here")]


def test_crlf_is_one_break() -> None:
    assert shape(tokenize("a\r\nb\r\n\r\nc")) == [p("a|b"), p("c")]


def test_nul_bytes_only_become_spaces() -> None:
    doc = tokenize("\x00" * 50 + "x" + "\x00" * 50)
    assert shape(doc) == [p("x")]


def _check_bounds(doc: MarkdownDoc) -> None:
    assert len(doc.blocks) <= md.MAX_BLOCKS
    assert len(words_of(doc)) <= md.MAX_WORDS
    for b in doc.blocks:
        assert b.kind in {"h1", "h2", "h3", "p", "li", "code"}
        assert b.align in {"left", "center"}
        assert 0 <= b.depth <= md.MAX_LIST_DEPTH
        assert b.words
        for w in b.words:
            assert len(w.text) <= md.MAX_WORD_CHARS


def test_deep_html_nesting_is_bounded() -> None:
    doc = tokenize("<b>" * 1000 + "x" + "</b>" * 1000)
    _check_bounds(doc)
    # Only MAX_TAG_NESTING opens were taken as tags; the rest are literal text.
    assert text_of(doc).count("<b>") == 1000 - md.MAX_TAG_NESTING
    assert doc.blocks[0].words[0].bold
    doc = tokenize("<div>" * 1000 + "<center>" * 1000 + "x")
    _check_bounds(doc)


def test_huge_source_is_cut_and_marked() -> None:
    doc = tokenize("word " * 20000)
    assert doc.truncated
    _check_bounds(doc)
    doc = tokenize("x" * 100_000)
    assert doc.truncated
    _check_bounds(doc)
    assert len(text_of(doc)) <= md.MAX_SOURCE_CHARS
    assert not tokenize("x" * md.MAX_SOURCE_CHARS).truncated


def test_deep_list_is_capped() -> None:
    source = "".join(" " * k + "- item\n" for k in range(500))
    doc = tokenize(source)
    _check_bounds(doc)
    assert doc.truncated
    assert max(b.depth for b in doc.blocks) == md.MAX_LIST_DEPTH
    shallow = tokenize("".join(" " * (2 * k) + "- i\n" for k in range(12)))
    assert [b.depth for b in shallow.blocks][:6] == [0, 1, 2, 3, 4, 4]


def test_long_word_is_split() -> None:
    doc = tokenize("y" * 10_000)
    _check_bounds(doc)
    assert all(len(w.text) <= md.MAX_WORD_CHARS for w in words_of(doc))
    assert text_of(doc) == "y" * 8192
    assert doc.truncated
    doc = tokenize("y" * 600 + " z")
    assert "".join(w.text for w in words_of(doc)) == "y" * 600 + " z"
    assert len(words_of(doc)) >= 3
    doc = tokenize("`" + "c" * 700 + "`")
    assert all(w.code and len(w.text) <= md.MAX_WORD_CHARS for w in words_of(doc))


def test_word_and_block_budgets_set_truncated() -> None:
    doc = tokenize("a " * 3000)
    assert doc.truncated
    assert len(words_of(doc)) == md.MAX_WORDS
    doc = tokenize("w " * 2500)
    assert len(words_of(doc)) == md.MAX_WORDS
    assert doc.truncated
    doc = tokenize("\n\n".join(["p"] * 500))
    assert len(doc.blocks) == md.MAX_BLOCKS
    assert doc.truncated
    doc = tokenize("```\n" + "x\n" * 1000 + "```")
    assert len(doc.blocks) == md.MAX_BLOCKS
    assert doc.truncated
    doc = tokenize("<br>" * 3000 + "a")
    _check_bounds(doc)


def test_tabs_count_against_the_source_cap() -> None:
    doc = tokenize("\t" * 5000 + "x")
    assert doc.truncated
    assert len(text_of(doc)) <= md.MAX_SOURCE_CHARS


def test_code_line_cut_by_indent_sets_truncated() -> None:
    doc = tokenize("```\n" + " " * 16 + "z" * 250 + "\n```")
    assert doc.truncated
    _check_bounds(doc)
    assert not tokenize("```\n  ab\n```").truncated


def test_source_has_no_non_ascii() -> None:
    assert md.__file__ is not None
    with open(md.__file__, "rb") as fh:
        fh.read().decode("ascii")


def test_short_inputs_are_not_truncated() -> None:
    assert not tokenize("# a\n\nb\n- c").truncated


@pytest.mark.parametrize(
    "source",
    [
        "<b>a</b> <strong>b</strong> <i>c</i> <em>d</em> <code>e</code>",
        "<h1>a</h1><h2>b</h2><h3>c</h3><p>d</p><center>e</center>",
        "<ul><li>a</li></ul><ol><li>b</li></ol>a<br>b<br/>c<br />d",
        "# t\n**x** `y`",
    ],
)
def test_consumed_tags_never_appear_in_the_words(source: str) -> None:
    text = text_of(tokenize(source))
    for name in ALLOWED:
        assert f"<{name}" not in text.lower()
        assert f"</{name}" not in text.lower()


def test_no_pathological_blowup() -> None:
    for source in (
        "*" * 8000,
        "_ " * 4000,
        "`" * 8000,
        "**a " * 2000,
        "<" * 8000,
        "&" * 8000,
        "\\" * 8000,
        "- " * 4000,
        "# " * 4000,
        "[" * 8000,
        "<b>*" * 2000,
    ):
        _check_bounds(tokenize(source))


def test_huge_input_is_cut_before_it_is_cleaned() -> None:
    # Cleaning works on a bounded prefix, so a huge template costs no more than a big one.
    doc = tokenize("a\r\n" * 5_000_000)
    assert doc.truncated is True
    assert sum(len(w.text) for b in doc.blocks for w in b.words) <= MAX_SOURCE_CHARS
