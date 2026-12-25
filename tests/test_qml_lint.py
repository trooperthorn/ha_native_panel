"""The static QML lint (GUI-DESIGN.md 8.1) runs without Qt, on Windows and in the check job."""

from pathlib import Path

import pytest

from hapanel import _qmllint
from hapanel._qmllint import Finding, lint_tree

HEAD = "import QtQuick 2.15\nimport QtQuick.Controls 2.15\n"
PLAIN = "textFormat: Text.PlainText"


def _lint(tmp_path: Path, body: str, head: str = HEAD, name: str = "Case.qml") -> list[Finding]:
    root = tmp_path / "qml"
    root.mkdir(exist_ok=True)
    (root / name).write_text(head + body, encoding="ascii", newline="\n")
    return lint_tree(root)


def _rules(findings: list[Finding]) -> list[str]:
    return [f.rule for f in findings]


_TEXT_KINDS = ["Text", "Label", "TextEdit", "TextArea"]


@pytest.mark.parametrize("kind", _TEXT_KINDS)
def test_text_needs_plain_text(tmp_path: Path, kind: str) -> None:
    assert _rules(_lint(tmp_path, f"Item {{ {kind} {{ text: 'a' }} }}\n")) == ["text-format"]
    assert _lint(tmp_path, f"Item {{ {kind} {{ text: 'a'; {PLAIN} }} }}\n") == []


def test_text_format_in_a_nested_block_counts(tmp_path: Path) -> None:
    inner = f"Behavior on x {{ NumberAnimation {{}} }}\n      {PLAIN}"
    body = f"Item {{\n  Row {{\n    Text {{\n      {inner}\n    }}\n  }}\n}}\n"
    assert _lint(tmp_path, body) == []


def test_text_format_in_a_child_block_does_not_count(tmp_path: Path) -> None:
    body = f"Text {{\n  Item {{ {PLAIN} }}\n}}\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


def test_text_with_other_format_is_flagged(tmp_path: Path) -> None:
    findings = _lint(tmp_path, "Text { textFormat: Text.AutoText }\n")
    assert _rules(findings) == ["text-format"]
    assert findings[0].line == 3


def test_text_format_in_string_or_comment_does_not_count(tmp_path: Path) -> None:
    body = f"Text {{ text: \"{PLAIN}\" }}\nText {{ // {PLAIN}\n}}\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format", "text-format"]


@pytest.mark.parametrize("word", ["RichText", "StyledText", "MarkdownText"])
def test_markup_formats_are_flagged(tmp_path: Path, word: str) -> None:
    assert "rich-text" in _rules(_lint(tmp_path, f"Text {{ textFormat: Text.{word} }}\n"))
    assert _lint(tmp_path, f"Text {{ {PLAIN} }} // never {word}\n") == []


def test_create_qml_object(tmp_path: Path) -> None:
    bad = "Item { Component.onCompleted: Qt.createQmlObject(src, this) }\n"
    assert _rules(_lint(tmp_path, bad)) == ["create-qml-object"]
    assert _lint(tmp_path, "Item { Component.onCompleted: x = 1 }\n") == []


@pytest.mark.parametrize(
    "line",
    [
        "source: model.url",
        "source: 'http://host/x.qml'",
        "source: '/abs/x.qml'",
        "sourceComponent: cardFor(type)",
        "source: 'file:///x.qml'",
        "source: CardRegistry.url",
        "sourceComponent: CardRegistry.component(model.url + 'x')",
    ],
)
def test_loader_source_must_be_fixed(tmp_path: Path, line: str) -> None:
    assert _rules(_lint(tmp_path, f"Loader {{ {line} }}\n")) == ["loader-source"]


@pytest.mark.parametrize(
    "line",
    [
        "source: 'Tile.qml'",
        'source: "cards/Tile.qml"',
        "source: 'qrc:/ui/Tile.qml'",
        "source: Qt.resolvedUrl('Tile.qml')",
        "sourceComponent: CardRegistry.component(card.type)",
        "sourceComponent: CardRegistry.tile",
        "sourceComponent: Component { Item {} }",
        "active: true",
    ],
)
def test_loader_source_fixed_is_fine(tmp_path: Path, line: str) -> None:
    assert _lint(tmp_path, f"Loader {{ {line} }}\n") == []


