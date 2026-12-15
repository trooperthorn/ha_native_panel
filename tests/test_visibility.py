"""Visibility evaluator tables (GUI-DESIGN.md E12), each run on the raw and the frozen form."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from hapanel.engine import visibility
from hapanel.engine.ha.store import EntityState, EntityStore, _freeze
from hapanel.engine.importer.cards import clean_visibility
from hapanel.engine.visibility import EvalContext, evaluate, js_number

BIG = 10**400

CTX = EvalContext(viewport_width=800, user_id="u1")


def make_store() -> EntityStore:
    store = EntityStore()
    for state in (
        EntityState("light.a", "on", {"brightness": 200, "mode": None, "tags": ["x", "y"]}),
        EntityState("light.b", "off"),
        EntityState("sensor.t", "21.5", {"max": "30", "empty": ""}),
        EntityState("sensor.lim", "20"),
        EntityState("sensor.bad", "unavailable"),
        EntityState("sensor.blank", ""),
        EntityState("sensor.nan", "nan"),
        EntityState("sensor.under", "1_0"),
        EntityState("input_select.mode", "on"),
    ):
        store._set(state)
    return store


STORE = make_store()


@pytest.fixture(autouse=True)
def _reset_log_once() -> None:
    visibility._logged.clear()


def forms(conditions: list[Any]) -> list[Any]:
    frozen, unknown = clean_visibility(conditions, "visibility")
    assert not unknown
    return [conditions, frozen]


def check(conditions: list[Any], expected: bool, host: str | None = None,
          ctx: EvalContext = CTX) -> None:
    for form in forms(conditions):
        assert evaluate(form, host, STORE, ctx) is expected, form


def st(entity: str | None, **kw: Any) -> dict[str, Any]:
    cond: dict[str, Any] = {"condition": "state", **kw}
    if entity is not None:
        cond["entity"] = entity
    return cond


STATE_CASES = [
    (st("light.a", state="on"), True),
    (st("light.a", state="off"), False),
    (st("light.a", state=["off", "on"]), True),
    (st("light.a", state=["off", "dim"]), False),
    (st("light.missing", state="unknown"), True),
    (st("light.missing", state="on"), False),
    (st("light.a", attribute="mode", state="unknown"), True),  # null attribute
    (st("light.a", attribute="nope", state="unknown"), True),  # absent attribute
    (st("light.a", attribute="brightness", state=200), True),
    (st("light.a", attribute="brightness", state=100), False),
    (st("light.a", attribute="tags", state="x"), False),
    (st("light.a", state="input_select.mode"), True),  # entity id: that entity's state
    (st("light.b", state="input_select.mode"), False),
    (st("light.b", state="light.nowhere"), False),  # not a known entity, literal only
    (st("light.a", state=["off", "input_select.mode"]), True),
    (st("light.a", state="on", state_not="on"), True),  # state wins over state_not
    (st("light.a", state="off", state_not="off"), False),
    (st("light.a"), False),  # neither key
    (st("light.a", state=None), False),
    (st("light.a", entity_id="light.b", state="on"), True),  # entity wins over entity_id
    ({"condition": "state", "entity_id": "light.b", "state": "off"}, True),
    (st(None, state="on"), False),  # no entity, no host: unknown
    (st(None, state="unknown"), True),
]


@pytest.mark.parametrize(("cond", "expected"), STATE_CASES)
def test_state(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


def test_state_falls_back_to_host() -> None:
    check([st(None, state="on")], True, host="light.a")
    check([st(None, state="on")], False, host="light.b")
    check([st(None, state="unknown")], True, host=None)


STATE_NOT_CASES = [
    (st("light.a", state_not="off"), True),
    (st("light.a", state_not="on"), False),
    (st("light.a", state_not=["off", "on"]), False),
    (st("light.a", state_not=["off", "dim"]), True),
    (st("light.missing", state_not="unknown"), False),
    (st("light.missing", state_not="on"), True),
    (st("light.a", attribute="mode", state_not="unknown"), False),
    (st("light.a", state_not="input_select.mode"), False),
    (st("light.b", state_not="input_select.mode"), True),
    (st(None, state_not="unknown"), False),
]


@pytest.mark.parametrize(("cond", "expected"), STATE_NOT_CASES)
def test_state_not(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


LEGACY_CASES = [
    ({"entity": "light.a", "state": "on"}, True),
    ({"entity": "light.a", "state": "off"}, False),
    ({"entity": "light.a", "state_not": "off"}, True),
    ({"entity": "light.a", "state_not": "on"}, False),
    ({"entity": "light.missing", "state": "unknown"}, True),
    ({"entity": "light.a", "state": "on", "state_not": "on"}, True),
    ({"entity": "light.a"}, False),  # neither key is false
    ({"entity": "light.a", "state": None}, False),
    ({}, False),
    ({"state": "unknown"}, True),  # no entity, no host: unknown
    ({"state": "on"}, False),
]


@pytest.mark.parametrize(("cond", "expected"), LEGACY_CASES)
def test_legacy(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


def test_legacy_without_entity_reads_host() -> None:
    check([{"state": "on"}], True, host="light.a")
    check([{"state_not": "on"}], True, host="light.b")
    check([{"entity": "light.a"}, F], False)  # false, not visible-by-fallback


def num(entity: str, **kw: Any) -> dict[str, Any]:
    return {"condition": "numeric_state", "entity": entity, **kw}


NUMERIC_CASES = [
    (num("sensor.t", above=21), True),
    (num("sensor.t", above=21.5), False),  # strict
    (num("sensor.t", below=21.5), False),  # strict
    (num("sensor.t", below=22), True),
    (num("sensor.t", above=21, below=22), True),
    (num("sensor.t", above=21, below=21.5), False),
    (num("sensor.t", above="21"), True),  # numeric string
    (num("sensor.t", above="21.5"), False),
    (num("sensor.t", above="sensor.lim"), True),  # limit from another entity
    (num("sensor.t", below="sensor.lim"), False),
    (num("sensor.t", above="sensor.bad"), True),  # limit entity not numeric: ignored
    (num("sensor.t", above="sensor.missing"), True),
    (num("sensor.t", above="abc"), True),  # non-numeric limit: ignored
    (num("sensor.t", below="nan"), True),
    (num("sensor.t", above="1_0"), True),  # no underscores: ignored, not 10
    (num("sensor.t", above="sensor.under"), True),
    (num("sensor.t"), True),
    (num("sensor.missing", above=1), False),
    (num("sensor.bad", above=1), False),  # non-numeric value
    (num("sensor.nan", below=1000), False),
    (num("sensor.under", below=1000), False),
    (num("sensor.blank", below=1), True),  # empty string is 0
    (num("sensor.blank", above=-1), True),
    (num("sensor.blank", above=0), False),
    (num("sensor.t", attribute="max", below=31), True),
    (num("sensor.t", attribute="max", above=30), False),
    (num("sensor.t", attribute="empty", below=1), True),  # empty attribute is 0
    (num("sensor.t", attribute="nope", below=1000), False),  # missing attribute
    (num("light.a", attribute="mode", below=1000), False),  # null attribute
    (num("light.a", attribute="brightness", above=199), True),
    (num("light.a", attribute="brightness", above=200), False),
    (num("sensor.t", above="0x10"), True),  # JS Number accepts hex
    (num("sensor.t", above=" 21 "), True),  # and trims whitespace
    (num("sensor.t", below="Infinity"), True),
    (num("sensor.t", above="Infinity"), False),
    (num("sensor.t", above=True), True),  # Number(true) is 1
]


@pytest.mark.parametrize(("cond", "expected"), NUMERIC_CASES)
def test_numeric_state(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


def test_numeric_state_host_fallback() -> None:
    cond = {"condition": "numeric_state", "above": 20}
    check([cond], True, host="sensor.t")
    check([cond], False, host=None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", 0.0), ("  ", 0.0), ("12", 12.0), ("-1.5e2", -150.0), (".5", 0.5), ("5.", 5.0),
        ("0x1f", 31.0), ("0b11", 3.0), ("0o7", 7.0), ("-0x1", None), ("1_0", None),
        ("nan", None), ("NaN", None), ("inf", None), ("Infinity", float("inf")),
        ("-Infinity", float("-inf")), ("1e", None), ("1 2", None), ("\u0661", None),
        (None, None), ([1], None), (True, 1.0), (3, 3.0), (float("nan"), None),
    ],
)
def test_js_number(raw: Any, expected: float | None) -> None:
    assert js_number(raw) == expected


T = st("light.a", state="on")
F = st("light.a", state="off")

AND_CASES = [
    ({"condition": "and", "conditions": [T, T]}, True),
    ({"condition": "and", "conditions": [T, F]}, False),
    ({"condition": "and", "conditions": []}, True),
    ({"condition": "and", "conditions": T}, True),  # one map
    ({"condition": "and", "conditions": F}, False),
    ({"condition": "and"}, True),  # missing conditions
]
OR_CASES = [
    ({"condition": "or", "conditions": [F, T]}, True),
    ({"condition": "or", "conditions": [F, F]}, False),
    ({"condition": "or", "conditions": []}, False),
    ({"condition": "or", "conditions": T}, True),
    ({"condition": "or", "conditions": F}, False),
    ({"condition": "or"}, True),
]
NOT_CASES = [
    ({"condition": "not", "conditions": [F]}, True),
    ({"condition": "not", "conditions": [T]}, False),
    ({"condition": "not", "conditions": [T, F]}, True),  # negates the AND
    ({"condition": "not", "conditions": [T, T]}, False),
    ({"condition": "not", "conditions": T}, False),
    ({"condition": "not", "conditions": F}, True),
    ({"condition": "not"}, True),
]


@pytest.mark.parametrize(("cond", "expected"), AND_CASES)
def test_and(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


@pytest.mark.parametrize(("cond", "expected"), OR_CASES)
def test_or(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


@pytest.mark.parametrize(("cond", "expected"), NOT_CASES)
def test_not(cond: dict[str, Any], expected: bool) -> None:
    check([cond], expected)


def test_nested_logic() -> None:
    nested = {
        "condition": "or",
        "conditions": [
            {"condition": "and", "conditions": [T, {"condition": "not", "conditions": [T]}]},
            {"condition": "not", "conditions": [{"condition": "or", "conditions": [F, F]}]},
        ],
    }
    check([nested], True)
    # One level deeper than the importer schema keeps, so only the raw and _freeze forms.
    negated = [{"condition": "not", "conditions": [nested]}]
    for form in (negated, _freeze(negated)):
        assert evaluate(form, None, STORE, CTX) is False


def test_top_level_list_is_an_and() -> None:
    check([T, T], True)
    check([T, F], False)
    check([], True)
    assert evaluate((), None, STORE, CTX) is True
    assert evaluate(None, None, STORE, CTX) is True


def scr(query: Any) -> dict[str, Any]:
    return {"condition": "screen", "media_query": query}


SCREEN_CASES = [
    ("(min-width: 800px)", 800, True),  # inclusive
    ("(min-width: 801px)", 800, False),
    ("(max-width: 800px)", 800, True),
    ("(max-width: 799px)", 800, False),
    ("(min-width:700px) and (max-width:900px)", 800, True),
    ("(min-width: 700px) AND (max-width: 750px)", 800, False),
    ("screen and (min-width: 700px)", 800, True),
    ("all and (max-width: 700px) and (min-width: 100px)", 800, False),
    ("( MIN-WIDTH : 700.5px )", 800, True),
    ("(min-width: 700px)", 699.9, False),
]


@pytest.mark.parametrize(("query", "width", "expected"), SCREEN_CASES)
def test_screen(query: str, width: float, expected: bool) -> None:
    check([scr(query)], expected, ctx=EvalContext(width, None))


@pytest.mark.parametrize(
    "query",
    ["(prefers-color-scheme: dark)", "(orientation: landscape)", "(min-width: 10em)",
     "(min-height: 10px)", "print", "screen", "", "(min-width: 10px) or (max-width: 5px)",
     "not (min-width: 10px)", "(min-width: 10px", 5, None],
)
def test_screen_other_features_stay_visible(query: Any) -> None:
    cond = {"condition": "screen"}
    if query is not None:
        cond["media_query"] = query
    frozen, _ = clean_visibility([cond], "visibility")
    for form in ([cond], frozen):
        assert evaluate(form, None, STORE, EvalContext(1, None)) is True


def usr(*ids: str) -> dict[str, Any]:
    return {"condition": "user", "users": list(ids)}


USER_CASES = [
    (usr("u1"), "u1", True),
    (usr("u0", "u1"), "u1", True),
    (usr("u0"), "u1", False),
    (usr(), "u1", False),
    (usr("u1"), None, False),
    (usr(""), None, False),
]


@pytest.mark.parametrize(("cond", "user_id", "expected"), USER_CASES)
def test_user(cond: dict[str, Any], user_id: str | None, expected: bool) -> None:
    check([cond], expected, ctx=EvalContext(800, user_id))


def test_user_without_list_stays_visible() -> None:
    assert evaluate([{"condition": "user"}], None, STORE, CTX) is True


UNSUPPORTED_CASES = [
    {"condition": "time", "after": "08:00", "before": "09:00"},
    {"condition": "view_columns", "min": 2},
    {"condition": "template", "value_template": "{{ false }}"},
    {"condition": "sun", "after": "sunset"},
    {"condition": "zone", "entity": "person.x", "zone": "zone.home"},
    {"condition": "device"},
    {"condition": "location"},
    {"condition": "made_up"},
]


@pytest.mark.parametrize("cond", UNSUPPORTED_CASES)
def test_unsupported_keeps_card_visible(cond: dict[str, Any]) -> None:
    frozen, _ = clean_visibility([cond], "visibility")  # may drop unlisted keys
    for form in ([cond], frozen):
        assert evaluate(form, None, STORE, CTX) is True
        # The whole list is visible, even next to a condition that is false.
        assert evaluate([F, *_as_list(form)], None, STORE, CTX) is True


def _as_list(form: Any) -> list[Any]:
    return list(form)


def test_unsupported_inside_logic_stays_visible() -> None:
    bad = {"condition": "time", "after": "08:00"}
    for cond in (
        {"condition": "not", "conditions": [bad]},
        {"condition": "not", "conditions": [T, bad]},
        {"condition": "and", "conditions": [F, bad]},
        {"condition": "or", "conditions": [T, bad]},  # no short circuit: still unsupported
        {"condition": "or", "conditions": [F, {"condition": "not", "conditions": bad}]},
    ):
        for form in forms([cond]):
            assert evaluate([F, *form], None, STORE, CTX) is True, cond


def test_malformed_conditions_stay_visible() -> None:
    for bad in ("text", 5, None, {"condition": 5}, {}.get("x")):
        assert evaluate([F, bad], None, STORE, CTX) is True


def test_repr_hides_user_id() -> None:
    ctx = EvalContext(800, "made-up-id")
    assert "made-up-id" not in repr(ctx)
    assert "made-up-id" not in str(ctx)


def test_state_true_does_not_match_one() -> None:
    store = EntityStore()
    store._set(EntityState("light.n", "on", {"flag": 1, "ok": True}))
    for cond, expected in (
        (st("light.n", attribute="flag", state=True), False),
        (st("light.n", attribute="flag", state=1), True),
        (st("light.n", attribute="ok", state=True), True),
        (st("light.n", attribute="ok", state=1), False),
        (st("light.n", attribute="flag", state_not=True), True),
    ):
        for form in forms([cond]):
            assert evaluate(form, None, store, CTX) is expected, cond


def test_huge_int_is_infinity_not_an_error() -> None:
    assert js_number(BIG) == float("inf")
    assert js_number(-BIG) == float("-inf")
    check([num("sensor.t", below=BIG)], True)
    check([num("sensor.t", above=BIG)], False)
    store = EntityStore()
    store._set(EntityState("sensor.h", "1", {"big": BIG}))
    cond = num("sensor.h", attribute="big", above=5)
    assert evaluate([cond], None, store, CTX) is True


def nest(depth: int) -> dict[str, Any]:
    cond: dict[str, Any] = T
    for _ in range(depth):
        cond = {"condition": "not", "conditions": [cond]}
    return cond


def test_depth_bound() -> None:
    # Within the bound the logic is evaluated; past it the card stays visible.
    ok = nest(visibility.MAX_DEPTH)
    assert evaluate([ok], None, STORE, CTX) is (visibility.MAX_DEPTH % 2 == 0)
    deep = nest(visibility.MAX_DEPTH + 1)
    assert evaluate([deep], None, STORE, CTX) is True
    assert evaluate([F, deep], None, STORE, CTX) is True
    assert evaluate([F, _freeze(deep)], None, STORE, CTX) is True


def test_logs_kind_once_and_never_a_value(caplog: pytest.LogCaptureFixture) -> None:
    secret = "SECRET-VALUE-123"
    conds = [
        {"condition": "template", "value_template": secret},
        {"condition": secret, "entity": secret},
        {"condition": "time", "after": secret},
        {"condition": "screen", "media_query": secret},
    ]
    with caplog.at_level(logging.DEBUG, logger="hapanel.engine.visibility"):
        for _ in range(3):
            for cond in conds:
                evaluate([cond], None, STORE, CTX)
    text = caplog.text
    assert secret not in text
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 4
    for kind in ("template", "unknown", "time", "screen"):
        assert sum(f"kind {kind} " in m for m in messages) == 1


def test_supported_evaluation_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="hapanel.engine.visibility"):
        evaluate([T, num("sensor.t", above=1), scr("(min-width: 1px)"), usr("u1")],
                 None, STORE, CTX)
    assert caplog.records == []


def test_the_decimal_pattern_has_one_way_to_match_a_digit_run() -> None:
    # Two adjacent digit runs around an optional dot made a long attribute value quadratic.
    assert "[0-9]+\\.?[0-9]*" not in visibility._DECIMAL.pattern
    assert js_number("1" * 100_000 + "x") is None
    assert [js_number(t) for t in ("1.", "1.5", ".5", "-2e3", "12")] == [1.0, 1.5, 0.5, -2e3, 12.0]
