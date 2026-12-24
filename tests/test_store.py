"""EntityStore with synthetic payloads shaped like ha-protocol.md 4.1."""

import dataclasses
import logging
import re

import pytest

from hapanel.engine.ha.store import (
    ENTITY_PICTURE_DIGEST,
    ENTITY_PICTURE_FLAG,
    Change,
    ChangeKind,
    EntityState,
    EntityStore,
    redact,
    states_from_get_states,
)

SECRET = "SECRET-ATTR-VALUE"


def snap(**extra: object) -> dict[str, object]:
    return {"s": "on", "a": {"brightness": 100}, "c": "ctx1", "lc": 100.0, **extra}


def delta(store: EntityStore, entity_id: str, diff: dict[str, object]) -> list[Change]:
    return store.apply({"c": {entity_id: diff}})


@pytest.fixture
def store() -> EntityStore:
    s = EntityStore()
    s.apply({"a": {"light.kitchen": snap()}})
    return s


def test_add_without_lu_equals_lc() -> None:
    s = EntityStore()
    changes = s.apply({"a": {"light.kitchen": snap()}})
    st = s.get("light.kitchen")
    assert st is not None
    assert (st.last_changed, st.last_updated) == (100.0, 100.0)
    assert st.context_id == "ctx1"
    assert changes == [Change("light.kitchen", ChangeKind.ADDED, frozenset({"brightness"}))]


def test_add_with_lu() -> None:
    s = EntityStore()
    s.apply({"a": {"light.kitchen": snap(lu=150.5)}})
    st = s.get("light.kitchen")
    assert st is not None
    assert (st.last_changed, st.last_updated) == (100.0, 150.5)


def test_context_object_in_snapshot() -> None:
    s = EntityStore()
    s.apply({"a": {"light.a": snap(c={"id": "c9", "user_id": "u", "parent_id": None})}})
    s.apply({"a": {"light.b": snap(c={"user_id": "u"})}})
    assert s.get("light.a") and s.get("light.a").context_id == "c9"  # type: ignore[union-attr]
    assert s.get("light.b") and s.get("light.b").context_id is None  # type: ignore[union-attr]


def test_state_change_sets_lc_and_lu_together(store: EntityStore) -> None:
    changes = delta(store, "light.kitchen", {"+": {"s": "off", "lc": 200.0}})
    st = store.get("light.kitchen")
    assert st is not None
    assert (st.state, st.last_changed, st.last_updated) == ("off", 200.0, 200.0)
    assert changes == [Change("light.kitchen", ChangeKind.CHANGED, frozenset())]


def test_lc_wins_over_lu_when_both_present(store: EntityStore) -> None:
    delta(store, "light.kitchen", {"+": {"lc": 200.0, "lu": 999.0}})
    st = store.get("light.kitchen")
    assert st is not None
    assert (st.last_changed, st.last_updated) == (200.0, 200.0)


def test_lu_only_moves_only_lu(store: EntityStore) -> None:
    changes = delta(store, "light.kitchen", {"+": {"lu": 130.0}})
    st = store.get("light.kitchen")
    assert st is not None
    assert (st.last_changed, st.last_updated) == (100.0, 130.0)
    assert len(changes) == 1


def test_attribute_add_change_remove(store: EntityStore) -> None:
    changes = delta(
        store,
        "light.kitchen",
        {"+": {"a": {"brightness": 50, "color": "red"}}},
    )
    st = store.get("light.kitchen")
    assert st is not None
    assert dict(st.attributes) == {"brightness": 50, "color": "red"}
    assert changes[0].changed_attribute_keys == frozenset({"brightness", "color"})
    changes = delta(store, "light.kitchen", {"-": {"a": ["color", "absent"]}})
    st = store.get("light.kitchen")
    assert st is not None
    assert dict(st.attributes) == {"brightness": 50}
    assert changes[0].changed_attribute_keys == frozenset({"color"})


def test_context_string(store: EntityStore) -> None:
    delta(store, "light.kitchen", {"+": {"c": "ctx2"}})
    assert store.get("light.kitchen").context_id == "ctx2"  # type: ignore[union-attr]