def test_loader_source_assigned_from_script(tmp_path: Path) -> None:
    body = "Item { function f() { loader.source = name } }\n"
    assert _rules(_lint(tmp_path, body)) == ["dynamic-source"]
    assert _lint(tmp_path, "Item { function f() { return loader.source === name } }\n") == []


@pytest.mark.parametrize(
    "line",
    [
        "source: model.url",
        "source: 'https://host/x.png'",
        "source: 'image://other/x'",
        "source: 'file:///x.png'",
        "source: '/abs/x.png'",
        "source: 'image://stills' + id",
        "source: 'image://stills/' + a ? 'https://evil/x.png' : ''",
        "source: 'image://stills/' + a || model.url",
        "source: 'image://stills/' + f(a)",
    ],
)
def test_image_source_must_be_literal(tmp_path: Path, line: str) -> None:
    assert _rules(_lint(tmp_path, f"Image {{ {line} }}\n")) == ["image-source"]


@pytest.mark.parametrize("kind", ["AnimatedImage", "BorderImage"])
def test_other_image_types_are_checked(tmp_path: Path, kind: str) -> None:
    assert _rules(_lint(tmp_path, f"{kind} {{ source: model.url }}\n")) == ["image-source"]
    assert _lint(tmp_path, f"{kind} {{ source: 'x.png' }}\n") == []


def test_image_source_multiline_concat(tmp_path: Path) -> None:
    assert _lint(tmp_path, "Image {\n  source: 'image://stills/' +\n    cam.id\n}\n") == []


def test_text_format_value_on_next_line(tmp_path: Path) -> None:
    assert _lint(tmp_path, "Text {\n  textFormat:\n    Text.PlainText\n}\n") == []


@pytest.mark.parametrize(
    ("snippet", "rule"),
    [
        ("Text { id: t; PLAIN; Component.onCompleted: t.textFormat = 1 }", "text-format"),
        ("Item { Binding { target: t; property: 'textFormat'; value: 1 } }", "text-format"),
        ("Item { Binding { target: ld; property: 'source'; value: model.url } }", "dynamic-source"),
        ("Item { PropertyChanges { target: t; textFormat: Text.AutoText } }", "text-format"),
        ("Item { PropertyChanges { target: ld; source: model.url } }", "dynamic-source"),
        ("Item { states: State { PropertyChanges { img.source: model.url } } }", "dynamic-source"),
        (
            "Item { states: State { PropertyChanges { t.textFormat: Text.AutoText } } }",
            "text-format",
        ),
        ("Image { source: 'x.png'; Binding on source { value: model.url } }", "binding"),
        ("Text { PLAIN; Binding on textFormat { value: Text.AutoText } }", "binding"),
        ("Image { source: 'x.png'; Component.onCompleted: source = model.url }", "dynamic-source"),
        ("Loader { Component.onCompleted: source = model.url }", "dynamic-source"),
        ("Loader { Component.onCompleted: sourceComponent = model.c }", "dynamic-source"),
        ("Text { PLAIN; Component.onCompleted: textFormat = 1 }", "text-format"),
        ("Image { source: 'x.png'; onStatusChanged: source += 'a' }", "dynamic-source"),
        (
            "Item { property alias fmt: t.textFormat; Text { id: t; PLAIN } }",
            "text-format",
        ),
        ("Item { property alias src: img.source; Image { id: img } }", "dynamic-source"),
    ],
)
def test_script_and_state_assignment_is_flagged(tmp_path: Path, snippet: str, rule: str) -> None:
    assert rule in _rules(_lint(tmp_path, snippet.replace("PLAIN", PLAIN) + "\n"))
    assert _lint(tmp_path, "Item { PropertyChanges { target: t; x: 1 } }\n") == []
    assert _lint(tmp_path, "Item { function f() { var source = 1; return source == 2 } }\n") == []


