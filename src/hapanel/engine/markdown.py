"""Markdown tokenizer (GUI-DESIGN.md E16, PLAN.md 5.8, C16): text in, blocks of plain word runs out.

Pure and standard-library only. `tokenize(text)` is one forward scan: a line pass finds the
blocks (ATX headings `#` to `###`, blank-line paragraphs, `-`, `*`, `+` and `N.` lists nested by
indentation, fenced code) and an inline pass walks each block once. No regular expression
backtracks; the only look-ahead is the check that an emphasis delimiter has a closer later in
the block, computed once per block and delimiter, so the work stays linear.

The result is data, never markup. Nothing here builds HTML or QML, and nothing is parsed by a
rich-text engine. Only the C16 tags are consumed: `h1` to `h3`, `p`, `center`, `br`, `b`,
`strong`, `i`, `em`, `ul`, `ol`, `li` and `code`, written exactly as `<name>`, `</name>`, or
`<br>`, `<br/>`, `<br />`, with no attributes. A tag with an attribute, an unknown tag, an
unmatched closing tag, `img`, `a`, `script`, `style`, `svg`, `iframe` and `ha-icon` stay as
literal word text. So do links, images, autolinks, blockquotes, tables, setext headings,
`####` headings and every entity outside the short list below.

Words: the text of a block is split at spaces; each `MdWord` keeps one trailing space so the QML
`Flow` can lay the words out and wrap between them. A line break (a newline in the source, since
the frontend runs markdown-it with `breaks: true`, or `<br>`) is the word `"\\n"` with no
styling; leading and trailing breaks of a block are dropped. A word including its trailing space
is at most `MAX_WORD_CHARS` characters; longer runs are split.

Cleaning happens before the scan: CRLF and CR become LF, tabs become four spaces, other control
characters (and the line and paragraph separators and lone surrogates) become spaces, and the
bidi override, embedding and isolate characters are removed.

Entities decoded: `&amp;` `&lt;` `&gt;` `&quot;` `&#39;` `&nbsp;` and numeric references (decimal
or hex) outside the control, surrogate, separator and bidi ranges. A decoded character is plain
text and is never scanned again, so `&lt;b&gt;` stays the literal text `<b>`.

Design note (default, open to change): this is a pure-Python tokenizer instead of
`python3-markdown-it`; the allowlist is small enough that the dependency would only add a parser
whose output has to be filtered again.
"""

from dataclasses import dataclass

MAX_SOURCE_CHARS = 8192  # default, open to change: the excess is cut and `truncated` is set
MAX_BLOCKS = 200  # default, open to change
MAX_WORDS = 2000  # default, open to change; a line break counts as a word
MAX_WORD_CHARS = 256  # default, open to change: a word with its trailing space; longer runs split
MAX_TAG_NESTING = 16  # default, open to change: open allowlisted tags at once; deeper stay literal
MAX_LIST_DEPTH = 4  # default, open to change: deepest list indent level (0 to this value)

_MAX_CODE_INDENT = 16
_MAX_ENTITY_CHARS = 10
_RUN = MAX_WORD_CHARS - 1  # longest visible run: the trailing space still fits
_BULLET = "\u2022"
_BREAK = "\n"
_PUNCT = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_HEADINGS = frozenset({"h1", "h2", "h3"})
_STRUCTURAL = frozenset({"h1", "h2", "h3", "p", "center", "ul", "ol", "li"})
_INLINE_TAGS = {"b": "bold", "strong": "bold", "i": "italic", "em": "italic", "code": "code"}
_ALLOWED_TAGS = _STRUCTURAL | frozenset(_INLINE_TAGS) | {"br"}
_NAMED_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "nbsp": "\xa0"}
_BIDI = [0x061C, 0x200E, 0x200F] + list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A))
_CLEAN: dict[int, str | None] = {cp: " " for cp in range(32) if cp != 10}
_CLEAN.update({cp: " " for cp in range(127, 160)})
_CLEAN.update({cp: " " for cp in range(0xD800, 0xE000)})
_CLEAN.update({0x2028: " ", 0x2029: " "})
_CLEAN.update({cp: None for cp in _BIDI})
_BAD_REFERENCES = frozenset(_CLEAN) | {10}
_HEX = frozenset("0123456789abcdefABCDEF")


