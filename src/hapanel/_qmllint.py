"""Static lint for the panel's QML, in pure Python, so it runs where there is no Qt.

GUI-DESIGN.md section 8.1: text that comes from Home Assistant must never be
interpreted as markup, and the QML must never load code or pictures from data.
The scan reports file, line and rule, never file text.

Scope: the lint catches mistakes in our own shipped QML. It is not a sandbox and does not
defend against a hostile author; QML changes are also reviewed in pull requests.

Rules: ``text-format`` (a Text, Label, TextEdit or TextArea
without ``textFormat: Text.PlainText``; any ``textFormat`` on TextInput or TextField, which
have no such property and are plain text by type), ``rich-text`` (RichText, StyledText,
MarkdownText), ``loader-source`` (also ``StackView`` and a ``push`` or ``replace`` call with a
non-literal argument), ``image-source`` (a source that is not a literal or a fixed lookup),
``dynamic-source`` (a source assigned from script, ``Object.assign`` and similar),
``network-helper`` (XMLHttpRequest, Qt.openUrlExternally), ``path-svg``, ``vector-image``,
``import`` (not on the allowlist), ``non-ascii`` and ``controls-text``.

The lint allowlists the JavaScript our QML may use and refuses whole constructs the QML does
not need, rather than trying to spot every dangerous form:

* ``binding``: the ``Binding`` type, anywhere.
* ``spread``: the ``...`` operator.
* ``bracket-access``: member access with a bracket (``obj["x"]``, ``obj[k]``, ``arr[0]``);
  array literals are fine; ``?.[`` counts.
* ``dynamic-call``: ``.call(``, ``.apply(`` and ``.bind(``.
* ``eval``: ``eval``, ``Function(`` and ``.constructor``.
* ``template-literal``: backtick strings, whose ``${...}`` would hide code from the scan.
* ``create-qml-object``: ``Qt.createComponent``, ``Qt.createQmlObject``, ``createQmlObject``,
  ``incubateObject``, ``Qt.include``, any use of ``Qt`` other than ``Qt.member``, and any
  ``createObject`` other than the one in ``MainView.qml``: that call must be on a component
  from the card registry (``registry.item.component(...)`` or ``CardRegistry.component(...)``)
  with a second argument that is an object literal whose keys are all the quoted literal
  ``"card"``.

``controls-text``: a non-literal ``text``, ``title`` or ``displayText`` on a Qt Quick Controls
type whose built-in contentItem is a Text at AutoText (Button, RoundButton, CheckBox,
RadioButton, Switch, MenuItem, MenuBarItem, TabButton, the delegates, ComboBox, GroupBox,
Dialog, Page, Popup, Menu, Action, ToolTip), a ComboBox or Tumbler that does not override
``delegate:`` with a Text or ItemDelegate subtree, a non-literal ``placeholderText`` on a
TextField or TextArea (its placeholder is an AutoText Text), a non-literal ``ToolTip.text`` or
``ToolTip.show(...)`` argument. ``text`` is accepted when the type binds ``contentItem:`` (in
binding position) to a block whose own subtree holds a Text (each Text then needs
``textFormat: Text.PlainText`` itself). ``title`` is accepted only when the type binds
``header:`` (Dialog) or ``label:`` (GroupBox) to a Text subtree that sets PlainText; a
contentItem never exempts a title. A literal
string or ``qsTr("literal")`` is always accepted. The tokenizer skips JS regex literals.

A Loader source is a relative or ``qrc:/`` literal or ``Qt.resolvedUrl`` of such a
literal. A Loader ``sourceComponent`` may also be an inline ``Component`` or a lookup
in the ``CardRegistry`` singleton, whose key is only an identifier chain or a literal
(the registry maps card types to fixed components; it never yields a URL).
An image source is such a literal, or an ``image://stills/`` literal, optionally followed by
``+`` and an identifier or member chain (or ``encodeURIComponent`` of one). Script assignment
of ``textFormat`` or a source (qualified or not), an alias to them, a ``property:`` or
``properties:`` that is not a string literal, a data-bound ``icon.source``, and
``PropertyChanges`` of them are flagged too.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {"QtQuick", "QtQuick.Controls", "QtQuick.Layouts", "QtQuick.Shapes", "QtQuick3D", "QtTest"}
)
OWN_MODULE = "HaPanel"
QML_ROOT = Path(__file__).parent / "ui" / "qml"

_TEXT_TYPES = frozenset({"Text", "Label", "TextEdit", "TextArea"})
# No textFormat property at all: plain text by type, so exempt, and any textFormat is flagged.
_PLAIN_BY_TYPE = frozenset({"TextInput", "TextField"})
_IMAGE_TYPES = frozenset({"Image", "AnimatedImage", "BorderImage"})
_KEYWORDS = frozenset({"else", "try", "finally", "do"})
_REGEX_AFTER = frozenset("(,=:[!&|?{};+-*%<>~^")
_REGEX_KEYWORDS = frozenset(
    {
        "return", "case", "typeof", "void", "delete", "in", "instanceof", "new", "throw",
        "else", "do", "of", "yield", "await",
    }
)
# Qt Quick Controls whose built-in contentItem is a Text left at AutoText.
_CONTROL_TYPES = frozenset(
    {
        "Button", "ToolButton", "CheckBox", "RadioButton", "Switch", "DelayButton", "MenuItem",
        "TabButton", "ItemDelegate", "CheckDelegate", "RadioDelegate", "SwitchDelegate",
        "SwipeDelegate", "RoundButton", "MenuBarItem", "Action", "ComboBox",
        "GroupBox", "Dialog", "Menu", "Page", "Popup", "ToolTip",
    }
)
# Controls that draw items from a delegate: it must be overridden with a plain Text or an
# ItemDelegate (which is checked on its own), since the built-in delegate is an AutoText Text.
_DELEGATE_TYPES = frozenset({"ComboBox", "Tumbler"})
_DELEGATE_OK = frozenset({"ItemDelegate"}) | _TEXT_TYPES
# TextField and TextArea draw placeholderText in a Text left at AutoText.
_PLACEHOLDER_TYPES = frozenset({"TextField", "TextArea"})
_PLACEHOLDER = re.compile(r"(?<![\w.])placeholderText[ \t]*:[ \t]*")
_CONTROL_TEXT = re.compile(r"(?<![\w.])(text|title|displayText)[ \t]*:[ \t]*")
_ATTACHED_TIP = re.compile(r"(?<![\w.])ToolTip\s*\.\s*text\s*(?::|=(?!=))\s*")
_TIP_SHOW = re.compile(r"(?<![\w.])ToolTip\s*\.\s*show\s*\(")
_TEXT_LITERAL = re.compile(r"""^(?:"[^"\\]*"|'[^'\\]*')$""")
_QSTR_LITERAL = re.compile(r"""^qsTr\(\s*(?:"[^"\\]*"|'[^'\\]*')\s*\)$""")