@pytest.mark.parametrize(
    "line",
    [
        "source: 'image://stills/cam1'",
        "source: 'image://stills/' + cameraId",
        "source: 'icons/x.png'",
        "source: 'qrc:/ui/x.png'",
        "fillMode: Image.Stretch",
    ],
)
def test_image_source_literal_is_fine(tmp_path: Path, line: str) -> None:
    assert _lint(tmp_path, f"Image {{ {line} }}\n") == []


@pytest.mark.parametrize(
    ("snippet", "rule"),
    [
        ("Item { Component.onCompleted: new XMLHttpRequest() }", "network-helper"),
        ("Item { Component.onCompleted: Qt.openUrlExternally(u) }", "network-helper"),
        ("Shape { ShapePath { PathSvg { path: 'M 0 0' } } }", "path-svg"),
    ],
)
def test_forbidden_names(tmp_path: Path, snippet: str, rule: str) -> None:
    assert rule in _rules(_lint(tmp_path, snippet + "\n"))


@pytest.mark.parametrize(
    "snippet",
    [
        "Item { Component.onCompleted: console.log(1) }",
        "Shape { ShapePath { PathLine { x: 1; y: 2 } } }",
    ],
)
def test_forbidden_names_good(tmp_path: Path, snippet: str) -> None:
    assert _lint(tmp_path, snippet + "\n") == []


def test_vector_image_import(tmp_path: Path) -> None:
    findings = _lint(tmp_path, "Item {}\n", HEAD + "import QtQuick.VectorImage 6.8\n")
    assert _rules(findings) == ["vector-image"]
    assert findings[0].line == 3
    assert _lint(tmp_path, "Item {}\n", HEAD + "import QtQuick.Shapes 1.15\n") == []


@pytest.mark.parametrize(
    "imp",
    [
        "import QtQuick.Window 2.15",
        "import QtQuick.Templates as T",
        "import QtMultimedia",
        "import Qt.labs.settings 1.0",
        'import "../shared"',
        "import QtQuick 2.15; import QtWebEngine",
        "import\nQtWebEngine",
        "import /* c */ QtWebEngine",
        "import HaPanelX",
    ],
)
def test_import_outside_allowlist(tmp_path: Path, imp: str) -> None:
    assert _rules(_lint(tmp_path, "Item {}\n", HEAD + imp + "\n")) == ["import"]


@pytest.mark.parametrize(
    "imp",
    [
        "import QtQuick",
        "import QtQuick.Layouts 1.15",
        "import QtQuick.Shapes 1.15 as S",
        "import QtQuick3D",
        "import QtTest 1.2",
        "import HaPanel 1.0",
        "import HaPanel.Cards 1.0",
    ],
)
def test_import_on_allowlist(tmp_path: Path, imp: str) -> None:
    assert _lint(tmp_path, "Item {}\n", HEAD + imp + "\n") == []


def test_non_ascii_fails(tmp_path: Path) -> None:
    root = tmp_path / "qml"
    root.mkdir()
    (root / "Case.qml").write_bytes(HEAD.encode() + b"Item {\n  // caf\xc3\xa9\n}\n")
    assert lint_tree(root) == [Finding(root / "Case.qml", 4, "non-ascii")]


def test_ascii_file_passes(tmp_path: Path) -> None:
    root = tmp_path / "qml"
    root.mkdir()
    (root / "Case.qml").write_bytes(HEAD.encode() + b"Item {\n  // cafe\n}\n")
    assert lint_tree(root) == []


def test_findings_name_file_line_and_rule_only(tmp_path: Path) -> None:
    secret = "SECRETVALUE"
    findings = _lint(tmp_path, f"Image {{ source: {secret} }}\n")
    assert [(f.path.name, f.line, f.rule) for f in findings] == [("Case.qml", 3, "image-source")]
    assert secret not in str(findings[0])


def test_alias_import_type_names_are_checked(tmp_path: Path) -> None:
    assert _rules(_lint(tmp_path, "C.Label { text: 'a' }\n")) == ["text-format"]


def test_missing_or_empty_tree_passes(tmp_path: Path) -> None:
    assert lint_tree(tmp_path / "absent") == []
    assert lint_tree(tmp_path) == []


