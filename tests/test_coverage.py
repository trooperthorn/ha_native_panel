"""The coverage report, the U23 counting rules, the ratchet and the card-mod fingerprint."""

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.coverage import (
    UNSET_FINGERPRINT,
    FingerprintError,
    build_report,
    card_mod_fingerprint,
    compare_fingerprint,
    coverage_rows,
    load_theme,
    ratchet,
    read_recorded_fingerprint,
    read_report,
    write_report,
)
from hapanel.engine.importer.decluttering import expand_dashboard
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model

SENTINEL_KEY = "SENTINEL-KEY-VALUE-7731"
SENTINEL_TYPE = "SENTINEL-TYPE-VALUE-7732"
SENTINEL_TEMPLATE = "SENTINEL-TEMPLATE-7733"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ("lock.orphan",)
    pin_entities: tuple[str, ...] = ()


INPUTS = PolicyInputs(_Actions())
REGS = Registries.from_payloads(
    entities=[
        {"entity_id": "light.f1", "name": "F One", "area_id": "kitchen"},
        {"entity_id": "light.f2", "name": "F Two", "area_id": "kitchen"},
    ],
    areas=[{"area_id": "kitchen", "name": "Kitchen"}],
)
IDS = (
    "light.a", "light.b", "light.d", "light.f1", "light.f2", "light.pop", "light.in_pop",
    "lock.orphan", "light.s1", "light.s2", "sensor.badge", "sensor.vis", "sensor.sec",
)
STATES = {i: EntityState(i, "off", {}) for i in IDS}

TEMPLATES = {
    "tile_t": {"card": {"type": "tile", "entity": "[[entity]]"}},
    "each_t": {"card": {"type": "tile", "entity": "[[entity]]"}},
}


def fixture() -> dict[str, Any]:
    """Synthetic dashboard. Hand-computed counts are in `test_rules_are_pinned`."""
    return {
        "decluttering_templates": TEMPLATES,
        "views": [
            {
                "path": "home",
                "type": "sections",
                "badges": [{"type": "entity", "entity": "sensor.badge"}],
                "sections": [
                    {
                        "visibility": [
                            {"condition": "state", "entity": "sensor.vis", "state": "on"}
                        ],
                        "cards": [
                            {  # A
                                "type": "tile", "entity": "light.a",
                                "features": [{"type": "toggle"}],
                                "tap_action": {"action": "navigate", "navigation_path": "#ev"},
                            },
                            {  # B: a wrapper that expands to a tile
                                "type": "custom:decluttering-card", "template": "tile_t",
                                "variables": [{"entity": "light.b"}],
                            },
                            {  # C: unknown type, a sentinel in a field
                                "type": SENTINEL_TYPE, "entity": "light.d",
                                "x_field": SENTINEL_KEY,
                            },
                            {  # D: known card, a sentinel in an unknown key
                                "type": "tile", "entity": "light.d",
                                "bogus_key": SENTINEL_KEY,
                            },
                            {  # E: for_each wrapper, two generated tiles
                                "type": "custom:decluttering-card", "template": "each_t",
                                "for_each": {"area": "kitchen"},
                            },
                            {  # F: reachable pop-up with one content card
                                "type": "custom:bubble-card", "card_type": "pop-up",
                                "hash": "#ev", "name": "Ev", "entity": "light.pop",
                                "cards": [{
                                    "type": "tile", "entity": "light.in_pop",
                                    "tap_action": {"action": "toggle"},
                                }],
                            },
                            {  # G: unreachable pop-up, one confirm-class content card
                                "type": "custom:bubble-card", "card_type": "pop-up",
                                "hash": "#orphan", "name": "Orphan",
                                "cards": [{
                                    "type": "tile", "entity": "lock.orphan",
                                    "tap_action": {"action": "toggle"},
                                }],
                            },
                        ],
                    },
                    {
                        "cards": [{
                            "type": "vertical-stack",
                            "cards": [
                                {"type": "tile", "entity": "light.s1"},
                                {"type": "tile", "entity": "light.s2"},
                            ],
                        }],
                    },
                ],
            }
        ],
    }


