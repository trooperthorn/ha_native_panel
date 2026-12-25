"""The import pipeline, the model hash and the versioned last good model (PLAN.md 5.9)."""

import copy
import json
import logging
import typing
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.model import PolicyInputs
from hapanel.engine.importer.pipeline import (
    LoadStatus,
    import_and_store,
    import_dashboard,
    load_model,
    model_hash,
    save_model,
)

FIXTURE = Path(__file__).parent / "fixtures" / "model" / "dashboard.yaml"
SENTINEL = "SENTINEL-VALUE-9876"
UNKNOWN_TYPE = "custom:no-such-card"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


STATES = {
    i: EntityState(i, "off", {})
    for i in ("light.a", "light.b", "light.kitchen", "lock.front", "automation.x", "sensor.host")
}
REGS = Registries.from_payloads(entities=[{"entity_id": "light.a", "platform": "hue"}])
INPUTS = PolicyInputs(_Actions(), pin_enabled=True)


def load() -> dict[str, Any]:
    with FIXTURE.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    assert isinstance(data, dict)
    return data


def run(config: Any) -> Any:
    return import_dashboard(config, REGS, STATES, INPUTS)


def with_cards(*extra: dict[str, Any]) -> dict[str, Any]:
    config = load()
    config["views"][0]["sections"][0]["cards"].extend(extra)
    return config


def test_hash_is_stable_across_runs_and_dict_order() -> None:
    first = run(load())
    assert first.model is not None and first.model_hash
    assert run(load()).model_hash == first.model_hash
    reordered = json.loads(json.dumps(load()), object_pairs_hook=lambda p: dict(reversed(p)))
    assert run(reordered).model_hash == first.model_hash
    assert model_hash(first.model) == first.model_hash


def test_hash_changes_when_one_card_changes() -> None:
    base = run(load()).model_hash
    changed = load()
    changed["views"][0]["sections"][0]["cards"][0]["entity"] = "light.b"
    assert run(changed).model_hash != base


def test_save_then_load_round_trips(tmp_path: Path) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    assert save_model(result.model, path) == result.model_hash
    loaded = load_model(path)
    assert loaded.status is LoadStatus.OK
    assert loaded.model == result.model
    assert model_hash(loaded.model) == result.model_hash  # type: ignore[arg-type]
    assert loaded.model_hash == result.model_hash
    document = json.loads(path.read_text(encoding="ascii"))
    assert document["version"] == 1


def test_load_resolves_type_hints_once_per_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    calls: Counter[type] = Counter()
    real = typing.get_type_hints

    def counting(cls: type) -> dict[str, Any]:
        calls[cls] += 1
        return real(cls)

    monkeypatch.setattr(typing, "get_type_hints", counting)
    first = load_model(path)
    second = load_model(path)
    assert first.model == result.model
    assert second.model == result.model
    assert all(count <= 1 for count in calls.values()), calls


def test_missing_file(tmp_path: Path) -> None:
    loaded = load_model(tmp_path / "model.json")
    assert loaded.status is LoadStatus.MISSING and loaded.model is None
    assert loaded.model_hash is None