def test_repository_qml_tree_passes() -> None:
    findings = lint_tree(_qmllint.QML_ROOT)
    assert [str(f) for f in findings] == []


# --- Controls whose built-in contentItem is an AutoText Text (M3.1 follow-up) --------------

_CONTROLS = ["Button", "CheckBox", "RadioButton", "Switch", "MenuItem", "TabButton", "ItemDelegate"]


@pytest.mark.parametrize("kind", [*_CONTROLS, "ToolTip"])
def test_controls_text_from_a_binding_is_refused(tmp_path: Path, kind: str) -> None:
    assert _rules(_lint(tmp_path, f"Item {{ {kind} {{ text: model.name }} }}\n")) == [
        "controls-text"
    ]


@pytest.mark.parametrize("kind", ["GroupBox", "Dialog"])
def test_controls_title_from_a_binding_is_refused(tmp_path: Path, kind: str) -> None:
    assert _rules(_lint(tmp_path, f"Item {{ {kind} {{ title: model.name }} }}\n")) == [
        "controls-text"
    ]


@pytest.mark.parametrize("kind", [*_CONTROLS, "GroupBox", "Dialog", "ToolTip"])
def test_controls_literal_text_passes(tmp_path: Path, kind: str) -> None:
    body = f"Item {{ {kind} {{ text: 'Go'; title: \"Go\" }} {kind} {{ text: qsTr('Go') }} }}\n"
    assert _lint(tmp_path, body) == []


@pytest.mark.parametrize("kind", [*_CONTROLS, "ToolTip"])
def test_controls_with_a_plain_text_content_item_pass(tmp_path: Path, kind: str) -> None:
    body = (
        f"Item {{ {kind} {{\n  text: model.name\n"
        f"  contentItem: Text {{ text: parent.text; {PLAIN} }}\n}} }}\n"
    )
    assert _lint(tmp_path, body) == []


@pytest.mark.parametrize("kind", ["GroupBox", "Dialog"])
def test_a_content_item_does_not_exempt_a_title(tmp_path: Path, kind: str) -> None:
    body = f"Item {{ {kind} {{ title: model.name; contentItem: Text {{ {PLAIN} }} }} }}\n"
    assert _rules(_lint(tmp_path, body)) == ["controls-text"]


@pytest.mark.parametrize(
    ("kind", "slot"), [("Dialog", "header"), ("GroupBox", "label")]
)
def test_a_plain_header_or_label_exempts_a_title(tmp_path: Path, kind: str, slot: str) -> None:
    body = f"Item {{ {kind} {{ title: model.name; {slot}: Text {{ {PLAIN} }} }} }}\n"
    assert _lint(tmp_path, body) == []
    unplain = f"Item {{ {kind} {{ title: model.name; {slot}: Item {{}} }} }}\n"
    assert _rules(_lint(tmp_path, unplain)) == ["controls-text"]


def test_content_item_binding_position(tmp_path: Path) -> None:
    expr = (
        "Button { text: model.name; enabled: c ? contentItem : null;"
        f" background: Text {{ {PLAIN} }} }}\n"
    )
    assert _rules(_lint(tmp_path, expr)) == ["controls-text"]
    other = (
        "Button { text: model.name; contentItem: Item {};"
        f" background: Text {{ {PLAIN} }} }}\n"
    )
    assert _rules(_lint(tmp_path, other)) == ["controls-text"]
    ok = f"Button {{ text: model.name; contentItem: Text {{ {PLAIN} }} }}\n"
    assert _lint(tmp_path, ok) == []