@dataclass(frozen=True, slots=True)
class MdWord:
    """One run of text in one style, with at most one trailing space; `"\\n"` is a line break."""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False


@dataclass(frozen=True, slots=True)
class MdBlock:
    """kind is h1, h2, h3, p, li or code; align is left or center; depth is 0 to MAX_LIST_DEPTH."""

    kind: str
    align: str
    depth: int
    marker: str
    words: tuple[MdWord, ...]


@dataclass(frozen=True, slots=True)
class MarkdownDoc:
    blocks: tuple[MdBlock, ...]
    truncated: bool = False


class _Tag:
    __slots__ = ("count", "marker", "name")

    def __init__(self, name: str) -> None:
        self.name = name
        self.count = 0  # list items opened so far (ol)
        self.marker = ""  # list marker still to show (li)


class _Open:
    __slots__ = ("align", "depth", "kind", "marker", "words")

    def __init__(self, kind: str, depth: int, marker: str, align: str) -> None:
        self.kind = kind
        self.depth = depth
        self.marker = marker
        self.align = align
        self.words: list[list[object]] = []  # [text, bold, italic, code]


def _atx(line: str) -> tuple[str, str] | None:
    """`# x` to `### x` give (h1..h3, text); `####` and deeper, and `#x`, are not headings."""
    s = line.lstrip(" ")
    if len(line) - len(s) > 3:
        return None
    k = 0
    while k < len(s) and s[k] == "#":
        k += 1
    if k == 0 or k > 3 or (k < len(s) and s[k] != " "):
        return None
    content = s[k:].strip()
    j = len(content)
    while j > 0 and content[j - 1] == "#":
        j -= 1
    if j < len(content) and (j == 0 or content[j - 1] == " "):
        content = content[:j].rstrip()
    return f"h{k}", content


def _list_item(line: str) -> tuple[int, str, str] | None:
    """(indent, marker, text) for `- x`, `* x`, `+ x` and `12. x`; the marker needs a space."""
    s = line.lstrip(" ")
    indent = len(line) - len(s)
    if not s:
        return None
    if s[0] in "-*+" and s[1:2] == " ":
        return indent, _BULLET, s[2:]
    k = 0
    while k < len(s) and k < 10 and "0" <= s[k] <= "9":
        k += 1
    if 0 < k < 10 and s[k : k + 2] == ". ":
        return indent, s[: k + 1], s[k + 2 :]
    return None


def _fence_open(line: str) -> tuple[str, int] | None:
    s = line.lstrip(" ")
    if len(line) - len(s) > 3 or not s or s[0] not in "`~":
        return None
    ch = s[0]
    k = 0
    while k < len(s) and s[k] == ch:
        k += 1
    if k < 3 or (ch == "`" and "`" in s[k:]):
        return None
    return ch, k


def _fence_close(line: str, ch: str, length: int) -> bool:
    s = line.strip(" ")
    return len(line) - len(line.lstrip(" ")) <= 3 and len(s) >= length and s == ch * len(s)


def _entity(s: str, i: int) -> tuple[str, int] | None:
    """Decode the reference at s[i] == '&'; the decoded text and the index after it."""
    semi = s.find(";", i + 1, i + _MAX_ENTITY_CHARS)
    if semi < 0:
        return None
    body = s[i + 1 : semi]
    named = _NAMED_ENTITIES.get(body)
    if named is not None:
        return named, semi + 1
    if body[:1] != "#" or len(body) < 2:
        return None
    digits = body[2:] if body[1] in "xX" else body[1:]
    if not digits or not digits.isascii():
        return None
    if body[1] in "xX":
        if not all(c in _HEX for c in digits):
            return None
        cp = int(digits, 16)
    else:
        if not digits.isdigit():
            return None
        cp = int(digits)
    if cp < 1 or cp > 0x10FFFF or cp in _BAD_REFERENCES:
        return None
    return chr(cp), semi + 1