def test_version_two_is_unreadable(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    document = json.loads(path.read_text(encoding="ascii"))
    document["version"] = 2
    path.write_text(json.dumps(document), encoding="ascii")
    with caplog.at_level(logging.WARNING):
        loaded = load_model(path)
    assert loaded.status is LoadStatus.UNREADABLE and loaded.model is None
    assert "unknown version" in caplog.text


@pytest.mark.parametrize("content", [b"{not json", b"", b"[]", b'{"version": 1}', b"\xff\xfe"])
def test_corrupt_file_is_unreadable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    path = tmp_path / "model.json"
    path.write_bytes(content)
    with caplog.at_level(logging.WARNING):
        loaded = load_model(path)
    assert loaded.status is LoadStatus.UNREADABLE and loaded.model is None
    assert loaded.model_hash is None
    assert "model file unreadable" in caplog.text


def test_tampered_content_is_unreadable(tmp_path: Path) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    path.write_text(path.read_text(encoding="ascii").replace("light.kitchen", "light.other"))
    loaded = load_model(path)
    assert loaded.status is LoadStatus.UNREADABLE and loaded.model_hash is None


def test_directory_in_place_of_file_is_unreadable(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    path.mkdir()
    assert load_model(path).status is LoadStatus.UNREADABLE


def test_failed_import_keeps_last_good_model(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    good = import_and_store(load(), REGS, STATES, INPUTS, path)
    assert good.model is not None
    before = path.read_bytes()
    for bad in (None, [], {"views": []}, {"views": "x"}, {}):
        failed = import_and_store(bad, REGS, STATES, INPUTS, path)
        assert failed.model is None and failed.errors and failed.model_hash == ""
        assert path.read_bytes() == before
    changed = load()
    changed["views"][0]["sections"][0]["cards"][0]["entity"] = "light.b"
    assert import_and_store(changed, REGS, STATES, INPUTS, path).model is not None
    assert path.read_bytes() != before


def test_failed_import_on_first_boot_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "model.json"
    import_and_store({}, REGS, STATES, INPUTS, path)
    assert not path.exists()


def test_errors_are_codes_and_paths_only() -> None:
    config = with_cards({
        "type": "custom:decluttering-card",
        "template": f"missing-{SENTINEL}",
        "variables": [{"x": SENTINEL}],
    })
    result = run(config)
    assert result.model is not None
    assert result.errors
    for issue in result.errors:
        assert SENTINEL not in issue.code and SENTINEL not in issue.path
        assert issue.code.replace("_", "").isalnum()
    assert "template_not_found" in {i.code for i in result.errors}


def test_unknown_values_never_reach_the_file_or_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = with_cards(
        {"type": "tile", "entity": "light.a", "unknown_option": SENTINEL},
        {"type": UNKNOWN_TYPE, "entity": "light.a", "secret_field": SENTINEL,
         "nested": {"deep": SENTINEL}},
    )
    path = tmp_path / "model.json"
    with caplog.at_level(logging.DEBUG):
        result = import_and_store(config, REGS, STATES, INPUTS, path)
        assert load_model(path).status is LoadStatus.OK
    assert result.model is not None
    text = path.read_text(encoding="ascii")
    assert SENTINEL not in text
    assert SENTINEL not in caplog.text
    assert SENTINEL not in repr(result)
    assert UNKNOWN_TYPE in text  # the type name is kept
    assert ".unknown_option\"" in text  # an unknown key is kept as a path only


def test_atomic_write_leaves_no_temp_file(tmp_path: Path) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    save_model(result.model, path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["model.json"]


def test_failed_write_leaves_no_temp_file_and_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    before = path.read_bytes()

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr("hapanel.engine.importer.pipeline.os.replace", boom)
    with pytest.raises(OSError):
        save_model(result.model, path)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["model.json"]


def test_import_does_not_mutate_the_raw_config() -> None:
    config = load()
    snapshot = copy.deepcopy(config)
    run(config)
    assert config == snapshot


def test_round_trip_rare_constructs(tmp_path: Path) -> None:
    config = {
        "decluttering_templates": {
            "row": {"card": {"type": "tile", "entity": "[[entity]]"}},
            "loop_a": {"card": {"type": "custom:decluttering-card", "template": "loop_b"}},
            "loop_b": {"card": {"type": "custom:decluttering-card", "template": "loop_a"}},
        },
        "views": [{"path": "home", "type": "sections", "sections": [{"cards": [
            {"type": "custom:decluttering-card", "template": "row",
             "for_each": {"domain": "light"}},
            {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#room",
             "name": "Room", "entity": "light.a", "button_type": "switch",
             "cards": [{"type": "tile", "entity": "light.b"}]},
            {"type": "tile", "entity": "sensor.host", "tap_action": {
                "action": "navigate", "navigation_path": "#room"}},
            {"type": "custom:auto-entities", "card": {"type": "entities"},
             "filter": {"include": [{"domain": "light"}]}},
            {"type": "custom:decluttering-card", "template": "loop_a"},
            {"type": "tile", "entity": "light.a", "tap_action": {
                "action": "perform-action", "perform_action": "light.turn_on",
                "target": {"entity_id": "light.b"}, "data": {"brightness_pct": 10}}},
        ]}]}],
    }
    result = run(config)
    assert result.model is not None
    path = tmp_path / "model.json"
    assert save_model(result.model, path) == result.model_hash
    loaded = load_model(path)
    assert loaded.status is LoadStatus.OK
    assert loaded.model == result.model
    assert model_hash(loaded.model) == result.model_hash  # type: ignore[arg-type]


def _saved_text(config: dict[str, Any], tmp_path: Path) -> tuple[Any, str]:
    result = run(config)
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    return result, path.read_text(encoding="ascii")


def test_unknown_action_and_visibility_keys_not_saved(tmp_path: Path) -> None:
    config = with_cards({
        "type": "tile", "entity": "light.a",
        "tap_action": {"action": "toggle", "x_new": SENTINEL},
        "visibility": [{"condition": "state", "entity": "light.a", "state": "on",
                        "x_new": SENTINEL}],
    })
    result, text = _saved_text(config, tmp_path)
    assert SENTINEL not in text
    paths = result.model.side_table
    assert any(p.endswith(".tap_action.x_new") for p in paths)
    assert any(p.endswith(".visibility[0].x_new") for p in paths)
    assert all(SENTINEL not in p for p in paths)


def test_expansion_reason_has_no_template_names(tmp_path: Path) -> None:
    config = with_cards({
        "type": "custom:decluttering-card", "template": "loop_a",
        "for_each": {"domain": "light"},
    })
    config["decluttering_templates"] = {
        "loop_a": {"card": {"type": "custom:decluttering-card", "template": "loop_b"}},
        "loop_b": {"card": {"type": "custom:decluttering-card", "template": "loop_a"}},
    }
    _, text = _saved_text(config, tmp_path)
    document = json.loads(text)
    reasons: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("reason"), str):
                reasons.append(node["reason"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document)
    assert any("template_cycle" in r for r in reasons)
    assert all("->" not in r and "loop_" not in r for r in reasons)


def test_hardcoded_code_refused(tmp_path: Path) -> None:
    config = with_cards({
        "type": "tile", "entity": "lock.front",
        "tap_action": {"action": "perform-action", "perform_action": "lock.unlock",
                       "target": {"entity_id": "lock.front"}, "data": {"code": SENTINEL}},
    })
    result, text = _saved_text(config, tmp_path)
    assert SENTINEL not in text
    specs = [
        entry.spec
        for node in result.model.live_nodes()
        for entry in node.actions
        if entry.spec.kind == "refused" and entry.spec.reason == "hardcoded code"
    ]
    assert len(specs) == 1


@pytest.mark.parametrize("variant", [
    {"target": {"entity_id": "lock.front"}, "data": {"code": SENTINEL}},
    {"target": {"entity_id": "lock.front"}, "service_data": {"code": SENTINEL}},
    {"target": {"entity_id": "Bad Id!"}, "data": {"code": SENTINEL}},
    {"target": {"area_id": "x"}, "data": {"code": SENTINEL}},
    {"target": {"area_id": "x"}, "service_data": {"code": SENTINEL}},
])
def test_hardcoded_code_never_saved_whatever_refuses_first(
    tmp_path: Path, variant: dict[str, Any]
) -> None:
    config = with_cards({
        "type": "tile", "entity": "lock.front",
        "tap_action": {"action": "perform-action", "perform_action": "lock.unlock", **variant},
    })
    _, text = _saved_text(config, tmp_path)
    assert SENTINEL not in text


def test_section_visibility_unknown_key_not_saved(tmp_path: Path) -> None:
    config = load()
    config["views"][0]["sections"][0]["visibility"] = [
        {"condition": "state", "entity": "light.a", "state": "on", "x_new": SENTINEL}
    ]
    result, text = _saved_text(config, tmp_path)
    assert SENTINEL not in text
    assert "views[0].sections[0].visibility[0].x_new" in result.model.side_table


def test_confirmation_unknown_key_not_saved(tmp_path: Path) -> None:
    config = with_cards({
        "type": "tile", "entity": "light.a",
        "tap_action": {"action": "toggle", "confirmation": {"text": "ok", "x_new": SENTINEL}},
    })
    _, text = _saved_text(config, tmp_path)
    assert SENTINEL not in text


@pytest.mark.parametrize(
    ("rows", "placeholder"),
    [(float("nan"), True), (float("inf"), True), (-1, False), (1e9, False)],
)
def test_nonfinite_and_huge_rows_import(rows: float, placeholder: bool) -> None:
    card = {"type": "tile", "entity": "light.a", "grid_options": {"rows": rows}}
    result = run(with_cards(card))
    assert result.model is not None and result.model_hash
    node = result.model.views[0].sections[0].cards[-1]
    assert (node.card_class.name == "PLACEHOLDER") is placeholder
    assert node.grid_options.rows is None


# --- the transient auto-entities template (M3.4) ---------------------------------------------

# Recorded with the importer at c2147b3 (importer and fixtures identical to dba6dc8), before
# CardNode gained `auto_template`. The "synthetic" pair was re-recorded when the scenario's flow
# card gained solar, battery, home and two individuals (M3.10); the importer did not change. It was
# re-recorded again when entity rows gained their controls (M5.2).
RECORDED = {
    "synthetic": (
        "05f0718b5323e59bb94527c6495024c90963dca7e06c021b0561cd63551b411a",
        "ed5b559238aa335223ffbedf89bc910e9b78a032a0ec0e44992077da8d2bf21f",
    ),
    "model_fixture": (
        "fd06098f99692fe396eb1fb48b5b15ee99f9363793f98e1a1a7e288bddc7af70",
        "9c265ffe4553f2081a30cc82a568cba8140b1be92551a87caf404cf8afc770b3",
    ),
    "dashboards_overview": (
        "4ff8314571e6f5fab4346bd422cedaf56847614d7e35c811bc3254c0c300be03",
        "4444b18e082a99444d3f6d256146cef0978a5abe5f681a52b46737d80eeeb080",
    ),
}


def _recorded_inputs() -> dict[str, tuple[Any, Registries, Any, PolicyInputs]]:
    from hapanel.engine.fake import read_scenario
    from hapanel.engine.importer.yaml_loader import load_dashboard

    root = Path(__file__).parent / "fixtures"
    scenario = read_scenario(root / "scenarios" / "overview-synthetic")
    plain = PolicyInputs(_Actions())
    return {
        "synthetic": (scenario.dashboard, scenario.registries, scenario.states, plain),
        "model_fixture": (load(), REGS, STATES, INPUTS),
        "dashboards_overview": (
            load_dashboard(root / "dashboards", "overview.yaml"),
            scenario.registries,
            scenario.states,
            plain,
        ),
    }


@pytest.mark.parametrize("name", sorted(RECORDED))
def test_hash_and_file_bytes_match_the_recorded_values(name: str) -> None:
    from hapanel.engine.importer.pipeline import model_file_text

    raw, registries, states, inputs = _recorded_inputs()[name]
    result = import_dashboard(raw, registries, states, inputs)
    assert result.model is not None
    text, digest = model_file_text(result.model)
    import hashlib

    assert (result.model_hash, hashlib.sha256(text.encode("ascii")).hexdigest()) == RECORDED[name]
    assert digest == result.model_hash


def _auto_nodes(model: Any) -> list[Any]:
    from hapanel.engine.importer.model import _view_nodes, iter_nodes

    return [
        n for top in _view_nodes(model.views) for n in iter_nodes(top)
        if n.type == "custom:auto-entities"
    ]


def test_template_is_set_but_never_saved(tmp_path: Path) -> None:
    result = run(load())
    assert result.model is not None
    nodes = _auto_nodes(result.model)
    assert nodes and all(n.auto_template is not None for n in nodes)
    path = tmp_path / "model.json"
    save_model(result.model, path)
    assert "auto_template" not in path.read_text(encoding="ascii")
    loaded = load_model(path)
    assert loaded.status is LoadStatus.OK and loaded.model is not None
    assert all(n.auto_template is None for n in _auto_nodes(loaded.model))


def test_a_file_with_the_recorded_old_bytes_loads(tmp_path: Path) -> None:
    # The old encoder (dba6dc8) wrote no auto_template; its file for this input has the recorded
    # digest, so a file with exactly those bytes is what the old code left on disk. The old code
    # itself cannot run here, so the bytes are produced by the current encoder and checked
    # against the digest recorded from the old one before they are loaded.
    import hashlib

    result = run(load())
    assert result.model is not None
    path = tmp_path / "model.json"
    save_model(result.model, path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == RECORDED["model_fixture"][1]
    document = json.loads(path.read_text(encoding="ascii"))
    assert document["model_hash"] == RECORDED["model_fixture"][0]
    loaded = load_model(path)
    assert loaded.status is LoadStatus.OK
    assert model_hash(loaded.model) == RECORDED["model_fixture"][0]  # type: ignore[arg-type]
    assert all(n.auto_template is None for n in _auto_nodes(loaded.model))  # type: ignore[arg-type]