@pytest.mark.parametrize(
    ("bad", "good"),
    [
        ("RoundButton { text: model.name }", "RoundButton { text: 'Go' }"),
        ("SwipeDelegate { text: model.name }", "SwipeDelegate { text: 'Go' }"),
        ("MenuBarItem { text: model.name }", "MenuBarItem { text: qsTr('Go') }"),
        ("Menu { title: model.name }", "Menu { title: 'Go' }"),
        ("Action { text: model.name }", "Action { text: 'Go' }"),
        (
            "ComboBox { model: m }",
            "ComboBox { model: m; delegate: ItemDelegate { text: 'a' } }",
        ),
        ("Tumbler { model: m }", f"Tumbler {{ model: m; delegate: Text {{ {PLAIN} }} }}"),
        ("Page { title: model.name }", "Page { title: 'Go' }"),
        ("Popup { title: model.name }", "Popup { title: 'Go' }"),
        ("ComboBox { displayText: model.name; delegate: Text { " + PLAIN + " } }",
         "ComboBox { displayText: 'x'; delegate: Text { " + PLAIN + " } }"),
    ],
)
def test_more_control_types(tmp_path: Path, bad: str, good: str) -> None:
    assert _rules(_lint(tmp_path, f"Item {{ {bad} }}\n")) == ["controls-text"]
    assert _lint(tmp_path, f"Item {{ {good} }}\n") == []


def test_a_delegate_that_is_not_plain_is_refused(tmp_path: Path) -> None:
    body = "Item { ComboBox { model: m; delegate: ItemDelegate { text: model.name } } }\n"
    assert _rules(_lint(tmp_path, body)) == ["controls-text"]
    unplain = "Item { Tumbler { model: m; delegate: Text { text: modelData } } }\n"
    assert _rules(_lint(tmp_path, unplain)) == ["text-format"]


def test_a_content_item_without_a_text_does_not_help(tmp_path: Path) -> None:
    body = "Button { text: model.name; contentItem: Item {} }\n"
    assert _rules(_lint(tmp_path, body)) == ["controls-text"]


def test_a_content_item_text_still_needs_plain_text(tmp_path: Path) -> None:
    body = "Button { text: model.name; contentItem: Text { text: parent.text } }\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


def test_attached_tool_tip_text_from_an_expression_is_refused(tmp_path: Path) -> None:
    body = "Item { ToolTip.text: someExpr }\n"
    assert _rules(_lint(tmp_path, body)) == ["controls-text"]
    assert _lint(tmp_path, "Item { ToolTip.text: 'Hint' }\n") == []


def test_tool_tip_show_needs_a_literal(tmp_path: Path) -> None:
    body = "Item { Component.onCompleted: ToolTip.show(model.name, 100) }\n"
    assert _rules(_lint(tmp_path, body)) == ["controls-text"]
    assert _lint(tmp_path, "Item { Component.onCompleted: ToolTip.show('Hi', 100) }\n") == []


def test_a_regex_literal_with_a_quote_does_not_blank_the_line(tmp_path: Path) -> None:
    body = "Item {\n  property bool ok: /\"/.test(x); Text { text: 'a' }\n}\n"
    findings = _lint(tmp_path, body)
    assert _rules(findings) == ["text-format"]
    assert findings[0].line == 4


def test_a_division_is_not_a_regex(tmp_path: Path) -> None:
    body = "Item {\n  width: parent.width / 2; Text { text: 'a / b' }\n}\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


_WRAPPER_FORMATS = [
    "Item { Title { textFormat: Text.AutoText } }\n",
    "Title { textFormat: 1 }\n",
    "component P: Text { textFormat: Text.PlainText }\nP { textFormat: Text.AutoText }\n",
]


@pytest.mark.parametrize("body", _WRAPPER_FORMATS)
def test_wrapper_textformat_flagged(tmp_path: Path, body: str) -> None:
    assert "text-format" in _rules(_lint(tmp_path, body))


def test_wrapper_image_source_flagged(tmp_path: Path) -> None:
    assert _rules(_lint(tmp_path, "Still { source: model.url }\n")) == ["image-source"]


@pytest.mark.parametrize("body", ["TextInput { text: model.name }\n", "TextField { text: x }\n"])
def test_textinput_textfield_plain_by_type(tmp_path: Path, body: str) -> None:
    assert _lint(tmp_path, body) == []
    flagged = _lint(tmp_path, body.split(" {")[0] + " { textFormat: Text.PlainText }\n")
    assert _rules(flagged) == ["text-format"]