def build(config: dict[str, Any] | None = None) -> tuple[Dashboard, int]:
    return build_paths(config)[:2]


def build_paths(
    config: dict[str, Any] | None = None,
) -> tuple[Dashboard, int, list[str]]:
    expansion = expand_dashboard(config if config is not None else fixture())
    model = build_model(expansion.config, REGS, STATES, INPUTS)
    return model, expansion.expanded, expansion.expanded_paths


@pytest.fixture(scope="module")
def built() -> tuple[Dashboard, int]:
    return build()


def test_wrapper_count_comes_from_the_expander(built: tuple[Dashboard, int]) -> None:
    assert built[1] == 1  # B only; the for_each wrapper is left for the model


def test_rows_cover_every_node(built: tuple[Dashboard, int]) -> None:
    rows = coverage_rows(built[0])
    by_path = {r.path: r for r in rows}
    assert len(by_path) == len(rows)
    # badge, A, B, C, D, E + 2 generated, F + header + 1 content, G + header + 1 content,
    # stack + 2 tiles
    assert len(rows) == 1 + 7 + 3 + 3 + 3
    sec = "views[0].sections[0].cards"
    assert by_path[f"{sec}[0]"].type == "tile"
    assert by_path[f"{sec}[0]"].role == "card"
    assert by_path[f"{sec}[2]"].type == SENTINEL_TYPE
    assert by_path[f"{sec}[2]"].card_class == "placeholder"
    assert by_path["views[0].badges[0]"].role == "badge"
    assert by_path[f"{sec}[5]"].role == "popup"
    assert by_path[f"{sec}[5].header"].role == "popup_header"
    assert by_path[f"{sec}[5].cards[0]"].role == "popup_content"


def test_dropped_popup_is_listed_and_not_live(built: tuple[Dashboard, int]) -> None:
    rows = {r.path: r for r in coverage_rows(built[0])}
    sec = "views[0].sections[0].cards"
    for suffix in ("", ".header", ".cards[0]"):
        row = rows[f"{sec}[6]{suffix}"]
        assert row.live is False
    assert rows[f"{sec}[6]"].card_class == "dropped"
    assert rows[f"{sec}[6]"].reason == "unreachable"
    assert rows[f"{sec}[6].cards[0]"].entity_refs == ("lock.orphan",)
    for suffix in ("", ".header", ".cards[0]"):
        assert rows[f"{sec}[5]{suffix}"].live is True


def test_actions_carry_gate_classes(built: tuple[Dashboard, int]) -> None:
    rows = {r.path: r for r in coverage_rows(built[0])}
    sec = "views[0].sections[0].cards"
    action = rows[f"{sec}[6].cards[0]"].actions[0]
    assert action.kind == "toggle"
    assert [s for s, _ in action.gate_classes] == list(action.services)
    assert all(cls.confirm for _, cls in action.gate_classes)
    plain = rows[f"{sec}[5].cards[0]"].actions[0]
    assert not any(cls.confirm for _, cls in plain.gate_classes)
    assert rows[f"{sec}[0]"].actions[0].kind == "navigate"


def test_refused_action_carries_its_deny_reason() -> None:
    config = fixture()
    config["views"][0]["sections"][0]["cards"].append({
        "type": "tile", "entity": "light.a",
        "tap_action": {
            "action": "perform-action", "perform_action": "homeassistant.restart",
        },
    })
    model, _ = build(config)
    rows = coverage_rows(model)
    refused = [a for r in rows for a in r.actions if a.services == ("homeassistant.restart",)]
    assert len(refused) == 1
    assert refused[0].kind == "refused"
    assert refused[0].deny_reason == "denied by action policy"