def _tag_at(s: str, i: int) -> tuple[str, bool, int] | None:
    """(name, closing, index after) for an exact allowlisted tag at s[i] == '<', else None."""
    n = len(s)
    j = i + 1
    closing = j < n and s[j] == "/"
    j += closing
    k = j
    while k < n and k - j < 9 and s[k].isascii() and s[k].isalnum():
        k += 1
    name = s[j:k].lower()
    if name not in _ALLOWED_TAGS:
        return None
    if k < n and s[k] == ">":
        end = k + 1
    elif name == "br" and not closing and s.startswith("/>", k):
        end = k + 2
    elif name == "br" and not closing and s.startswith(" />", k):
        end = k + 3
    else:
        return None
    if name == "br" and closing:
        return None
    return name, closing, end


class _Tokenizer:
    def __init__(self) -> None:
        self.blocks: list[MdBlock] = []
        self.truncated = False
        self._closer_src: str | None = None
        self._closer_last: dict[tuple[str, int], int] = {}
        self.full = False
        self.nwords = 0
        self.cur: _Open | None = None
        self.stack: list[_Tag] = []
        self.counts = {"bold": 0, "italic": 0, "code": 0, "center": 0, "list": 0}
        self.md_kind = "p"
        self.md_depth = 0
        self.md_marker = ""
        self.emph: dict[tuple[str, int], bool] = {
            ("*", 1): False, ("*", 2): False, ("_", 1): False, ("_", 2): False,
        }  # fmt: skip
        self.lit: list[str] = []

    # --- block builder -------------------------------------------------------------------

    def _stop(self) -> None:
        self.truncated = True
        self.full = True

    def _flush_block(self) -> None:
        cur = self.cur
        self.cur = None
        if cur is None:
            return
        words = cur.words
        while words and words[-1][0] == _BREAK:
            words.pop()
        if not words:
            return
        if len(self.blocks) >= MAX_BLOCKS:
            self._stop()
            return
        self.blocks.append(
            MdBlock(
                cur.kind,
                cur.align,
                cur.depth,
                cur.marker,
                tuple(MdWord(str(w[0]), bool(w[1]), bool(w[2]), bool(w[3])) for w in words),
            )
        )

    def _align(self) -> str:
        return "center" if self.counts["center"] else "left"

    def _ensure_open(self) -> _Open:
        if self.cur is not None:
            return self.cur
        kind, depth, marker = self.md_kind, self.md_depth, self.md_marker
        self.md_marker = ""
        if kind == "p":
            for tag in reversed(self.stack):
                if tag.name in _HEADINGS:
                    kind = tag.name
                    break
                if tag.name == "li":
                    kind = "li"
                    depth = min(max(self.counts["list"] - 1, 0), MAX_LIST_DEPTH)
                    marker, tag.marker = tag.marker, ""
                    break
                if tag.name == "p":
                    break
        self.cur = _Open(kind, depth, marker, self._align())
        return self.cur

    def _append_word(self, cur: _Open, text: str, bold: bool, italic: bool, code: bool) -> None:
        if self.nwords >= MAX_WORDS:
            self._stop()
            return
        self.nwords += 1
        cur.words.append([text, bold, italic, code])

    def _add_text(self, text: str, bold: bool, italic: bool, code: bool) -> None:
        n = len(text)
        i = 0
        while i < n and not self.full:
            j = i
            if text[i] == " ":
                while j < n and text[j] == " ":
                    j += 1
                cur = self._ensure_open()
                if cur.words:
                    last = cur.words[-1]
                    last_text = str(last[0])
                    if last_text != _BREAK and not last_text.endswith(" "):
                        if len(last_text) < MAX_WORD_CHARS:
                            last[0] = last_text + " "
                        else:
                            self._append_word(cur, " ", bold, italic, code)
            else:
                while j < n and text[j] != " ":
                    j += 1
                cur = self._ensure_open()
                k = i
                while k < j and not self.full:
                    self._append_word(cur, text[k : min(k + _RUN, j)], bold, italic, code)
                    k += _RUN
            i = j

    def _add_break(self) -> None:
        cur = self._ensure_open()
        if cur.words and cur.words[-1][0] != _BREAK:
            self._append_word(cur, _BREAK, False, False, False)

    def _flush_lit(self) -> None:
        if not self.lit:
            return
        text = "".join(self.lit)
        self.lit.clear()
        c = self.counts
        flags = self.emph
        bold = c["bold"] > 0 or flags[("*", 2)] or flags[("_", 2)]
        italic = c["italic"] > 0 or flags[("*", 1)] or flags[("_", 1)]
        self._add_text(text, bold, italic, c["code"] > 0)

    def _reset_md(self) -> None:
        for key in self.emph:
            self.emph[key] = False
        self.md_kind, self.md_depth, self.md_marker = "p", 0, ""

    # --- tags ----------------------------------------------------------------------------

    def _adjust(self, name: str, delta: int) -> None:
        group = _INLINE_TAGS.get(name)
        if group is not None:
            self.counts[group] += delta
        elif name == "center":
            self.counts["center"] += delta
        elif name in ("ul", "ol"):
            self.counts["list"] += delta

    def _open_tag(self, name: str) -> bool:
        if len(self.stack) >= MAX_TAG_NESTING:
            return False
        self._flush_lit()
        structural = name in _STRUCTURAL
        if structural:
            self._flush_block()
            self._reset_md()
        tag = _Tag(name)
        if name == "li":
            parent = next((t for t in reversed(self.stack) if t.name in ("ul", "ol")), None)
            if parent is not None and parent.name == "ol":
                parent.count += 1
                tag.marker = f"{parent.count}."
            else:
                tag.marker = _BULLET
        self.stack.append(tag)
        self._adjust(name, 1)
        return True

    def _close_tag(self, name: str) -> bool:
        idx = len(self.stack) - 1
        while idx >= 0 and self.stack[idx].name != name:
            idx -= 1
        if idx < 0:
            return False
        self._flush_lit()
        structural = False
        while len(self.stack) > idx:
            tag = self.stack.pop()
            self._adjust(tag.name, -1)
            structural = structural or tag.name in _STRUCTURAL
        if structural:
            self._flush_block()
            self._reset_md()
        return True

    # --- inline --------------------------------------------------------------------------

    def _closer_exists(self, s: str, start: int, ch: str, d: int) -> bool:
        if self._closer_src is not s:
            self._closer_src = s
            self._closer_last = {}
        key = (ch, d)
        last = self._closer_last.get(key)
        if last is None:
            # One pass per (block, delimiter): the last position that can close.
            delim = ch * d
            last = -1
            k = s.find(delim)
            while k != -1:
                if k > 0 and s[k - 1] not in " \n":
                    last = k
                k = s.find(delim, k + 1)
            self._closer_last[key] = last
        return last >= start

    def _emphasis(self, s: str, i: int) -> int:
        ch = s[i]
        n = len(s)
        j = i
        while j < n and s[j] == ch:
            j += 1
        rem = j - i
        before = s[i - 1] if i > 0 else " "
        first = True
        while rem > 0:
            d = 2 if rem >= 2 else 1
            key = (ch, d)
            prev = before if first else ch
            nxt = s[j] if rem == d and j < n else (ch if rem > d else " ")
            if self.emph[key]:
                ok = prev not in " \n" and not (ch == "_" and nxt.isalnum())
                if ok:
                    self._flush_lit()
                    self.emph[key] = False
            else:
                ok = (
                    nxt not in " \n"
                    and not (ch == "_" and prev.isalnum())
                    and self._closer_exists(s, j, ch, d)
                )
                if ok:
                    self._flush_lit()
                    self.emph[key] = True
            if not ok:
                self.lit.append(ch * rem)
                break
            rem -= d
            first = False
        return j

    def _code_span(self, s: str, i: int) -> int:
        n = len(s)
        j = i
        while j < n and s[j] == "`":
            j += 1
        run = j - i
        delim = "`" * run
        pos = j
        k = s.find(delim, pos)
        while k != -1:
            m = k
            while m < n and s[m] == "`":
                m += 1
            if m - k == run:
                self._flush_lit()
                content = s[j:k].replace("\n", " ").strip(" ")
                c = self.counts
                self._add_text(
                    content,
                    c["bold"] > 0 or self.emph[("*", 2)] or self.emph[("_", 2)],
                    c["italic"] > 0 or self.emph[("*", 1)] or self.emph[("_", 1)],
                    True,
                )
                return m
            k = s.find(delim, m)
        self.lit.append(delim)
        return j

    def _inline(self, s: str, kind: str, depth: int, marker: str) -> None:
        self.md_kind, self.md_depth, self.md_marker = kind, depth, marker
        n = len(s)
        i = 0
        while i < n and not self.full:
            c = s[i]
            if c == "\n":
                self._flush_lit()
                self._add_break()
                i += 1
            elif c == "\\" and i + 1 < n and s[i + 1] in _PUNCT:
                self.lit.append(s[i + 1])
                i += 2
            elif c == "&":
                decoded = _entity(s, i)
                if decoded is None:
                    self.lit.append(c)
                    i += 1
                else:
                    self.lit.append(decoded[0])
                    i = decoded[1]
            elif c == "`":
                i = self._code_span(s, i)
            elif c == "<":
                i = self._tag(s, i)
            elif c in "*_":
                i = self._emphasis(s, i)
            else:
                self.lit.append(c)
                i += 1
        self._flush_lit()
        self._flush_block()
        self._reset_md()

    def _tag(self, s: str, i: int) -> int:
        found = _tag_at(s, i)
        if found is not None:
            name, closing, end = found
            if name == "br":
                self._flush_lit()
                self._add_break()
                return end
            if closing and self._close_tag(name):
                return end
            if not closing and self._open_tag(name):
                return end
        self.lit.append("<")
        return i + 1

    # --- lines ---------------------------------------------------------------------------

    def _code_line(self, line: str) -> None:
        self._flush_block()
        cur = _Open("code", 0, "", self._align())
        self.cur = cur
        stripped = line.lstrip(" ")
        indent = min(len(line) - len(stripped), _MAX_CODE_INDENT)
        self._add_text(stripped, False, False, True)
        if cur.words:
            cur.words[0][0] = " " * indent + str(cur.words[0][0])
            first = cur.words[0]
            if len(str(first[0])) > MAX_WORD_CHARS:
                first[0] = str(first[0])[:MAX_WORD_CHARS]
                self.truncated = True
        else:
            self._append_word(cur, " ", False, False, True)
        self._flush_block()

    def run(self, text: str) -> MarkdownDoc:
        # Clean only a bounded prefix, so a huge template costs no more memory than a big one.
        if len(text) > 2 * MAX_SOURCE_CHARS:
            text = text[: 2 * MAX_SOURCE_CHARS]
            self.truncated = True
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        text = text.translate(_CLEAN)
        if len(text) > MAX_SOURCE_CHARS:
            text = text[:MAX_SOURCE_CHARS]
            self.truncated = True
        fence: tuple[str, int] | None = None
        tb: tuple[str, int, str, list[str]] | None = None
        indents: list[int] = []

        def end_text() -> None:
            nonlocal tb
            if tb is not None:
                kind, depth, marker, lines = tb
                tb = None
                self._inline("\n".join(lines), kind, depth, marker)

        for line in text.split("\n"):
            if self.full:
                break
            if fence is not None:
                if _fence_close(line, *fence):
                    fence = None
                else:
                    self._code_line(line)
                continue
            if not line.strip(" "):
                end_text()
                continue
            opened = _fence_open(line)
            if opened is not None:
                end_text()
                fence = opened
                continue
            heading = _atx(line)
            if heading is not None:
                end_text()
                indents.clear()
                self._inline(heading[1], heading[0], 0, "")
                continue
            item = _list_item(line)
            if item is not None:
                end_text()
                indent, marker, content = item
                while indents and indent < indents[-1]:
                    indents.pop()
                if (not indents or indent > indents[-1]) and len(indents) <= MAX_LIST_DEPTH:
                    indents.append(indent)
                depth = min(len(indents) - 1, MAX_LIST_DEPTH)
                tb = ("li", depth, marker, [content.strip(" ")])
                continue
            stripped = line.strip(" ")
            if tb is not None and (tb[0] == "p" or line.startswith(" ")):
                tb[3].append(stripped)
            else:
                end_text()
                indents.clear()
                tb = ("p", 0, "", [stripped])
        end_text()
        self._flush_block()
        return MarkdownDoc(tuple(self.blocks), self.truncated)


def tokenize(text: str) -> MarkdownDoc:
    """Blocks of plain word runs for `text`; see the module docstring for what is recognised."""
    return _Tokenizer().run(text)