@pytest.mark.parametrize("kind", ["TextField", "TextArea"])
def test_placeholder_text_must_be_literal(tmp_path: Path, kind: str) -> None:
    pt = "textFormat: Text.PlainText; " if kind == "TextArea" else ""
    assert _rules(_lint(tmp_path, kind + " { " + pt + "placeholderText: model.name }\n")) == [
        "controls-text"
    ]
    assert _lint(tmp_path, kind + " { " + pt + 'placeholderText: qsTr("Name") }\n') == []


def test_regex_after_keyword(tmp_path: Path) -> None:
    body = 'Item { function f(x) { return /"/.test(x) } Text { text: model.name } }\n'
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


def test_division_chain_is_not_a_regex(tmp_path: Path) -> None:
    body = "Item { width: a / b / c; Text { text: model.name } }\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


def test_identifier_named_of_is_division(tmp_path: Path) -> None:
    # A lone '/' with no closing '/' on its line is not a regex even after "of".
    body = "Item {\n property real of: 1\n width: of / 2\n Text { text: model.name }\n}\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


@pytest.mark.parametrize("kw", ["for (var c of /\"/.exec(s)) {}", "yield /\"/", "await /\"/"])
def test_regex_after_of_yield_await(tmp_path: Path, kw: str) -> None:
    body = "Item { function f(s) { " + kw + " } Text { text: model.name } }\n"
    assert _rules(_lint(tmp_path, body)) == ["text-format"]


@pytest.mark.parametrize(
    "stmt",
    [
        'loader["source"] = u',
        "t['textFormat'] = 1",
        "loader[`source`] = u",
        'loader["sour" + "ce"] = u',
        "loader[k] = u",
        "loader[keys[0]] = u",
        "arr[0] = 1",
        "var v = arr[i]",
        "var w = f()[0]",
    ],
)
def test_bracket_access_is_refused(tmp_path: Path, stmt: str) -> None:
    body = "Item { Component.onCompleted: " + stmt + " }\n"
    assert "bracket-access" in _rules(_lint(tmp_path, body))


def test_array_literals_are_fine(tmp_path: Path) -> None:
    body = "Item { property var a: []; Component.onCompleted: { a = [1, 2]; a = a.concat([3]) } }\n"
    assert _lint(tmp_path, body) == []


def test_reflect_set_is_refused(tmp_path: Path) -> None:
    body = 'Item { Component.onCompleted: Reflect.set(loader, "source", u) }\n'
    assert "dynamic-source" in _rules(_lint(tmp_path, body))


def test_binding_type_is_refused_anywhere(tmp_path: Path) -> None:
    for body in (
        'Item { Binding { target: t; property: "width"; value: 1 } }\n',
        'Item { Binding { target: t; property: "text" + "Format"; value: 0 } }\n',
        "Item { Binding on width { value: 1 } }\n",
    ):
        assert "binding" in _rules(_lint(tmp_path, body))


def test_spread_is_refused(tmp_path: Path) -> None:
    body = "Item { Component.onCompleted: f(...args) }\n"
    assert _rules(_lint(tmp_path, body)) == ["spread"]


@pytest.mark.parametrize("call", ["f.call(a)", "f.apply(a, b)", "f.bind(a)", "f . call (a)"])
def test_call_apply_bind_are_refused(tmp_path: Path, call: str) -> None:
    body = "Item { Component.onCompleted: " + call + " }\n"
    assert _rules(_lint(tmp_path, body)) == ["dynamic-call"]


@pytest.mark.parametrize("stmt", ["eval(s)", "new Function(s)", "Function('return 1')()"])
def test_eval_and_function_are_refused(tmp_path: Path, stmt: str) -> None:
    body = "Item { Component.onCompleted: " + stmt + " }\n"
    assert "eval" in _rules(_lint(tmp_path, body))


@pytest.mark.parametrize(
    "stmt",
    [
        "Qt.createComponent(u)",
        'Qt.createComponent("A.qml")',
        "Qt.createQmlObject(s, this)",
        "createQmlObject(s, this)",
        "comp.incubateObject(root)",
        "Qt.include(u)",
        'Qt.include("a.js")',
    ],
)
def test_dynamic_loading_is_refused(tmp_path: Path, stmt: str) -> None:
    body = "Item { Component.onCompleted: " + stmt + " }\n"
    assert "create-qml-object" in _rules(_lint(tmp_path, body))