# A script assignment to the property, qualified (x.source = ) or not (source = ).
_ASSIGN = r"(?<!\w)(?<!var )(?<!let )(?<!const )(?:{})\s*[-+*/]?=(?!=)"
_WORD_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:RichText|StyledText|MarkdownText)\b"), "rich-text"),
    (re.compile(r"\bText\s*\.\s*AutoText\b"), "text-format"),
    (re.compile(r"\b(?:createQmlObject|incubateObject)\b"), "create-qml-object"),
    (re.compile(r"\bQt\s*\.\s*(?:createComponent|include)\b"), "create-qml-object"),
    (re.compile(r"\bStackView\b"), "loader-source"),
    (re.compile(r"\bReflect\b"), "dynamic-source"),
    (re.compile(r"\bObject\s*\.\s*(?:assign|defineProperty|defineProperties)\b"), "dynamic-source"),
    (
        re.compile(r"""\bproperties\s*:\s*["'][^"']*\b(?:source(?:Component)?|textFormat)\b"""),
        "dynamic-source",
    ),
    (re.compile(r"\bXMLHttpRequest\b|\bQt\s*\.\s*openUrlExternally\b"), "network-helper"),
    (re.compile(r"\bPathSvg\b"), "path-svg"),
    (re.compile(r"\bBinding\b"), "binding"),
    (re.compile(_ASSIGN.format("source(?:Component)?")), "dynamic-source"),
    (re.compile(r"\bsetSource\s*\("), "dynamic-source"),
    (re.compile(r"\balias\s+\w+\s*:\s*[\w.]*\.\s*source(?:Component)?\b"), "dynamic-source"),
    (re.compile(r"""\bproperty\s*:\s*["']source(?:Component)?["']"""), "dynamic-source"),
    (re.compile(_ASSIGN.format("textFormat")), "text-format"),
    (re.compile(r"\balias\s+\w+\s*:\s*[\w.]*\.\s*textFormat\b"), "text-format"),
    (re.compile(r"""\bproperty\s*:\s*["']textFormat["']"""), "text-format"),
)
_PROPERTY = re.compile(
    r"(?<![\w.])(textFormat|sourceComponent|source|fragmentShader|vertexShader)[ \t]*:[ \t]*"
)
_ICON_SOURCE = re.compile(r"(?<![\w.])icon\s*\.\s*source[ \t]*:[ \t]*")
_BINDING_PROPERTY = re.compile(r"(?<![\w.])propert(?:y|ies)[ \t]*:[ \t]*")
_SKEL_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\.\.\."), "spread"),
    (re.compile(r"\.\s*(?:call|apply|bind)\s*\("), "dynamic-call"),
    (re.compile(r"\beval\b|\bFunction\s*\(|\.\s*constructor\b"), "eval"),
    (re.compile(r"`"), "template-literal"),
)
_CARD_REGISTRY_CALL = re.compile(
    r"(?:\bregistry\s*\.\s*item|\bCardRegistry)\s*\.\s*component\s*"
    r"\((?:[^()]|\([^()]*\))*\)\s*$"
)
_CARD_KEY = re.compile(r"""^\s*(?:"card"|'card')\s*:\s*\S""")
_CREATE_OBJECT_FILE = "MainView.qml"
_QT_ALONE = re.compile(r"\bQt\b(?!\s*\.)")
_STACK_CALL = re.compile(r"\.\s*(?P<name>push|replace)\s*\(")
_CREATE_OBJECT = re.compile(r"\bcreateObject\b\s*(\()?")
_REGEX_ARG = re.compile(r"^/x*/\w*$")
_PROP_ANY = re.compile(r"\b(textFormat|sourceComponent|source)[ \t]*:")
_IMPORT = re.compile(r"(?:^|;)\s*import\s+([^\s;]+)", re.MULTILINE)
_PLAIN = re.compile(r"(?:Text|TextEdit)\.PlainText")
_RELATIVE = r"(?!/|\\)(?![A-Za-z][A-Za-z0-9+.-]*:)"
_LITERAL = re.compile(
    rf"^(?:\"{_RELATIVE}[^\"\\]*\"|'{_RELATIVE}[^'\\]*'|\"qrc:/[^\"\\]*\"|'qrc:/[^'\\]*')$"
)
_CHAIN = r"[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*"
_TERM = rf"(?:{_CHAIN}|encodeURIComponent\s*\(\s*{_CHAIN}\s*\))"
_STILLS = re.compile(
    r"""^(?:"image://stills/[^"\\]*"|'image://stills/[^'\\]*')""" + rf"(?:\s*\+\s*{_TERM})*$"
)
_RESOLVED = re.compile(r"^Qt\s*\.\s*resolvedUrl\s*\(\s*(.+?)\s*\)$")
_KEY = rf"(?:{_CHAIN}|\"[^\"\\]*\"|'[^'\\]*')"
_REGISTRY = re.compile(rf"^CardRegistry\.\w+(?:\(\s*(?:{_KEY})?\s*\))?$")
_CONTINUES = "+-*/?:&|,"


