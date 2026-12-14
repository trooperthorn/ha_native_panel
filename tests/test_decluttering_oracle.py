"""Parity of the Python decluttering port with the fork's real engine run under Node (PLAN.md 5.2).

tools/oracle/declutter_oracle.mjs imports the fork's template-engine.ts from DECLUTTERING_SRC;
this module feeds it the cases of tests/fixtures/decluttering_cases.json and the templates of the
decluttering fixture tree, and requires the same result for every one, including the same error
for text that is not valid JSON once expanded. `for_each` cases build the match variables in
Python and give the oracle `[...match variables, ...config variables]` as decluttering-card.ts
does; a case whose supplied values hold a character that is significant to the text engine
(a quote, a backslash, a control character or a `$` replacement pattern) asserts the structural
difference that PLAN.md 5.2 expects instead. Locally the tests skip with a reason when node or
DECLUTTERING_SRC is missing; with CI=true they fail. The nightly property tests run the same
comparison on generated input.
"""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.decluttering import (
    ExpansionError,
    expand_template,
    find_template,
    thing_type,
)
from hapanel.engine.importer.for_each import expand_for_each, match_entities
from hapanel.engine.importer.yaml_loader import load_dashboard

ROOT = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
ORACLE = ROOT / "tools" / "oracle" / "declutter_oracle.mjs"
HOOK = ROOT / "tools" / "oracle" / "ts_types_hook.mjs"
TIMEOUT_SECONDS = 60

OK = "ok"
ERROR = "error"
Outcome = tuple[str, str]  # ("ok", canonical JSON) or ("error", "")


def _unavailable(reason: str) -> Any:
    """Skip locally; fail when CI=true, so a CI run can never pass without the oracle."""
    if os.environ.get("CI") == "true":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


def locate_oracle() -> tuple[str, Path]:
    """The node executable and the fork's src directory, or skip/fail with the reason."""
    node = shutil.which("node")
    if node is None:
        _unavailable("node is not on PATH")
    src = os.environ.get("DECLUTTERING_SRC")
    if not src:
        _unavailable("DECLUTTERING_SRC is not set")
    source = Path(src)
    if not (source / "template-engine.ts").is_file():
        _unavailable(f"DECLUTTERING_SRC has no template-engine.ts: {source}")
    return str(node), source