@pytest.mark.parametrize(
    "block",
    [
        "PropertyAction { target: loader; property: p; value: u }",
        'PropertyAction { target: loader; properties: "source"; value: u }',
        'PropertyAction { target: t; properties: "textFormat"; value: 1 }',
        "component B: Binding {}\n B { target: loader; property: p; value: u }",
    ],
)
def test_property_setters_are_checked(tmp_path: Path, block: str) -> None:
    assert "dynamic-source" in _rules(_lint(tmp_path, "Item { " + block + " }\n"))


def test_property_action_literal_is_fine(tmp_path: Path) -> None:
    body = 'Item { PropertyAction { target: t; property: "width"; value: 1 } }\n'
    assert _lint(tmp_path, body) == []


_ON = "Item { Component.onCompleted: %s }"
_LOAD_CASES = [
    (_ON % "Qt.createComponent(u)", None, "create-qml-object"),
    (_ON % "Qt.include(u)", None, "create-qml-object"),
    (_ON % 'Qt["createComponent"](u)', None, "create-qml-object"),
    (_ON % "stack.push(u)", _ON % 'stack.push("A.qml")', "loader-source"),
    (_ON % "stack.replace(u)", _ON % 'stack.replace("A.qml")', "loader-source"),
    ("Item { StackView {} }", None, "loader-source"),
    ("Button { icon.source: model.u }", 'Button { icon.source: "a.png" }', "image-source"),
    (
        "Item { FontLoader { source: u } }",
        'Item { FontLoader { source: "a.ttf" } }',
        "image-source",
    ),
    (
        "Item { ShaderEffect { fragmentShader: u } }",
        'Item { ShaderEffect { fragmentShader: "a.qsb" } }',
        "image-source",
    ),
]


@pytest.mark.parametrize(("bad", "good", "rule"), _LOAD_CASES)
def test_dynamic_load_paths(tmp_path: Path, bad: str, good: str | None, rule: str) -> None:
    assert rule in _rules(_lint(tmp_path, bad + "\n"))
    if good is not None:
        assert _lint(tmp_path, good + "\n") == []


def test_string_replace_regex_is_fine(tmp_path: Path) -> None:
    body = _ON % 'x = s.replace(/a/g, "b")'
    assert _lint(tmp_path, body + "\n") == []


@pytest.mark.parametrize(
    "stmt",
    [
        "loader[k[i]] = u",
        "loader[a[0]] += u",
        "Object.assign(loader, model.cfg)",
        'Object.defineProperty(loader, "source", {value: u})',
        "comp.createObject(root, model.props)",
        'comp.createObject(root, {"source": u})',
        "comp.createObject(root, {[k]: u})",
        "stack.push(/x/.source + u)",
        "stack.replace(/a/ + u)",
        "stack.push(/a/g)",
        "var q = Qt; q.createComponent(u)",
        "const {createComponent: c} = Qt; c(u)",
        "var c = Qt.createComponent; c(u)",
    ],
)
def test_script_assignment_bypasses(tmp_path: Path, stmt: str) -> None:
    body = _ON % stmt
    assert _rules(_lint(tmp_path, body + "\n")) != []


@pytest.mark.parametrize(
    "stmt",
    [
        'x = s.replace(/a/g, "b")',
    ],
)
def test_script_forms_that_are_fine(tmp_path: Path, stmt: str) -> None:
    assert _lint(tmp_path, (_ON % stmt) + "\n") == []


def test_bracket_text_inside_a_string_is_not_code(tmp_path: Path) -> None:
    body = 'Item { Text { textFormat: Text.PlainText; text: "a[b] = c" } }\n'
    assert _lint(tmp_path, body) == []


_CREATE = (
    "Item { Loader { id: registry; source: 'cards/CardRegistry.qml' }\n"
    "  function f(proxy, k, v) { var comp = %s; return %s } }\n"
)
_REGISTRY_COMP = "registry.item.component(proxy.cardType)"


