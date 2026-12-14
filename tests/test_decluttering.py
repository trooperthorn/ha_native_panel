"""Decluttering expansion: the fork's text-engine quirks, lookup order, nesting and a golden."""

import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.importer import decluttering
from hapanel.engine.importer.decluttering import (
    ExpansionError,
    _js_number,
    _replace_all,
    expand_dashboard,
    expand_template,
    find_template,
)
from hapanel.engine.importer.yaml_loader import load_dashboard

FIXTURES = Path(__file__).parent / "fixtures"


def tpl(card: Any, default: list[Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"card": card}
    if default is not None:
        out["default"] = default
    return out


def card_with(**fields: Any) -> dict[str, Any]:
    return {"type": "x", **fields}


# --- quirk table (frontend-and-cards.md B1, with the hyphen row corrected) -------------------


def test_number_in_longer_string_is_not_substituted() -> None:
    result = expand_template(tpl(card_with(label="[[size]]px")), [{"size": 12}])
    assert result["label"] == "[[size]]px"


def test_number_replaces_only_the_quoted_form() -> None:
    result = expand_template(tpl(card_with(max="[[n]]", label="a [[n]] b")), [{"n": 3}])
    assert result["max"] == 3
    assert result["label"] == "a [[n]] b"


def test_bool_renders_as_true_and_false() -> None:
    result = expand_template(tpl(card_with(a="[[x]]", b="[[y]]")), [{"x": True}, {"y": False}])
    assert result["a"] is True
    assert result["b"] is False


def test_integral_float_renders_without_point() -> None:
    result = expand_template(tpl(card_with(a="[[x]]")), [{"x": 2.0}])
    assert result["a"] == 2
    assert isinstance(result["a"], int)


def test_non_integral_float_and_exponent_forms() -> None:
    result = expand_template(tpl(card_with(a="[[x]]", b="[[y]]")), [{"x": 0.5}, {"y": 1e-7}])
    assert result == {"type": "x", "a": 0.5, "b": 1e-07}


def test_object_and_array_replace_only_the_quoted_form() -> None:
    result = expand_template(
        tpl(card_with(a="[[o]]", b="[[l]]", c="t [[o]]")),
        [{"o": {"k": [1, "v"]}}, {"l": [1, 2]}],
    )
    assert result["a"] == {"k": [1, "v"]}
    assert result["b"] == [1, 2]
    assert result["c"] == "t [[o]]"


def test_string_with_quote_is_invalid_json_and_reported() -> None:
    with pytest.raises(ExpansionError, match="not valid JSON"):
        expand_template(tpl(card_with(a="[[s]]")), [{"s": 'say "hi"'}])


def test_string_is_not_escaped_so_it_can_add_keys() -> None:
    result = expand_template(tpl(card_with(a="[[s]]")), [{"s": 'x","b":"y'}])
    assert result == {"type": "x", "a": "x", "b": "y"}


def test_dollar_ampersand_and_double_dollar_follow_javascript() -> None:
    result = expand_template(tpl(card_with(a="[[s]]")), [{"s": "<$&|$$>"}])
    assert result["a"] == "<[[s]]|$>"


def test_dollar_backtick_and_quote_patterns() -> None:
    # $` is the JSON text before the token and $' the text after it, which always holds a quote,
    # so these only ever give invalid JSON here; the helper shows the pattern semantics.
    assert _replace_all("ab[[x]]cd", "[[x]]", "<$`|$'>") == "ab<ab|cd>cd"
    assert _replace_all("a[[x]]b[[x]]c", "[[x]]", "$&$&") == "a[[x]][[x]]b[[x]][[x]]c"
    for pattern in ("$`", "$'"):
        with pytest.raises(ExpansionError):
            expand_template(tpl(card_with(a="[[s]]")), [{"s": pattern}])


def test_dollar_with_other_character_is_literal() -> None:
    result = expand_template(tpl(card_with(a="[[s]]")), [{"s": "$1 $0 $< $"}])
    assert result["a"] == "$1 $0 $< $"


def test_dollar_patterns_apply_to_object_replacement() -> None:
    result = expand_template(tpl(card_with(a="[[o]]")), [{"o": {"k": "$$"}}])
    assert result["a"] == {"k": "$"}


def test_fallback_keeps_its_spaces() -> None:
    result = expand_template(tpl(card_with(a="[[ name | x ]]")), None)
    assert result["a"] == " x "


def test_fallback_is_verbatim_with_dollar_patterns() -> None:
    result = expand_template(tpl(card_with(a="[[k|$$]]")), None)
    assert result["a"] == "$"


def test_empty_fallback_is_empty_text() -> None:
    assert expand_template(tpl(card_with(a="[[k|]]")), None)["a"] == ""


def test_missing_key_stays() -> None:
    result = expand_template(tpl(card_with(a="[[nope]]", b="[[x]]")), [{"x": "v"}])
    assert result == {"type": "x", "a": "[[nope]]", "b": "v"}


def test_null_becomes_the_text() -> None:
    result = expand_template(tpl(card_with(a="[[x]]", b="v=[[x]]")), [{"x": None}])
    assert result["a"] == "null"
    assert result["b"] == "v=null"


def test_variable_beats_fallback() -> None:
    assert expand_template(tpl(card_with(a="[[k|d]]")), [{"k": "v"}])["a"] == "v"


def test_caller_beats_default_in_either_order() -> None:
    template = tpl(card_with(a="[[k]]"), default=[{"k": "default"}])
    assert expand_template(template, [{"k": "caller"}])["a"] == "caller"
    template = tpl(card_with(a="[[k]]"), default=[{"j": 1}, {"k": "default"}])
    assert expand_template(template, [{"k": "caller"}, {"j": 2}])["a"] == "caller"
    assert expand_template(tpl(card_with(a="[[k]]"), default=[{"k": "d"}]), None)["a"] == "d"


def test_only_first_key_of_a_variable_is_read() -> None:
    result = expand_template(tpl(card_with(a="[[a]]", b="[[b]]")), [{"a": "1", "b": "2"}])
    assert result["a"] == "1"
    assert result["b"] == "[[b]]"


def test_hyphenated_key_is_not_a_token() -> None:
    result = expand_template(tpl(card_with(a="[[my-key]]")), [{"my-key": "v"}, {"my": "w"}])
    assert result["a"] == "[[my-key]]"


def test_dotted_key_is_literal() -> None:
    result = expand_template(tpl(card_with(a="[[a.b]]", b="[[axb]]")), [{"a.b": "v"}])
    assert result == {"type": "x", "a": "v", "b": "[[axb]]"}


def test_every_occurrence_of_a_string_token_is_replaced() -> None:
    result = expand_template(tpl(card_with(a="[[x]]-[[x]]", b="[[x]]")), [{"x": "v"}])
    assert result["a"] == "v-v"
    assert result["b"] == "v"


def test_replacement_text_is_rescanned_only_by_later_tokens_of_the_original() -> None:
    # Tokens are collected once from the template text. A value that holds another token is
    # resolved only if that token also appears in the template and comes later.
    later = expand_template(tpl(card_with(a="[[x]]", b="[[y]]")), [{"x": "[[y]]"}, {"y": "z"}])
    assert later["a"] == "z"
    earlier = expand_template(tpl(card_with(a="[[y]]", b="[[x]]")), [{"x": "[[y]]"}, {"y": "z"}])
    assert earlier["a"] == "z"
    assert earlier["b"] == "[[y]]"
    absent = expand_template(tpl(card_with(a="[[x]]")), [{"x": "[[y]]"}, {"y": "z"}])
    assert absent["a"] == "[[y]]"


def test_fast_path_returns_the_content_itself() -> None:
    content = card_with(a="plain")
    assert expand_template(tpl(content), None) is content


def test_fast_path_conditions() -> None:
    content = card_with(a="plain")
    # An empty variables list is truthy in JavaScript, so the text path runs and copies.
    out = expand_template(tpl(content), [])
    assert out == content and out is not content
    # A default list, even empty, also leaves the fast path.
    out = expand_template(tpl(content, default=[]), None)
    assert out == content and out is not content
    # A token with a fallback needs resolving even when nothing is supplied.
    assert expand_template(tpl(card_with(a="[[k|f]]")), None)["a"] == "f"


def test_content_precedence_card_then_element_then_row() -> None:
    assert expand_template({"row": {"r": 1}, "element": {"e": 1}}, None) == {"e": 1}
    assert expand_template({"card": None, "row": {"r": 1}}, None) == {"r": 1}


def test_json_text_matches_javascript_stringify() -> None:
    # Non-ASCII stays raw, control characters are escaped, integer keys sort first.
    result = expand_template(
        tpl({"b": "caf\u00e9 \u2028", "2": 1, "1": 2, "t": "[[x]]"}), [{"x": 1}]
    )
    assert list(result) == ["1", "2", "b", "t"]
    assert result["b"] == "caf\u00e9 \u2028"


def test_invalid_variables_are_reported() -> None:
    with pytest.raises(ExpansionError):
        expand_template(tpl(card_with(a="[[x]]")), {"x": 1})  # type: ignore[arg-type]
    with pytest.raises(ExpansionError):
        expand_template(tpl(card_with(a="[[x]]")), ["x"])


# --- lookup --------------------------------------------------------------------------------


def template_card(name: str, marker: str) -> dict[str, Any]:
    return {"type": "custom:decluttering-template", "template": name, "card": {"m": marker}}


def test_lookup_order_across_views_and_sections() -> None:
    dashboard: dict[str, Any] = {
        "decluttering_templates": {"top": {"card": {"m": "root"}}},
        "views": [
            {
                "cards": [template_card("top", "view"), template_card("t", "v1-cards")],
                "sections": [{"cards": [template_card("t", "v1-section")]}],
            },
            {
                "sections": [
                    {"cards": [template_card("t", "v2-section"), template_card("u", "u")]}
                ],
                "cards": [template_card("t", "v2-cards")],
            },
        ],
    }
    top = find_template("top", dashboard)
    assert top is not None and top["card"] == {"m": "root"}
    first = find_template("t", dashboard)
    assert first is not None and first["card"] == {"m": "v1-cards"}
    del dashboard["views"][0]["cards"][1]
    second = find_template("t", dashboard)
    assert second is not None and second["card"] == {"m": "v1-section"}
    del dashboard["views"][0]["sections"]
    third = find_template("t", dashboard)
    assert third is not None and third["card"] == {"m": "v2-cards"}
    assert find_template("nope", dashboard) is None


def test_lookup_ignores_nested_cards_and_other_types() -> None:
    dashboard = {
        "views": [
            {
                "cards": [
                    {"type": "vertical-stack", "cards": [template_card("deep", "x")]},
                    {"type": "custom:decluttering-card", "template": "other"},
                ]
            }
        ]
    }
    assert find_template("deep", dashboard) is None
    assert find_template("other", dashboard) is None


def test_exactly_one_of_card_row_element() -> None:
    for bad in ({"card": {}, "row": {}}, {"default": []}):
        dashboard = {
            "decluttering_templates": {"t": bad},
            "views": [{"cards": [{"type": "custom:decluttering-card", "template": "t"}]}],
        }
        result = expand_dashboard(dashboard)
        assert len(result.errors) == 1
        assert "exactly one" in result.errors[0].reason
    ok = {
        "decluttering_templates": {"t": {"row": {"entity": "[[e]]"}}},
        "views": [
            {
                "cards": [
                    {
                        "type": "custom:decluttering-card",
                        "template": "t",
                        "variables": [{"e": "a.b"}],
                    }
                ]
            }
        ],
    }
    assert expand_dashboard(ok).config["views"][0]["cards"] == [{"entity": "a.b"}]


# --- expand_dashboard ----------------------------------------------------------------------


def dashboard_with(templates: dict[str, Any], *cards: Any) -> dict[str, Any]:
    return {"decluttering_templates": templates, "views": [{"cards": list(cards)}]}


def use(name: str, *variables: Any, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "custom:decluttering-card", "template": name, **extra}
    if variables:
        out["variables"] = list(variables)
    return out


def test_nested_expansion() -> None:
    templates = {
        "outer": {"card": {"type": "vertical-stack", "cards": [use("inner", {"e": "[[e]]"})]}},
        "inner": {"card": {"type": "tile", "entity": "[[e]]"}},
    }
    result = expand_dashboard(dashboard_with(templates, use("outer", {"e": "light.a"})))
    assert result.errors == []
    assert result.config["views"][0]["cards"] == [
        {"type": "vertical-stack", "cards": [{"type": "tile", "entity": "light.a"}]}
    ]


def test_template_whose_content_is_a_card_expands_through_the_chain() -> None:
    templates = {
        "a": {"card": use("b")},
        "b": {"card": {"type": "tile", "entity": "x.y"}},
    }
    result = expand_dashboard(dashboard_with(templates, use("a")))
    assert result.errors == []
    assert result.config["views"][0]["cards"] == [{"type": "tile", "entity": "x.y"}]


def test_cycle_is_refused() -> None:
    templates = {"a": {"card": use("b")}, "b": {"card": use("a")}}
    result = expand_dashboard(dashboard_with(templates, use("a")))
    assert len(result.errors) == 1
    assert "references itself" in result.errors[0].reason
    assert "a -> b -> a" in result.errors[0].reason


def test_self_reference_inside_a_stack_is_refused() -> None:
    templates = {"s": {"card": {"type": "vertical-stack", "cards": [use("s")]}}}
    result = expand_dashboard(dashboard_with(templates, use("s")))
    assert len(result.errors) == 1


def test_repeat_card_is_an_expansion_error() -> None:
    templates = {"t": {"card": {"type": "tile", "entity": "[[e]]"}}}
    plain = use("t", {"e": "a.b"}, repeat={"items": [{"e": "c.d"}]})
    both = use("t", for_each={"area": "x"}, repeat={"items": []})
    result = expand_dashboard(dashboard_with(templates, plain, both))
    assert [e.path for e in result.errors] == ["views[0].cards[0]", "views[0].cards[1]"]
    assert all("repeat" in e.reason and e.template == "t" for e in result.errors)
    assert result.config["views"][0]["cards"] == [plain, both]


def test_for_each_card_is_left_for_the_for_each_slice() -> None:
    templates = {"t": {"card": {"type": "tile", "entity": "[[entity]]"}}}
    card = use("t", for_each={"area": "kitchen"})
    result = expand_dashboard(dashboard_with(templates, card))
    assert result.errors == []
    assert result.config["views"][0]["cards"] == [card]


def test_invalid_json_expansion_keeps_the_card_and_is_recorded() -> None:
    templates = {"t": {"card": {"type": "markdown", "content": "[[s]]"}}}
    card = use("t", {"s": 'a"b'})
    result = expand_dashboard(dashboard_with(templates, card, {"type": "tile"}))
    assert [e.path for e in result.errors] == ["views[0].cards[0]"]
    assert "not valid JSON" in result.errors[0].reason
    assert 'a"b' not in str(result.errors[0])
    assert result.config["views"][0]["cards"] == [card, {"type": "tile"}]


def test_missing_template_and_missing_name_are_recorded() -> None:
    result = expand_dashboard(dashboard_with({}, use("nope"), {"type": "custom:decluttering-card"}))
    assert [e.template for e in result.errors] == ["nope", None]


def test_input_is_not_changed_and_templates_stay() -> None:
    templates = {"t": {"card": {"type": "tile", "entity": "[[e]]"}}}
    config = dashboard_with(templates, use("t", {"e": "a.b"}))
    before = json.dumps(config, sort_keys=True)
    result = expand_dashboard(config)
    assert json.dumps(config, sort_keys=True) == before
    assert result.config["decluttering_templates"] == templates
    assert result.config["decluttering_templates"] is not templates


def test_template_cards_are_not_expanded_in_place() -> None:
    card = {"type": "custom:decluttering-template", "template": "t", "card": use("zzz")}
    result = expand_dashboard({"views": [{"cards": [card]}]})
    assert result.errors == []
    assert result.config["views"][0]["cards"] == [card]


# --- golden --------------------------------------------------------------------------------


def test_golden_expansion_of_the_fixture_tree() -> None:
    config = load_dashboard(FIXTURES / "decluttering", "overview.yaml")
    result = expand_dashboard(config)
    actual = {
        "config": result.config,
        "errors": [
            {"path": e.path, "template": e.template, "reason": e.reason} for e in result.errors
        ],
    }
    golden = json.loads((FIXTURES / "decluttering.golden.json").read_text(encoding="utf-8"))
    assert actual == golden


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0.1, "0.1"),
        (-0.0, "0"),
        (1e21, "1e+21"),
        (1.5e300, "1.5e+300"),
        (123456789.125, "123456789.125"),
        (1e-6, "0.000001"),
        (1.5e-7, "1.5e-7"),
        (100.0, "100"),
    ],
)
def test_floats_print_as_javascript_does(value: float, text: str) -> None:
    result = expand_template(tpl(card_with(a="[[x]]", b="<[[y]]>")), [{"x": value}, {"y": "s"}])
    assert result["a"] == json.loads(text)
    # The text form is what JavaScript prints for the double; check it through a string template.
    assert _js_number(value) == text