def run_oracle(cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One Node process for all cases; returns {ok: value} or {error: message} for each."""
    node, source = locate_oracle()
    payload = [
        {key: case[key] for key in ("template", "variables") if key in case} for case in cases
    ]
    # A minimal environment: the child needs no token or other variable of the caller's shell.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env["DECLUTTERING_SRC"] = str(source)
    proc = subprocess.run(  # noqa: S603  (fixed argument list, no shell, no network)
        [
            node,
            "--disable-warning=MODULE_TYPELESS_PACKAGE_JSON",
            "--import",
            HOOK.as_uri(),
            str(ORACLE),
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=TIMEOUT_SECONDS,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    results: list[dict[str, Any]] = json.loads(proc.stdout)
    assert len(results) == len(cases)
    return results


def _as_javascript(value: Any) -> Any:
    """JavaScript has one number type, a double: 2.0, 2 and 2**60 + 1 are doubles there."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, list):
        return [_as_javascript(item) for item in value]
    if isinstance(value, dict):
        return {key: _as_javascript(item) for key, item in value.items()}
    return value


def canon(value: Any) -> str:
    """Key order matters, so the text is compared, not the dicts."""
    return json.dumps(_as_javascript(value), ensure_ascii=True)


def oracle_outcome(result: Mapping[str, Any]) -> Outcome:
    return (OK, canon(result["ok"])) if "ok" in result else (ERROR, "")


def python_outcome(template: Mapping[str, Any], variables: Any) -> Outcome:
    try:
        return OK, canon(expand_template(template, variables))
    except ExpansionError:
        return ERROR, ""


def _load_fixture() -> dict[str, Any]:
    data = json.loads((FIXTURES / "decluttering_cases.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


FIXTURE = _load_fixture()
CASES: list[dict[str, Any]] = FIXTURE["cases"]
FOR_EACH_CASES: list[dict[str, Any]] = FIXTURE["for_each"]
KNOWN_DIFFERENCES: list[dict[str, Any]] = FIXTURE["known_differences"]


@pytest.fixture(scope="module")
def parity_results() -> list[dict[str, Any]]:
    return run_oracle(CASES)


# --- skip path ---------------------------------------------------------------------------------


def test_missing_node_skips_locally(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception, match="node is not on PATH"):
        locate_oracle()


def test_missing_node_fails_in_ci(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="node is not on PATH"):
        locate_oracle()


def test_missing_source_skips_locally_and_fails_in_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    if shutil.which("node") is None:
        pytest.skip("needs node on PATH to reach the source check")
    monkeypatch.delenv("DECLUTTERING_SRC", raising=False)
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception, match="DECLUTTERING_SRC is not set"):
        locate_oracle()
    monkeypatch.setenv("DECLUTTERING_SRC", str(tmp_path))
    with pytest.raises(pytest.skip.Exception, match="no template-engine.ts"):
        locate_oracle()
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="no template-engine.ts"):
        locate_oracle()


# --- parity ------------------------------------------------------------------------------------


def test_fixture_has_the_cases() -> None:
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    assert len(CASES) >= 80
    assert any(case["for_each"] == {} for case in FOR_EACH_CASES)


def test_parity_cases_have_zero_diffs(parity_results: list[dict[str, Any]]) -> None:
    diffs = []
    for case, result in zip(CASES, parity_results, strict=True):
        expected = oracle_outcome(result)
        actual = python_outcome(case["template"], case.get("variables"))
        if actual != expected:
            diffs.append(f"{case['id']}: python {actual} oracle {expected} {result}")
    assert diffs == []


def test_parity_cases_include_both_outcomes(parity_results: list[dict[str, Any]]) -> None:
    kinds = {oracle_outcome(result)[0] for result in parity_results}
    assert kinds == {OK, ERROR}


def test_known_differences_are_pinned() -> None:
    """Differences the port keeps on purpose, outside the zero-diff table, stay as recorded."""
    results = run_oracle(KNOWN_DIFFERENCES)
    for case, result in zip(KNOWN_DIFFERENCES, results, strict=True):
        assert oracle_outcome(result)[0] == case["oracle"], (case["id"], result)
        actual = python_outcome(case["template"], case.get("variables"))
        assert actual[0] == case["python"], (case["id"], actual)


def _declutter_cards(node: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(node, list):
        for item in node:
            yield from _declutter_cards(item)
    elif isinstance(node, Mapping):
        if node.get("type") == "custom:decluttering-card":
            yield node
        for value in node.values():
            yield from _declutter_cards(value)


def test_fixture_tree_templates_have_zero_diffs() -> None:
    config = load_dashboard(FIXTURES / "decluttering", "overview.yaml")
    cases: list[dict[str, Any]] = []
    for card in _declutter_cards(config):
        template = find_template(str(card.get("template")), config)
        if template is None or thing_type(template) is None:
            continue
        case: dict[str, Any] = {"template": template, "name": card["template"]}
        if card.get("variables"):
            case["variables"] = card["variables"]
        cases.append(case)
    assert len(cases) >= 6
    results = run_oracle(cases)
    diffs = [
        f"{case['name']}: python {python_outcome(case['template'], case.get('variables'))}"
        f" oracle {oracle_outcome(result)}"
        for case, result in zip(cases, results, strict=True)
        if python_outcome(case["template"], case.get("variables")) != oracle_outcome(result)
    ]
    assert diffs == []


# --- for_each ----------------------------------------------------------------------------------

_TEXT_SIGNIFICANT = re.compile(r"[\"\\\x00-\x1f]|\$[$&`']")


def significant(text: str) -> bool:
    """Text the text engine does not escape or reads as a pattern (a quote, `\\`, `$$`, `$&`)."""
    return _TEXT_SIGNIFICANT.search(text) is not None


def config_strings(case: Mapping[str, Any]) -> list[str]:
    """String values the card's own variables supply; the text engine reads them as text too."""
    return [
        value
        for variable in case.get("variables") or []
        if isinstance(variable, Mapping)
        for value in variable.values()
        if isinstance(value, str)
    ]


def build_for_each(case: Mapping[str, Any]) -> tuple[list[Any], list[dict[str, Any]], list[Any]]:
    """The structural cards, and the oracle cases Python builds from the same matches."""
    registries = Registries.from_payloads(**case["registries"])
    states = {
        item["entity_id"]: EntityState(item["entity_id"], item["state"], item["attributes"])
        for item in case["states"]
    }
    spec = case["for_each"]
    matches = match_entities(spec, registries, states)
    expansion = expand_for_each(spec, case["template"], registries, states, case.get("variables"))
    assert [card.entity_id for card in expansion.cards] == [m.entity_id for m in matches]
    oracle_cases = [
        {
            "template": case["template"],
            # decluttering-card.ts:242-243 merges the match variables before the card's own.
            "variables": [
                *({key: value} for key, value in match.variables.items()),
                *(case.get("variables") or []),
            ],
        }
        for match in matches
    ]
    return matches, oracle_cases, list(expansion.cards)


@pytest.fixture(scope="module")
def for_each_runs() -> list[tuple[Any, list[Any], list[Any], list[dict[str, Any]]]]:
    built = [build_for_each(case) for case in FOR_EACH_CASES]
    flat = [oracle_case for _, oracle_cases, _ in built for oracle_case in oracle_cases]
    results = iter(run_oracle(flat))
    return [
        (matches, oracle_cases, cards, [next(results) for _ in oracle_cases])
        for matches, oracle_cases, cards in built
    ]


def test_for_each_cases_match_or_differ_as_expected(
    for_each_runs: list[tuple[Any, list[Any], list[Any], list[dict[str, Any]]]],
) -> None:
    problems = []
    checked = differing = 0
    for case, (matches, _oracle_cases, cards, results) in zip(
        FOR_EACH_CASES, for_each_runs, strict=True
    ):
        expected_diff: dict[str, str] = case.get("expect_diff", {})
        config_significant = any(significant(value) for value in config_strings(case))
        flagged = {
            match.entity_id
            for match in matches
            if config_significant or any(significant(value) for value in match.variables.values())
        }
        if flagged != set(expected_diff):
            problems.append(f"{case['id']}: significant {sorted(flagged)} != {expected_diff}")
        # Known differences with no significant value: a token in a map key, `$&` in a fallback.
        expected_diff = {**expected_diff, **case.get("known_diff", {})}
        for match, card, result in zip(matches, cards, results, strict=True):
            checked += 1
            structural = canon(card.config)
            kind = expected_diff.get(match.entity_id)
            if kind is None:
                if oracle_outcome(result) != (OK, structural):
                    problems.append(f"{case['id']} {match.entity_id}: {result} vs {structural}")
            elif kind == "error":
                differing += 1
                if "error" not in result:
                    problems.append(f"{case['id']} {match.entity_id}: oracle should fail")
            else:
                differing += 1
                if "ok" not in result or canon(result["ok"]) == structural:
                    problems.append(f"{case['id']} {match.entity_id}: oracle should differ")
    assert problems == []
    assert checked >= 20
    assert differing >= 5


def test_expected_diffs_name_both_kinds() -> None:
    kinds = {kind for case in FOR_EACH_CASES for kind in case.get("expect_diff", {}).values()}
    assert kinds == {"error", "differs"}
    assert sum("known_diff" in case for case in FOR_EACH_CASES) >= 2


# --- nightly property tests --------------------------------------------------------------------

_ALPHABET = 'ab.[]|x $\\"-_\u00e9\n1'
_text = st.text(alphabet=_ALPHABET, max_size=12)
_key = st.sampled_from(["a", "b", "c", "d.e"])


def _tokens(fallback_alphabet: str) -> st.SearchStrategy[str]:
    return st.builds(
        lambda key, fallback: f"[[{key}]]" if fallback is None else f"[[{key}|{fallback}]]",
        _key,
        st.none() | st.text(alphabet=fallback_alphabet, max_size=4),
    )


_token = _tokens("xy $&1")
_piece = _text | _token
_string = st.lists(_piece, max_size=4).map("".join)
_scalar = (
    st.none()
    | st.booleans()
    | st.integers(-(2**40), 2**40)
    | st.floats(allow_nan=False, allow_infinity=False, width=32)
    | _text
)
_value = st.recursive(
    _scalar,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_key, inner, max_size=3),
    max_leaves=6,
)
_content = st.recursive(
    _string,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_key | _token, inner, max_size=3),
    max_leaves=8,
)
# The structural expander leaves tokens in map keys alone and takes a fallback literally, where
# the text engine reads `$&` in it as a pattern; both are known differences (C17).
_plain_string = st.lists(_text | _tokens("xy 1"), max_size=4).map("".join)
_plain_content = st.recursive(
    _plain_string,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_key, inner, max_size=3),
    max_leaves=8,
)
_variables = st.lists(st.dictionaries(_key, _value, min_size=1, max_size=1), max_size=4)
_text_case = st.fixed_dictionaries(
    {
        "template": st.fixed_dictionaries(
            {"card": st.dictionaries(_key, _content, min_size=1, max_size=3)},
            optional={"default": _variables},
        ),
    },
    optional={"variables": _variables},
)
_NIGHTLY = settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


