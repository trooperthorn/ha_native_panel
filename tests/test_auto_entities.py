"""auto-entities filter evaluation with synthetic registries and states."""

from typing import Any

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer import auto_entities
from hapanel.engine.importer.auto_entities import evaluate
from hapanel.engine.importer.cards import CardClass, validate_card

REGS = Registries.from_payloads(
    entities=[
        {"entity_id": "binary_sensor.phyn_leak", "platform": "phyn"},
        {"entity_id": "binary_sensor.kidde_smoke", "platform": "kidde_homesafe"},
        {"entity_id": "sensor.bat_a", "platform": "zha"},
        {"entity_id": "sensor.bat_b", "platform": "zha"},
        {"entity_id": "sensor.bat_c", "platform": "zha"},
        {"entity_id": "update.core", "platform": "hassio"},
    ]
)


def st(entity_id: str, state: str, **attrs: Any) -> EntityState:
    return EntityState(entity_id, state, attrs)


STATES = {
    s.entity_id: s
    for s in (
        st("binary_sensor.phyn_leak", "on", device_class="moisture", friendly_name="Leak"),
        st("binary_sensor.kidde_smoke", "off", device_class="smoke"),
        st("sensor.bat_c", "50", device_class="battery", friendly_name="Charlie"),
        st("sensor.bat_a", "15", device_class="battery", friendly_name="alpha"),
        st("sensor.bat_b", "unavailable", device_class="battery", friendly_name="Bravo"),
        st("sensor.other", "5", device_class="temperature"),
        st("update.core", "on"),
    )
}


def run(**fields: Any) -> Any:
    return evaluate(fields, REGS, STATES)


def ids(result: Any) -> list[str]:
    return list(result.member_ids)


def inc(*entries: dict[str, Any], **rest: Any) -> Any:
    return run(filter={"include": list(entries), **rest})


def test_docstring_names_tag_and_licence() -> None:
    doc = auto_entities.__doc__ or ""
    assert "v1.16.1" in doc
    assert "MIT" in doc and "licence" in doc.lower()


def test_domain_and_default_card() -> None:
    result = inc({"domain": "update"})
    assert ids(result) == ["update.core"]
    assert result.card == {"type": "entities", "entities": [{"entity": "update.core"}]}


def test_integration_uses_platform() -> None:
    assert ids(inc({"integration": "phyn"})) == ["binary_sensor.phyn_leak"]
    assert ids(inc({"integration": "nothing"})) == []


def test_device_class_attribute() -> None:
    assert ids(inc({"domain": "sensor", "attributes": {"device_class": "battery"}})) == [
        "sensor.bat_c",
        "sensor.bat_a",
        "sensor.bat_b",
    ]


def test_state_equality_and_comparison_excludes_non_numeric() -> None:
    assert ids(inc({"state": "on"})) == ["binary_sensor.phyn_leak", "update.core"]
    result = inc({"domain": "sensor", "state": "< 20"})
    assert ids(result) == ["sensor.bat_a", "sensor.other"]
    assert "sensor.bat_b" not in result.member_ids
    assert ids(inc({"domain": "sensor", "state": ">= 50"})) == ["sensor.bat_c"]


def test_entity_id_glob_and_regex() -> None:
    assert ids(inc({"entity_id": "sensor.bat_*"})) == [
        "sensor.bat_c",
        "sensor.bat_a",
        "sensor.bat_b",
    ]
    assert ids(inc({"entity_id": "/^binary_sensor\\.(phyn|kidde)/"})) == [
        "binary_sensor.phyn_leak",
        "binary_sensor.kidde_smoke",
    ]


def test_not_and_exclude() -> None:
    assert ids(inc({"domain": "sensor", "not": {"entity_id": "sensor.other"}})) == [
        "sensor.bat_c",
        "sensor.bat_a",
        "sensor.bat_b",
    ]
    result = inc({"domain": "sensor"}, exclude=[{"entity_id": "sensor.bat_*"}])
    assert ids(result) == ["sensor.other"]


def test_sort_by_name_and_state() -> None:
    by_name = run(
        filter={"include": [{"domain": "sensor", "integration": "zha"}]}, sort={"method": "name"}
    )
    assert ids(by_name) == ["sensor.bat_a", "sensor.bat_b", "sensor.bat_c"]
    by_state = run(
        filter={"include": [{"domain": "sensor", "integration": "zha"}]}, sort={"method": "state"}
    )
    assert ids(by_state) == ["sensor.bat_a", "sensor.bat_c", "sensor.bat_b"]
    rev = run(
        filter={"include": [{"domain": "sensor", "integration": "zha"}]},
        sort={"method": "state", "reverse": True},
    )
    assert ids(rev)[0] == "sensor.bat_b"


def test_unique() -> None:
    entries = ({"domain": "update"}, {"entity_id": "update.core"})
    assert inc(*entries).card["entities"] == [{"entity": "update.core"}] * 2  # type: ignore[index]
    result = run(filter={"include": list(entries)}, unique=True)
    assert result.card["entities"] == [{"entity": "update.core"}]  # type: ignore[index]


def test_show_empty_false_gives_no_card() -> None:
    result = run(filter={"include": [{"domain": "lock"}]}, show_empty=False)
    assert result.card is None
    assert result.card_class is CardClass.NATIVE
    assert run(filter={"include": [{"domain": "lock"}]}).card == {
        "type": "entities",
        "entities": [],
    }


def test_options_merge_and_card_param() -> None:
    options = {"type": "tile", "name": [{"type": "device"}]}
    result = run(
        card={"type": "grid", "columns": 2},
        card_param="cards",
        filter={"include": [{"domain": "update", "options": options}]},
    )
    assert result.card == {
        "type": "grid",
        "columns": 2,
        "cards": [{"entity": "update.core", "type": "tile", "name": [{"type": "device"}]}],
    }
    assert result.card["cards"][0]["name"] is not options["name"]  # type: ignore[index]
    assert not validate_card(result.card).errors  # type: ignore[arg-type]


def test_unsupported_key_is_placeholder() -> None:
    result = inc({"area": "kitchen"})
    assert result.card_class is CardClass.PLACEHOLDER
    assert "filter.include[0].area" in result.reason
    assert result.card is None


def test_bad_regex_is_placeholder() -> None:
    assert inc({"entity_id": "/(/"}).card_class is CardClass.PLACEHOLDER


def test_candidates_superset_of_members() -> None:
    result = inc({"domain": "sensor", "state": "< 20"}, exclude=[{"entity_id": "sensor.other"}])
    assert ids(result) == ["sensor.bat_a"]
    assert set(result.member_ids) < set(result.candidate_ids)
    # state comparison is not applied to candidates; the state-free exclude is
    assert set(result.candidate_ids) == {"sensor.bat_c", "sensor.bat_a", "sensor.bat_b"}
    for case in (
        {"include": [{"domain": "update", "state": "on"}]},
        {"include": [{"domain": "sensor", "not": {"state": "5"}}]},
    ):
        r = run(filter=case)
        assert set(r.member_ids) <= set(r.candidate_ids)