def test_json_nan_and_infinity_are_not_accepted_back() -> None:
    for bare in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ExpansionError):
            expand_template(tpl({"a": "[[s]]"}), [{"s": f'","b":{bare},"c":"'}])


def test_integer_keys_added_by_text_come_first_as_in_json_parse() -> None:
    result = expand_template(tpl({"a": "[[s]]"}), [{"s": '","7":1,"c":"'}])
    assert list(result) == ["7", "a", "c"]


def test_non_string_keys_are_named_as_javascript_names_them() -> None:
    # True and 1.0 are one key in Python (equal hashes), so 2.0 stands in for the float key.
    result = expand_template({"card": {True: 1, 2.0: 2}}, [{"x": "y"}])
    assert list(result.items()) == [("2", 2), ("true", 1)]
    assert expand_template({"card": {None: "[[k]]"}}, [{"k": "v"}]) == {"null": "v"}


def test_dates_from_yaml_are_iso_text() -> None:
    day = datetime.date(2026, 12, 13)
    moment = datetime.datetime(2026, 12, 13, 8, 30, tzinfo=datetime.UTC)
    result = expand_template(tpl({"d": day, "t": moment, "s": "[[v]]"}), [{"v": day}])
    assert result == {"d": "2026-12-13", "t": "2026-12-13T08:30:00+00:00", "s": "2026-12-13"}