def test_totals_by_class_and_type(built: tuple[Dashboard, int]) -> None:
    totals = build_report(built[0], built[1])["totals"]
    assert totals["rows"] == 17
    # Not live: the dropped pop-up's container, header and content.
    assert totals["not_live"] == 3
    # 17 rows - 3 not live - the live pop-up's header (its container's own configuration).
    assert totals["live"] == 13
    assert totals["by_class"] == {"native": 12, "degraded": 0, "placeholder": 1, "dropped": 0}
    assert totals["placeholders"] == 1
    assert totals["by_type"] == {
        SENTINEL_TYPE: 1,
        "custom:bubble-card": 1,
        "custom:decluttering-card": 1,
        "entity": 1,
        "tile": 8,
        "vertical-stack": 1,
    }
    assert sum(totals["by_type"].values()) == totals["live"]
    assert totals["unsupported_types"] == [SENTINEL_TYPE]


def _popup(hash_: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": hash_, "name": "P",
        "cards": cards,
    }


def _one_view(cards: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "decluttering_templates": TEMPLATES,
        "views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}],
    }


def test_popup_container_counted_in_main() -> None:
    config = _one_view([_popup("#p", [
        {"type": "tile", "entity": "light.a"}, {"type": "tile", "entity": "light.b"},
    ])])
    model, wrappers, paths = build_paths(config)
    card = build_report(model, wrappers, paths)["rules"]["card_node_rule"]
    assert card == {"main": 1, "popups": 2, "wrappers_expanded": 0, "total": 3}


def test_wrappers_split_by_area() -> None:
    wrapper = {
        "type": "custom:decluttering-card", "template": "tile_t",
        "variables": [{"entity": "light.b"}],
    }
    config = _one_view([wrapper, _popup("#p", [dict(wrapper)])])
    model, wrappers, paths = build_paths(config)
    assert wrappers == 2
    rules = build_report(model, wrappers, paths)["rules"]
    # Main: the section card tile, the container, its wrapper. Pop-ups: the content tile and
    # its wrapper.
    assert rules["card_node_rule"] == {"main": 3, "popups": 2, "wrappers_expanded": 2, "total": 5}
    # Typed: main the tile, its wrapper and the section; pop-ups the container's header, the
    # content tile and its wrapper.
    assert rules["typed_node_rule"] == {
        "main": 3, "popups": 3, "wrappers_expanded": 2, "total": 6
    }


def test_rules_are_pinned(built: tuple[Dashboard, int]) -> None:
    rules = build_report(built[0], built[1])["rules"]
    # Card-node rule. Main: A, B's expanded tile, C, D, the for_each wrapper (its 2 generated
    # tiles count zero), the stack and its 2 tiles = 8; the badge is excluded; the containers of
    # F and G count in main (rule C1) = 10; the expanded wrapper B is one more = 11. Pop-ups: the
    # content of F and of G = 2 (the dropped G is authored).
    assert rules["card_node_rule"] == {
        "main": 11, "popups": 2, "wrappers_expanded": 1, "total": 13
    }
    # Typed-node rule. Main: badge 1, A 1 + its toggle feature 1, B 1, C 1, D 1, the for_each
    # wrapper 1, the stack 1 + 2 tiles, 2 sections = 12. Pop-ups: F 1 + content 1, G 1 + content 1
    # = 4. The expanded wrapper B is one more typed mapping, in main.
    assert rules["typed_node_rule"] == {
        "main": 13, "popups": 4, "wrappers_expanded": 1, "total": 17
    }
    # Explicit ids. Main: sensor.badge, sensor.vis (section visibility), light.a, light.b,
    # light.d, light.s1, light.s2 = 7 (the generated tiles' ids are not authored). Pop-ups:
    # light.pop, light.in_pop, lock.orphan = 3. `entity:` keys: main badge, A, B, D, s1, s2 = 6
    # (C is of unknown type, so its `entity` is not a validated field); pop-ups: F, its content
    # and G's content = 3.
    assert rules["entity_rule"] == {
        "ids": {"main": 7, "popups": 3, "total": 10},
        "key_occurrences": {"main": 6, "popups": 3, "total": 9},
    }


def test_rules_disagree_as_the_research_reports_do(built: tuple[Dashboard, int]) -> None:
    rules = build_report(built[0], built[1])["rules"]
    assert rules["card_node_rule"]["total"] != rules["typed_node_rule"]["total"]
    assert rules["entity_rule"]["ids"]["total"] != rules["entity_rule"]["key_occurrences"]["total"]