class Finding(NamedTuple):
    path: Path
    line: int
    rule: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}"


@dataclass
class _Block:
    type: str
    header: int
    open: int
    close: int = -1
    children: list[_Block] = field(default_factory=list)


def _regex_end(text: str, start: int) -> int:
    """The index after a JS regex literal (flags excluded) that begins at start, or -1."""
    j, n, in_class = start + 1, len(text), False
    while j < n and text[j] != "\n":
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            return j + 1 if j > start + 1 else -1
        j += 1
    return -1


def _strip(text: str) -> tuple[str, str]:
    """Return (clean, skeleton): comments blanked; the skeleton also blanks string insides."""
    clean: list[str] = []
    skel: list[str] = []
    i, n = 0, len(text)
    last = ""  # the last non-space character emitted, to tell a regex literal from a division
    word = ""  # the identifier token that ends at last, or empty
    in_ident = False

    def blank(chunk: str) -> str:
        return "".join(ch if ch == "\n" else " " for ch in chunk)

    while i < n:
        c = text[i]
        two = text[i : i + 2]
        if two in ("//", "/*"):
            if two == "//":
                end = text.find("\n", i)
                end = n if end < 0 else end
            else:
                end = text.find("*/", i + 2)
                end = n if end < 0 else end + 2
            clean.append(blank(text[i:end]))
            skel.append(blank(text[i:end]))
            i = end
        elif (
            c == "/"
            and (last == "" or last in _REGEX_AFTER or word in _REGEX_KEYWORDS)
            and _regex_end(text, i) > 0
        ):
            end = _regex_end(text, i)
            word, in_ident = "", False
            clean.append(text[i:end])
            skel.append("/" + "x" * (end - i - 2) + "/")
            last = "/"
            i = end
        elif c in "\"'`":
            j = i + 1
            while j < n and text[j] != c and not (text[j] == "\n" and c != "`"):
                j += 2 if text[j] == "\\" else 1
            closed = j < n and text[j] == c
            end = min(j + 1, n) if closed else min(j, n)
            inner = text[i + 1 : end - 1] if closed else text[i + 1 : end]
            clean.append(text[i:end])
            masked = "".join("\n" if ch == "\n" else "x" for ch in inner)
            skel.append(c + masked + (c if closed else ""))
            last = c
            word, in_ident = "", False
            i = end
        else:
            clean.append(c)
            skel.append(c)
            if c.isalnum() or c in "_$":
                word = word + c if in_ident else c
                in_ident = True
            else:
                in_ident = False
                if not c.isspace():
                    word = ""
            if not c.isspace():
                last = c
            i += 1
    return "".join(clean), "".join(skel)