def _create(tmp_path: Path, call: str, name: str = "MainView.qml") -> list[Finding]:
    return _lint(tmp_path, _CREATE % (_REGISTRY_COMP, call), name=name)


@pytest.mark.parametrize("name", ["Other.qml", "Case.qml", "MainView2.qml"])
def test_create_object_outside_main_view_is_refused(tmp_path: Path, name: str) -> None:
    call = 'registry.item.component(proxy.cardType).createObject(root, {"card": proxy})'
    assert _rules(_create(tmp_path, call, name=name)) == ["create-qml-object"]


def test_plain_create_object_outside_main_view_is_refused(tmp_path: Path) -> None:
    body = "Item { Component.onCompleted: c.createObject(root) }\n"
    assert _rules(_lint(tmp_path, body)) == ["create-qml-object"]


@pytest.mark.parametrize(
    "call",
    [
        'registry.item.component(proxy.cardType).createObject(root, {"card": proxy})',
        "registry.item.component(proxy.cardType).createObject(root, {'card': proxy})",
        'registry.item.component(proxy.cardType).createObject(root, {"card": f(a, b)})',
        'registry.item.component(proxy.cardType).createObject(root, {})',
        'CardRegistry.component(proxy.cardType).createObject(root, {"card": proxy})',
    ],
)
def test_create_object_in_main_view_from_the_registry_passes(tmp_path: Path, call: str) -> None:
    assert _create(tmp_path, call) == []


@pytest.mark.parametrize(
    "call",
    [
        "registry.item.component(proxy.cardType).createObject(root, {source})",
        "registry.item.component(proxy.cardType).createObject(root, {...p})",
        "registry.item.component(proxy.cardType).createObject(root, {[k]: v})",
        'registry.item.component(proxy.cardType).createObject(root, {"source": v})',
        'registry.item.component(proxy.cardType).createObject(root, {"card": proxy, "x": v})',
        "registry.item.component(proxy.cardType).createObject(root, {card: proxy})",
        "registry.item.component(proxy.cardType).createObject(root, props)",
        "registry.item.component(proxy.cardType).createObject(root)",
        'comp.createObject(root, {"card": proxy})',
        'other.component(proxy.cardType).createObject(root, {"card": proxy})',
        'registry.item.component(proxy.cardType).x.createObject(root, {"card": proxy})',
        'createObject(root, {"card": proxy})',
    ],
)
def test_create_object_in_main_view_otherwise_is_refused(tmp_path: Path, call: str) -> None:
    assert "create-qml-object" in _rules(_create(tmp_path, call))


@pytest.mark.parametrize(
    ("stmt", "rule"),
    [
        ('var t = `${o["textFormat"] = v}`', "template-literal"),
        ("var t = `${eval(s)}`", "template-literal"),
        ("var t = `plain`", "template-literal"),
        ("return o?.[k]", "bracket-access"),
        ('return o?.["source"]', "bracket-access"),
        ("(function(){}).constructor(s)()", "eval"),
        ("loader[k[i]] = u", "bracket-access"),
        ("var c = Qt.createComponent; c(u)", "create-qml-object"),
        ("comp.createObject(root, model.props)", "create-qml-object"),
        ("Object.assign(loader, model.cfg)", "dynamic-source"),
    ],
)
def test_allowlist_bypasses_name_their_rule(tmp_path: Path, stmt: str, rule: str) -> None:
    assert rule in _rules(_lint(tmp_path, (_ON % stmt) + "\n"))


def test_main_view_exemption_is_the_root_file_only(tmp_path: Path) -> None:
    call = 'registry.item.component(proxy.cardType).createObject(root, {"card": proxy})'
    body = _CREATE % (_REGISTRY_COMP, call)
    root = tmp_path / "qml"
    (root / "cards").mkdir(parents=True)
    (root / "MainView.qml").write_text(HEAD + body, encoding="ascii", newline="\n")
    (root / "cards" / "MainView.qml").write_text(HEAD + body, encoding="ascii", newline="\n")
    found = lint_tree(root)
    assert [(f.path.parent.name, f.rule) for f in found] == [("cards", "create-qml-object")]