def test_report_round_trips_with_version(tmp_path: Path, built: tuple[Dashboard, int]) -> None:
    path = tmp_path / "out" / "coverage.json"
    report = write_report(path, built[0], built[1])
    assert report["version"] == 1
    assert json.loads(path.read_text(encoding="ascii")) == report
    assert read_report(path) == report
    assert [p.name for p in path.parent.iterdir()] == ["coverage.json"]  # no temp file left


def test_read_report_refuses_other_versions(tmp_path: Path) -> None:
    path = tmp_path / "coverage.json"
    path.write_text('{"version": 2}', encoding="ascii")
    with pytest.raises(ValueError, match="version"):
        read_report(path)
    path.write_text("not json", encoding="ascii")
    with pytest.raises(ValueError, match="unreadable"):
        read_report(path)


def test_report_holds_no_field_value(tmp_path: Path, built: tuple[Dashboard, int]) -> None:
    path = tmp_path / "coverage.json"
    write_report(path, built[0], built[1])
    text = path.read_text(encoding="ascii")
    assert SENTINEL_KEY not in text
    assert SENTINEL_TYPE in text  # the unknown type name
    assert "bogus_key" in text  # the key path of the unknown key of a known card
    assert "views[0].sections[0].cards[3].bogus_key" in text


def test_expansion_reasons_do_not_quote_names() -> None:
    config = fixture()
    config["decluttering_templates"]["nest_t"] = {
        "card": {"type": "custom:decluttering-card", "template": SENTINEL_TEMPLATE}
    }
    config["views"][0]["sections"][0]["cards"].append({
        "type": "custom:decluttering-card", "template": "nest_t",
        "for_each": {"area": "kitchen"},
    })
    model, _ = build(config)
    report = build_report(model)
    reasons = [r["reason"] for r in report["rows"]]
    assert any("template_not_found" in r for r in reasons)
    assert SENTINEL_TEMPLATE not in json.dumps(report)


# --- the ratchet ------------------------------------------------------------------------


def _report(placeholders: int, unsupported: list[str]) -> dict[str, Any]:
    return {
        "version": 1,
        "totals": {"placeholders": placeholders, "unsupported_types": unsupported},
    }


def test_ratchet_passes_on_equal_counts() -> None:
    assert ratchet(_report(3, ["custom:a"]), _report(3, ["custom:a"])) == []


def test_ratchet_fails_on_a_new_type() -> None:
    failures = ratchet(_report(3, ["custom:a"]), _report(3, ["custom:a", "custom:b"]))
    assert failures == ["new unsupported type: custom:b"]


def test_ratchet_fails_on_a_placeholder_rise() -> None:
    failures = ratchet(_report(3, []), _report(4, []))
    assert failures == ["placeholders rose from 3 to 4"]


def test_ratchet_passes_on_a_drop() -> None:
    assert ratchet(_report(3, ["custom:a", "custom:b"]), _report(2, ["custom:a"])) == []


def test_ratchet_rejects_unknown_versions_and_missing_counts() -> None:
    assert ratchet({"version": 2}, _report(0, []))
    assert ratchet(_report(0, []), {"version": 1, "totals": {}})


def test_ratchet_on_real_reports(built: tuple[Dashboard, int]) -> None:
    base = build_report(built[0], built[1])
    assert ratchet(base, build_report(built[0], built[1])) == []
    config = fixture()
    config["views"][0]["sections"][0]["cards"].append({"type": "custom:new-card"})
    worse, _ = build(config)
    failures = ratchet(base, build_report(worse))
    assert "new unsupported type: custom:new-card" in failures
    assert "placeholders rose from 1 to 2" in failures


# --- the card-mod fingerprint -----------------------------------------------------------

THEME = {
    "primary-color": "x",
    "card-mod-theme": "optimized",
    "card-mod-card": "ha-card { background: {{ 'a' }}; }\n",
    "card-mod-card-yaml": {"style": {".": "color: red;", "windrose$": "font-size: 9px;"}},
}