def _blocks(skel: str) -> list[_Block]:
    roots: list[_Block] = []
    stack: list[_Block] = []
    for i, c in enumerate(skel):
        if c == "{":
            j = i
            while j > 0 and skel[j - 1].isspace():
                j -= 1
            k = j
            while k > 0 and (skel[k - 1].isalnum() or skel[k - 1] in "_."):
                k -= 1
            name = skel[k:j].rsplit(".", 1)[-1]
            typ = name if name[:1].isupper() and name not in _KEYWORDS else ""
            block = _Block(typ, k, i)
            (stack[-1].children if stack else roots).append(block)
            stack.append(block)
        elif c == "}" and stack:
            stack.pop().close = i
    for block in stack:
        block.close = len(skel)
    return roots


def _direct(block: _Block, clean: str, skel: str) -> tuple[str, str, int]:
    """The block's own text with every child body collapsed to ``{}``."""
    parts_c: list[str] = []
    parts_s: list[str] = []
    pos = block.open + 1
    for child in block.children:
        parts_c.append(clean[pos : child.open] + "{}")
        parts_s.append(skel[pos : child.open] + "{}")
        pos = child.close + 1
    parts_c.append(clean[pos : block.close])
    parts_s.append(skel[pos : block.close])
    return "".join(parts_c), "".join(parts_s), block.open + 1