@pytest.mark.nightly
@_NIGHTLY
@given(cases=st.lists(_text_case, min_size=1, max_size=25))
def test_nightly_text_engine_parity(cases: list[dict[str, Any]]) -> None:
    """The two text engines agree on any template and variables, errors included."""
    results = run_oracle(cases)
    for case, result in zip(cases, results, strict=True):
        assert python_outcome(case["template"], case.get("variables")) == oracle_outcome(result), (
            case,
            result,
        )


_name = st.text(alphabet=_ALPHABET, min_size=1, max_size=10)


@pytest.mark.nightly
@_NIGHTLY
@given(
    names=st.lists(_name, min_size=1, max_size=12),
    content=st.dictionaries(_key, _plain_content, min_size=1, max_size=3),
    variables=_variables,
)
def test_nightly_for_each_parity(
    names: list[str], content: dict[str, Any], variables: list[Any]
) -> None:
    """For_each values with no significant character give the oracle's result; others only run."""
    template = {"card": {**content, "n": "[[name]]", "e": "[[entity]]"}}
    entities = [{"entity_id": f"light.e{i}", "name": name} for i, name in enumerate(names)]
    case = {
        "for_each": {},
        "template": template,
        "variables": variables,
        "registries": {"entities": entities},
        "states": [
            {"entity_id": e["entity_id"], "state": "on", "attributes": {}} for e in entities
        ],
    }
    try:
        matches, oracle_cases, cards = build_for_each(case)
    except ExpansionError:
        # The one documented rejection: a token in a longer string given a value that is not a
        # string. Anything else the fork accepts would be a real difference.
        values = [v for variable in variables for v in variable.values()]
        assert any(v is not None and not isinstance(v, str) for v in values), case
        return
    results = run_oracle(oracle_cases)
    for match, card, result in zip(matches, cards, results, strict=True):
        supplied = [*match.variables.values(), *config_strings(case)]
        if not any(significant(value) for value in supplied):
            assert oracle_outcome(result) == (OK, canon(card.config)), (case, result)