def test_fingerprint_is_stable_across_key_order() -> None:
    reordered = dict(reversed(list(THEME.items())))
    reordered["card-mod-card-yaml"] = {
        "style": dict(reversed(list(THEME["card-mod-card-yaml"]["style"].items())))
    }
    assert card_mod_fingerprint(THEME) == card_mod_fingerprint(reordered)
    assert len(card_mod_fingerprint(THEME)) == 64


def test_fingerprint_ignores_other_keys() -> None:
    other = {**THEME, "primary-color": "y", "new-variable": "z"}
    assert card_mod_fingerprint(THEME) == card_mod_fingerprint(other)


def test_fingerprint_changes_when_one_rule_line_changes() -> None:
    changed = copy.deepcopy(THEME)
    changed["card-mod-card"] = "ha-card { background: {{ 'b' }}; }\n"
    assert card_mod_fingerprint(THEME) != card_mod_fingerprint(changed)
    nested = copy.deepcopy(THEME)
    nested["card-mod-card-yaml"]["style"]["."] = "color: blue;"
    assert card_mod_fingerprint(THEME) != card_mod_fingerprint(nested)


def test_fingerprint_needs_card_mod_keys() -> None:
    with pytest.raises(FingerprintError):
        card_mod_fingerprint({"primary-color": "x"})


def test_compare_fingerprint() -> None:
    current = card_mod_fingerprint(THEME)
    assert compare_fingerprint(current, current) == []
    assert compare_fingerprint(current.upper(), current) == []
    assert compare_fingerprint("0" * 64, current)
    assert compare_fingerprint(None, current)
    assert compare_fingerprint("UNSET", current)


def test_theme_loads_from_themes_by_the_offline_loader(tmp_path: Path) -> None:
    themes = tmp_path / "themes"
    themes.mkdir()
    (themes / "optimized.yaml").write_text(
        "optimized:\n"
        "  primary-color: x\n"
        "  card-mod-theme: optimized\n"
        "  card-mod-card: |\n"
        "    ha-card { color: red; }\n"
        "other:\n"
        "  primary-color: y\n",
        encoding="utf-8",
    )
    theme = load_theme(tmp_path, "optimized")
    assert card_mod_fingerprint(theme) == card_mod_fingerprint({
        "card-mod-theme": "optimized", "card-mod-card": "ha-card { color: red; }\n",
    })
    with pytest.raises(FingerprintError):
        load_theme(tmp_path, "missing")


def test_recorded_fingerprint_file(tmp_path: Path) -> None:
    path = tmp_path / "fp.txt"
    assert read_recorded_fingerprint(path) is None
    path.write_text("# note\n\nabc123\n", encoding="ascii")
    assert read_recorded_fingerprint(path) == "abc123"
    repo_file = Path(__file__).parent.parent / "tools" / "card_mod_fingerprint.txt"
    recorded = read_recorded_fingerprint(repo_file)
    assert recorded == UNSET_FINGERPRINT or re.fullmatch(r"[0-9a-f]{64}", recorded or "")
    path.write_text("a" * 64 + "\n", encoding="ascii")
    assert re.fullmatch(r"[0-9a-f]{64}", read_recorded_fingerprint(path) or "")


def test_cycle_reason_hides_template_names() -> None:
    config = fixture()
    config["decluttering_templates"]["tpl_a"] = {
        "card": {"type": "custom:decluttering-card", "template": "tpl_b"}
    }
    config["decluttering_templates"]["tpl_b"] = {
        "card": {"type": "custom:decluttering-card", "template": "tpl_a"}
    }
    config["views"][0]["sections"][0]["cards"].append({
        "type": "custom:decluttering-card", "template": "tpl_a",
        "for_each": {"domain": "light"},
    })
    model, _ = build(config)
    text = json.dumps(build_report(model))
    assert "tpl_a" not in text and "tpl_b" not in text and "->" not in text
    assert "template_cycle" in text


def test_clean_trims_template_reason_after_paren() -> None:
    from hapanel.engine.importer.coverage import _clean

    cleaned = _clean('template "x" references itself (x -> y -> x)')
    assert cleaned == 'template "..." references itself'