def _value(clean_d: str, skel_d: str, start: int) -> str:
    """The property value starting at start: to ``;`` or a newline outside brackets."""
    depth = 0
    i, n = start, len(skel_d)
    while i < n and skel_d[i].isspace():
        i += 1
    start = i
    while i < n:
        c = skel_d[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif depth <= 0 and (c == ";" or (c == "\n" and not _continues(skel_d, start, i))):
            break
        i += 1
    return clean_d[start:i].strip()


def _continues(skel_d: str, start: int, newline: int) -> bool:
    before = skel_d[start:newline].rstrip()
    return bool(before) and before[-1] in _CONTINUES


def _valid_source(value: str, image: bool, component: bool) -> bool:
    if _LITERAL.match(value):
        return True
    if image:
        return bool(_STILLS.match(value))
    if component and value == "Component {}":
        return True
    resolved = _RESOLVED.match(value)
    if resolved and _LITERAL.match(resolved.group(1)):
        return True
    return component and bool(_REGISTRY.match(value))


def _literal_text(value: str) -> bool:
    return bool(_TEXT_LITERAL.match(value) or _QSTR_LITERAL.match(value))


def _override_child(block: _Block, skel_d: str, names: tuple[str, ...]) -> list[_Block]:
    """The child blocks bound directly to one of ``names`` (``name: Type { ... }``).

    The name must be in binding position, not inside an expression. ``skel_d`` is the block's
    own text with each child body collapsed to ``{}``, so the number of ``{`` before a
    collapsed body is the index of that child.
    """
    found: list[_Block] = []
    pattern = re.compile(
        r"(?:^|[{};\n])[ \t]*(?:" + "|".join(names) + r")[ \t]*:\s*[\w.]+\s*(\{\})", re.MULTILINE
    )
    for m in pattern.finditer(skel_d):
        index = skel_d.count("{", 0, m.start(1))
        if index < len(block.children):
            found.append(block.children[index])
    return found


def _has_type(roots: list[_Block], types: frozenset[str]) -> bool:
    pending = list(roots)
    while pending:
        child = pending.pop()
        if child.type in types:
            return True
        pending.extend(child.children)
    return False


def _plain_content_item(block: _Block, skel_d: str) -> bool:
    """A contentItem override whose own subtree holds a Text (each Text needs PlainText itself)."""
    return _has_type(_override_child(block, skel_d, ("contentItem",)), _TEXT_TYPES)


def _plain_header(block: _Block, skel_d: str, skel: str) -> bool:
    """A ``header:`` (Dialog) or ``label:`` (GroupBox) override with a Text that sets PlainText."""
    for child in _override_child(block, skel_d, ("header", "label")):
        if _has_type([child], _TEXT_TYPES) and _PLAIN.search(skel[child.open : child.close]):
            return True
    return False


def _plain_delegate(block: _Block, skel_d: str) -> bool:
    return _has_type(_override_child(block, skel_d, ("delegate",)), _DELEGATE_OK)


def _argument(clean: str, skel: str, start: int, index: int = 0) -> str | None:
    """The index-th argument of the call whose ``(`` ends at start, or None if absent."""
    depth = 0
    seen = 0
    first = start
    for i in range(start, len(skel)):
        c = skel[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                text = clean[first:i].strip()
                return text if seen == index and text else None
            depth -= 1
        elif c == "," and depth == 0:
            if seen == index:
                return clean[first:i].strip()
            seen += 1
            first = i + 1
    return clean[first:].strip() if seen == index else None


def _first_argument(clean: str, skel: str, start: int) -> str:
    return _argument(clean, skel, start) or ""


def _bracket_accesses(skel: str) -> list[int]:
    """Offsets of ``[`` that index or name a member; array literals do not count."""
    hits: list[int] = []
    for m in re.finditer(r"\[", skel):
        before = skel[: m.start()].rstrip()
        if not before:
            continue
        if before[-1] in ")]\"'`" or before.endswith("?."):
            hits.append(m.start())
        elif before[-1].isalnum() or before[-1] in "_$":
            word = re.search(r"[\w$]+$", before)
            if word and word.group(0) not in _REGEX_KEYWORDS:
                hits.append(m.start())
    return hits


def _create_object_ok(clean: str, skel: str, m: re.Match[str]) -> bool:
    """A createObject call is the card registry's, with a literal ``{"card": x}`` map."""
    if not m.group(1):
        return False
    dot = skel.rfind(".", 0, m.start() + 1)
    if dot < 0 or skel[dot + 1 : m.start()].strip() or not _CARD_REGISTRY_CALL.search(skel[:dot]):
        return False
    props = _argument(skel, skel, m.end(), 1)
    clean_props = _argument(clean, skel, m.end(), 1)
    if props is None or clean_props is None or not (props[0] == "{" and props[-1] == "}"):
        return False
    inner_s, inner_c = props[1:-1], clean_props[1:-1]
    depth, first = 0, 0
    entries: list[str] = []
    for i, c in enumerate(inner_s + ","):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            entries.append(inner_c[first:i])
            first = i + 1
    return all(_CARD_KEY.match(e) for e in entries if e.strip())


def _walk(block: _Block, clean: str, skel: str, out: list[tuple[int, str]]) -> None:
    kind = block.type
    clean_d, skel_d, base = _direct(block, clean, skel)
    found_plain = False
    for m in _PROPERTY.finditer(skel_d):
        name = m.group(1)
        value = _value(clean_d, skel_d, m.end())
        at = base + m.start()
        if name == "textFormat":
            if _PLAIN.fullmatch(value) and kind not in _PLAIN_BY_TYPE:
                found_plain = True
            elif kind not in _TEXT_TYPES:
                out.append((at, "text-format"))
        elif kind == "Loader":
            if not _valid_source(value, image=False, component=name == "sourceComponent"):
                out.append((at, "loader-source"))
        elif name != "sourceComponent" and not _valid_source(value, image=True, component=False):
            out.append((at, "image-source"))
    for m in _ICON_SOURCE.finditer(skel_d):
        if not _valid_source(_value(clean_d, skel_d, m.end()), image=True, component=False):
            out.append((base + m.start(), "image-source"))
    # Binding, PropertyAction and inline components built on them all name a target property.
    for m in _BINDING_PROPERTY.finditer(skel_d):
        if not _TEXT_LITERAL.match(_value(clean_d, skel_d, m.end())):
            out.append((base + m.start(), "dynamic-source"))
    if kind in _TEXT_TYPES and not found_plain:
        out.append((block.header, "text-format"))
    if kind in _PLACEHOLDER_TYPES:
        for m in _PLACEHOLDER.finditer(skel_d):
            if not _literal_text(_value(clean_d, skel_d, m.end())):
                out.append((base + m.start(), "controls-text"))
    if kind in _CONTROL_TYPES:
        content_ok = _plain_content_item(block, skel_d)
        header_ok = _plain_header(block, skel_d, skel)
        for m in _CONTROL_TEXT.finditer(skel_d):
            if (header_ok if m.group(1) == "title" else content_ok):
                continue
            if not _literal_text(_value(clean_d, skel_d, m.end())):
                out.append((base + m.start(), "controls-text"))
    if kind in _DELEGATE_TYPES and not _plain_delegate(block, skel_d):
        out.append((block.header, "controls-text"))
    if kind == "PropertyChanges":
        clean_d, skel_d, base = _direct(block, clean, skel)
        for m in _PROP_ANY.finditer(skel_d):
            rule = "text-format" if m.group(1) == "textFormat" else "dynamic-source"
            out.append((base + m.start(), rule))
    for child in block.children:
        _walk(child, clean, skel, out)


def lint_source(text: str, path: Path, allow_create_object: bool = False) -> list[Finding]:
    """Lint one file's text; ``path`` is used in the findings.

    ``allow_create_object`` is set only for the root ``MainView.qml`` (see ``lint_tree``).
    """
    clean, skel = _strip(text)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    hits: list[tuple[int, str]] = []
    for pattern, rule in _WORD_RULES:
        hits.extend((m.start(), rule) for m in pattern.finditer(clean))
    for m in _IMPORT.finditer(skel):
        module = m.group(1)
        if module.startswith("QtQuick.VectorImage"):
            hits.append((m.start(1), "vector-image"))
        elif not (
            module in ALLOWED_IMPORTS or module == OWN_MODULE or module.startswith(OWN_MODULE + ".")
        ):
            hits.append((m.start(1), "import"))
    for m in _ATTACHED_TIP.finditer(skel):
        if not _literal_text(_value(clean, skel, m.end())):
            hits.append((m.start(), "controls-text"))
    for m in _STACK_CALL.finditer(skel):
        arg = _first_argument(clean, skel, m.end())
        skel_arg = _first_argument(skel, skel, m.end())
        # String.replace with a regex literal is the only exempt call: the whole argument.
        regex = m.group("name") == "replace" and _REGEX_ARG.match(skel_arg)
        if not regex and not _LITERAL.match(arg):
            hits.append((m.start(), "loader-source"))
    for m in _QT_ALONE.finditer(skel):
        hits.append((m.start(), "create-qml-object"))
    for pattern, rule in _SKEL_RULES:
        hits.extend((m.start(), rule) for m in pattern.finditer(skel))
    hits.extend((off, "bracket-access") for off in _bracket_accesses(skel))
    for m in _CREATE_OBJECT.finditer(skel):
        if not allow_create_object or not _create_object_ok(clean, skel, m):
            hits.append((m.start(), "create-qml-object"))
    for m in _TIP_SHOW.finditer(skel):
        if not _literal_text(_first_argument(clean, skel, m.end())):
            hits.append((m.start(), "controls-text"))
    for root in _blocks(skel):
        _walk(root, clean, skel, hits)
    return sorted({Finding(path, bisect.bisect_right(starts, off), rule) for off, rule in hits})


def lint_file(path: Path, allow_create_object: bool = False) -> list[Finding]:
    data = path.read_bytes()
    findings = [
        Finding(path, number, "non-ascii")
        for number, row in enumerate(data.split(b"\n"), start=1)
        if any(byte > 127 for byte in row)
    ]
    findings.extend(lint_source(data.decode("ascii", errors="replace"), path, allow_create_object))
    return sorted(set(findings))


def lint_tree(root: Path = QML_ROOT) -> list[Finding]:
    """Lint every ``*.qml`` under root; a missing or empty tree has no findings."""
    findings: list[Finding] = []
    for path in sorted(root.rglob("*.qml")):
        findings.extend(lint_file(path, path.parent == root and path.name == _CREATE_OBJECT_FILE))
    return findings