def test_context_object_with_id(store: EntityStore) -> None:
    delta(store, "light.kitchen", {"+": {"c": {"id": "ctx3", "user_id": "u"}}})
    assert store.get("light.kitchen").context_id == "ctx3"  # type: ignore[union-attr]


def test_context_object_without_id_leaves_context(store: EntityStore) -> None:
    changes = delta(store, "light.kitchen", {"+": {"c": {"parent_id": "p", "user_id": "u"}}})
    assert store.get("light.kitchen").context_id == "ctx1"  # type: ignore[union-attr]
    assert changes == []


def test_remove(store: EntityStore) -> None:
    changes = store.apply({"r": ["light.kitchen"]})
    assert changes == [Change("light.kitchen", ChangeKind.REMOVED)]
    assert "light.kitchen" not in store


def test_unknown_entity_change_ignored_and_logged(
    store: EntityStore, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        changes = delta(store, "light.nope", {"+": {"s": "off"}})
    assert changes == []
    assert "light.nope" in caplog.text
    assert "light.nope" not in store


def test_replace_identical_snapshot_emits_nothing(store: EntityStore) -> None:
    assert store.replace({"light.kitchen": snap()}) == []


def test_replace_emits_changed_and_vanished_only() -> None:
    s = EntityStore()
    s.replace({"light.a": snap(), "light.b": snap(), "light.c": snap()})
    changes = s.replace(
        {
            "light.a": snap(),
            "light.b": {**snap(), "s": "off", "a": {"brightness": 100, "x": 1}},
            "light.d": snap(),
        }
    )
    assert changes == [
        Change("light.b", ChangeKind.CHANGED, frozenset({"x"})),
        Change("light.d", ChangeKind.ADDED, frozenset({"brightness"})),
        Change("light.c", ChangeKind.REMOVED),
    ]
    assert list(s) == ["light.a", "light.b", "light.d"]


def test_snapshot_order_preserved() -> None:
    s = EntityStore()
    ids = ["sensor.z", "light.a", "switch.m", "camera.k"]
    s.replace({i: snap() for i in ids})
    assert list(s) == ids
    assert [st.entity_id for st in s.states()] == ids
    s.replace({i: snap() for i in reversed(ids)})
    assert list(s) == list(reversed(ids))


def test_camera_access_token_never_stored() -> None:
    s = EntityStore()
    cam = {"s": "idle", "a": {"access_token": "tok1", "friendly_name": "F"}, "lc": 1.0}
    s.apply({"a": {"camera.front": cam}})
    assert "access_token" not in s.get("camera.front").attributes  # type: ignore[union-attr]
    s.replace({"camera.front": cam})
    assert "access_token" not in s.get("camera.front").attributes  # type: ignore[union-attr]
    changes = delta(s, "camera.front", {"+": {"a": {"access_token": "tok2"}}})
    assert changes == []
    delta(s, "camera.front", {"+": {"a": {"access_token": "tok3", "x": 1}}})
    attrs = s.get("camera.front").attributes  # type: ignore[union-attr]
    assert "access_token" not in attrs
    assert attrs["x"] == 1


def test_non_camera_access_token_kept() -> None:
    s = EntityStore()
    s.apply({"a": {"sensor.t": {"s": "1", "a": {"access_token": "keep"}, "lc": 1.0}}})
    assert s.get("sensor.t").attributes["access_token"] == "keep"  # type: ignore[union-attr]


def test_tokenised_entity_picture_flagged_in_all_three() -> None:
    url = "/api/camera_proxy/camera.front?token=abc"
    s = EntityStore()
    s.apply({"a": {"camera.a": {"s": "i", "a": {"entity_picture": url}, "lc": 1.0}}})
    s.replace({"camera.b": {"s": "i", "a": {"entity_picture": url}, "lc": 1.0}})
    s.apply({"a": {"camera.c": {"s": "i", "a": {"entity_picture": "/clean.png"}, "lc": 1.0}}})
    delta(s, "camera.c", {"+": {"a": {"entity_picture": url}}})
    for eid in ("camera.b", "camera.c"):
        attrs = s.get(eid).attributes  # type: ignore[union-attr]
        assert "entity_picture" not in attrs
        assert attrs[ENTITY_PICTURE_FLAG] is True
    s2 = EntityStore()
    s2.apply({"a": {"camera.a": {"s": "i", "a": {"entity_picture": url}, "lc": 1.0}}})
    assert s2.get("camera.a").attributes[ENTITY_PICTURE_FLAG] is True  # type: ignore[union-attr]
    assert "token=abc" not in repr(s.states()) + repr(s2.states())


def test_clean_entity_picture_kept_and_clears_flag() -> None:
    url = "/api/x?token=abc"
    s = EntityStore()
    s.apply({"a": {"person.m": {"s": "i", "a": {"entity_picture": url}, "lc": 1.0}}})
    delta(s, "person.m", {"+": {"a": {"entity_picture": "/local/a.png"}}})
    attrs = s.get("person.m").attributes  # type: ignore[union-attr]
    assert attrs["entity_picture"] == "/local/a.png"
    assert ENTITY_PICTURE_FLAG not in attrs
    delta(s, "person.m", {"+": {"a": {"entity_picture": url}}})
    delta(s, "person.m", {"-": {"a": ["entity_picture"]}})
    assert ENTITY_PICTURE_FLAG not in s.get("person.m").attributes  # type: ignore[union-attr]


def test_a_players_picture_address_is_never_kept_only_a_digest_that_follows_it() -> None:
    own = "/api/media_player_proxy/media_player.m?token=abc&cache="
    outside = "https://pictures.example/a.jpg"  # a player may give an address with no query
    s = EntityStore()

    def attrs() -> dict[str, object]:
        return dict(s.get("media_player.m").attributes)  # type: ignore[union-attr]

    s.apply({"a": {"media_player.m": {"s": "playing", "lc": 1.0, "a": {
        "entity_picture": own + "1", "entity_picture_local": own + "1",
        ENTITY_PICTURE_DIGEST: "spoofed",
    }}}})
    seen = [attrs()]
    for url in (own + "2", outside, "/local/a.png", "\ud800"):
        delta(s, "media_player.m", {"+": {"a": {
            "entity_picture": url, "entity_picture_local": own + "2"}}})
        seen.append(attrs())
    assert all(set(a) == {ENTITY_PICTURE_DIGEST} for a in seen)
    assert len({a[ENTITY_PICTURE_DIGEST] for a in seen}) == 5
    assert all(re.fullmatch("[0-9a-f]{16}", str(a[ENTITY_PICTURE_DIGEST])) for a in seen)
    delta(s, "media_player.m", {"+": {"a": {"entity_picture": own + "1"}}})
    assert attrs() == seen[0]  # the same address, the same value
    delta(s, "media_player.m", {"+": {"a": {"entity_picture": None}}})
    assert attrs() == {}
    delta(s, "media_player.m", {"+": {"a": {"entity_picture": own + "1"}}})
    delta(s, "media_player.m", {"-": {"a": ["entity_picture"]}})
    assert attrs() == {}
    full = states_from_get_states([_full("media_player.m", attributes={"entity_picture": own})])
    assert set(full["media_player.m"].attributes) == {ENTITY_PICTURE_DIGEST}


def test_server_supplied_flag_is_stripped() -> None:
    s = EntityStore()
    s.apply({"a": {"light.a": {"s": "on", "a": {ENTITY_PICTURE_FLAG: True}, "lc": 1.0}}})
    assert ENTITY_PICTURE_FLAG not in s.get("light.a").attributes  # type: ignore[union-attr]


def test_records_are_immutable(store: EntityStore) -> None:
    st = store.get("light.kitchen")
    assert st is not None
    with pytest.raises(dataclasses.FrozenInstanceError):
        st.state = "off"  # type: ignore[misc]
    with pytest.raises(TypeError):
        st.attributes["brightness"] = 1  # type: ignore[index]
    s = EntityStore()
    s.apply({"a": {"light.n": {"s": "on", "a": {"l": [1, {"k": 2}]}, "lc": 1.0}}})
    nested = s.get("light.n").attributes["l"]  # type: ignore[union-attr]
    assert nested[1]["k"] == 2
    with pytest.raises(TypeError):
        nested[1]["k"] = 3
    with pytest.raises(AttributeError):
        nested.append(1)
    # a new record per change; the old one is untouched
    before = store.get("light.kitchen")
    delta(store, "light.kitchen", {"+": {"s": "off", "lc": 5.0}})
    assert before is not None and before.state == "on"


def test_entity_state_copies_input_attributes() -> None:
    raw = {"a": 1}
    st = EntityState("light.a", "on", raw)
    raw["a"] = 2
    assert st.attributes["a"] == 1


@pytest.mark.parametrize(
    "event",
    [
        "text",
        None,
        {"a": []},
        {"a": {"light.x": "not-a-dict"}},
        {"a": {"light.x": {"s": 1, "lc": 1.0, "a": {"x": SECRET}}}},
        {"a": {"light.x": {"s": "on", "lc": "1", "a": {"x": SECRET}}}},
        {"a": {"light.x": {"s": "on", "lc": True, "a": {"x": SECRET}}}},
        {"a": {"light.x": {"s": "on", "lc": 1.0, "a": []}}},
        {"a": {"BAD ID\nforged": {"s": "on", "lc": 1.0}}},
        {"c": []},
        {"r": "light.kitchen"},
    ],
)
def test_malformed_event_is_skipped(
    store: EntityStore, event: object, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.store"):
        assert store.apply(event) == []
    assert list(store) == ["light.kitchen"]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "malformed" in message or "not an object" in message
    assert "\n" not in message
    for value in (SECRET, "not-a-dict", "forged"):
        assert value not in caplog.text


def test_replace_with_a_non_object_leaves_the_store(
    store: EntityStore, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.store"):
        assert store.replace([1, 2]) == []
    assert list(store) == ["light.kitchen"]
    assert "snapshot is not an object" in caplog.text


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_time_is_a_malformed_record(
    bad: float, caplog: pytest.LogCaptureFixture
) -> None:
    s = EntityStore()
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.store"):
        assert s.apply({"a": {"light.x": snap(lc=bad)}}) == []
        assert s.apply({"a": {"light.y": snap(lu=bad)}}) == []
    assert "light.x" not in s and "light.y" not in s
    assert "malformed record for light.x" in caplog.text
    assert "malformed record for light.y" in caplog.text
    snapshot = {"light.ok": snap(), "light.nan": snap(lc=bad)}
    assert [c.kind for c in s.replace(snapshot)] == [ChangeKind.ADDED]
    assert s.replace(snapshot) == []


def test_non_finite_time_in_a_delta_is_skipped(store: EntityStore) -> None:
    before = store.get("light.kitchen")
    assert delta(store, "light.kitchen", {"+": {"lc": float("nan")}}) == []
    assert delta(store, "light.kitchen", {"+": {"lu": float("inf")}}) == []
    assert store.get("light.kitchen") is before


def test_entity_state_repr_hides_attributes_and_hashes() -> None:
    st = EntityState("light.a", "on", {"x": "secret-val"})
    assert "secret-val" not in repr(st)
    assert hash(st) == hash(EntityState("light.a", "on", {"x": "secret-val"}))
    assert st != EntityState("light.a", "on", {"x": "other"})


@pytest.mark.parametrize(
    "diff",
    [
        "x",
        {"+": []},
        {"+": {"s": 5}},
        {"+": {"lc": "1"}},
        {"+": {"lu": None}},
        {"+": {"c": 5}},
        {"+": {"c": {"id": 5}}},
        {"+": {"a": []}},
        {"-": {"a": "brightness"}},
        {"-": {"a": [1]}},
    ],
)
def test_malformed_delta_leaves_entity_unchanged(store: EntityStore, diff: object) -> None:
    before = store.get("light.kitchen")
    assert delta(store, "light.kitchen", diff) == []  # type: ignore[arg-type]
    assert store.get("light.kitchen") is before


def test_one_bad_record_does_not_block_the_others() -> None:
    s = EntityStore()
    changes = s.apply({"a": {"light.bad": {"s": 1}, "light.ok": snap()}})
    assert [c.entity_id for c in changes] == ["light.ok"]


def test_replace_skips_malformed_and_drops_it() -> None:
    s = EntityStore()
    s.replace({"light.a": snap()})
    changes = s.replace({"light.a": {"s": 1}, "light.b": snap()})
    assert list(s) == ["light.b"]
    assert {c.entity_id: c.kind for c in changes} == {
        "light.b": ChangeKind.ADDED,
        "light.a": ChangeKind.REMOVED,
    }


def test_redact_shows_ids_and_state_lengths_only() -> None:
    event = {
        "a": {"light.kitchen": {"s": "on", "a": {"x": SECRET}, "lc": 1.0}},
        "c": {"camera.front": {"+": {"s": "idle", "a": {"access_token": SECRET}}}},
        "r": ["sensor.gone", "bad\nid"],
    }
    text = redact(event)
    assert SECRET not in text
    assert "light.kitchen(state_len=2)" in text
    assert "camera.front(state_len=4)" in text
    assert "sensor.gone" in text
    assert "\n" not in text
    assert "<invalid-id>" in text
    st = EntityState("light.a", "on", {"x": SECRET})
    assert SECRET not in redact(st)


def test_logs_never_carry_attribute_values(
    store: EntityStore, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        store.apply({"a": {"light.bad": {"s": 1, "a": {"x": SECRET}}}})
        delta(store, "light.kitchen", {"+": {"s": 5, "a": {"x": SECRET}}})
        delta(store, "light.nope", {"+": {"a": {"x": SECRET}}})
    assert caplog.text
    assert SECRET not in caplog.text


def _full(entity_id: str, **extra: object) -> dict[str, object]:
    record: dict[str, object] = {
        "entity_id": entity_id,
        "state": "on",
        "attributes": {"friendly_name": "X"},
        "last_changed": "2026-12-01T10:00:00+00:00",
        "last_updated": "2026-12-01T10:00:05.500000+00:00",
        "context": {"id": "ctx1", "parent_id": None, "user_id": None},
    }
    record.update(extra)
    return record


def test_get_states_valid_list_parses_with_float_times() -> None:
    states = states_from_get_states([_full("light.a"), _full("sensor.b", state="5")])
    assert list(states) == ["light.a", "sensor.b"]
    a = states["light.a"]
    assert a.state == "on"
    assert a.attributes["friendly_name"] == "X"
    assert a.context_id == "ctx1"
    assert a.last_changed == 1796119200.0
    assert a.last_updated == 1796119205.5
    assert isinstance(a.last_changed, float)


def test_get_states_camera_access_token_dropped() -> None:
    record = _full("camera.door", attributes={"access_token": "SECRET-TOKEN", "x": 1})
    state = states_from_get_states([record])["camera.door"]
    assert "access_token" not in state.attributes
    assert state.attributes["x"] == 1


def test_get_states_tokenised_entity_picture_flagged() -> None:
    record = _full("camera.door", attributes={"entity_picture": "/api/camera_proxy/c?token=abc"})
    attrs = states_from_get_states([record])["camera.door"].attributes
    assert "entity_picture" not in attrs
    assert attrs[ENTITY_PICTURE_FLAG] is True


def test_get_states_malformed_entry_skipped_and_logged_by_id_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad = _full("light.bad", state="LEAKED-STATE", last_changed="not a time")
    with caplog.at_level(logging.WARNING):
        states = states_from_get_states([bad, "junk", _full("light.ok")])
    assert list(states) == ["light.ok"]
    assert "light.bad" in caplog.text
    assert "LEAKED-STATE" not in caplog.text
    assert "not a time" not in caplog.text


def test_get_states_bad_id_and_non_list() -> None:
    assert list(states_from_get_states([_full("Bad Id")])) == []
    assert dict(states_from_get_states({"a": 1})) == {}