def _deep(levels: int) -> list[Any]:
    node: list[Any] = []
    for _ in range(levels):
        node = [node]
    return node


def test_deeply_nested_value_is_one_error_record() -> None:
    card = {"type": "custom:decluttering-card", "template": "t", "variables": [{"v": _deep(5000)}]}
    result = expand_dashboard(dashboard_with({"t": {"card": {"a": "[[v]]"}}}, card, {"k": 1}))
    assert [(e.path, e.template, e.reason) for e in result.errors] == [
        ("views[0].cards[0]", "t", "template is nested too deeply")
    ]
    assert result.config["views"][0]["cards"][1] == {"k": 1}


def test_deeply_nested_expansion_is_one_error_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(decluttering, "expand_template", lambda *_: _deep(5000))
    card = {"type": "custom:decluttering-card", "template": "t"}
    result = expand_dashboard(dashboard_with({"t": {"card": {}}}, card))
    assert [e.reason for e in result.errors] == ["template is nested too deeply"]
    assert result.config["views"][0]["cards"] == [card]


def test_deep_template_body_is_one_error_record() -> None:
    deep = _deep(5000)
    config = {"decluttering_templates": {"t": {"card": deep}, "u": {"card": {"a": 1}}}}
    result = expand_dashboard(config)
    assert [(e.path, e.template, e.reason) for e in result.errors] == [
        ("decluttering_templates.t", "t", "template is nested too deeply")
    ]
    assert result.config["decluttering_templates"]["t"]["card"] is deep
    assert result.config["decluttering_templates"]["u"] == {"card": {"a": 1}}


def test_deep_plain_card_is_one_error_record() -> None:
    deep = _deep(5000)
    result = expand_dashboard(dashboard_with({}, {"type": "x", "a": deep}, {"k": 1}))
    assert [(e.path, e.template, e.reason) for e in result.errors] == [
        ("views[0].cards[0]", None, "template is nested too deeply")
    ]
    assert result.config["views"][0]["cards"][0]["a"] is deep
    assert result.config["views"][0]["cards"][1] == {"k": 1}


def test_deep_top_level_value_is_one_error_record() -> None:
    deep = _deep(5000)
    result = expand_dashboard({"views": deep, "title": "t"})
    assert [(e.path, e.reason) for e in result.errors] == [
        ("views", "template is nested too deeply")
    ]
    assert result.config == {"views": deep, "title": "t"}
