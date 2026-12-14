"""Layer resolver, power control and layer.json (PLAN.md 9.1, 11.1, 11.3, 11.4; D33)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.layer import (
    Content,
    LayerInputs,
    LayerLoad,
    LayerStore,
    Power,
    PowerControl,
    resolve_layer,
)

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def _inputs(**kw: object) -> LayerInputs:
    base: dict[str, object] = {
        "console_state": "normal",
        "stale": False,
        "conn": ConnState.CONNECTED,
        "offline_seconds": 0.0,
        "boot": False,
        "last_known": LayerLoad.NOT_LOCKED,
    }
    base.update(kw)
    return LayerInputs(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("state", "content", "banner"),
    [
        ("normal", Content.FULL, False),
        ("owner_override", Content.FULL, True),
        ("away_locked", Content.LOCKED, False),
        ("threat_locked", Content.LOCKED, False),
        ("unavailable", Content.LOCKED, False),
        ("unknown", Content.LOCKED, False),
        ("something_new", Content.LOCKED, False),
        ("", Content.LOCKED, False),
        (None, Content.LOCKED, False),
    ],
)
def test_fresh_console_state(state: str | None, content: Content, banner: bool) -> None:
    result = resolve_layer(_inputs(console_state=state))
    assert result.content is content
    assert result.override_banner is banner
    assert result.reconnecting is False


@pytest.mark.parametrize(
    ("last_known", "content"),
    [
        (LayerLoad.MISSING, Content.LIMITED),
        (LayerLoad.NOT_LOCKED, Content.LIMITED),
        (LayerLoad.LOCKED, Content.LOCKED),
        (LayerLoad.UNREADABLE, Content.LOCKED),
    ],
)
@pytest.mark.parametrize("conn", [ConnState.CONNECTING, ConnState.CONNECTED])
def test_boot_before_first_fresh_value(
    last_known: LayerLoad, content: Content, conn: ConnState
) -> None:
    result = resolve_layer(
        _inputs(console_state=None, stale=True, boot=True, conn=conn, last_known=last_known)
    )
    assert result.content is content


def test_boot_ignores_a_stale_normal_value() -> None:
    result = resolve_layer(_inputs(console_state="normal", stale=True, boot=True))
    assert result.content is Content.LIMITED


def test_fresh_value_ends_boot() -> None:
    result = resolve_layer(_inputs(boot=True, last_known=LayerLoad.LOCKED))
    assert result.content is Content.FULL


@pytest.mark.parametrize("stale", [True, False])
@pytest.mark.parametrize("conn", list(ConnState))
def test_persisted_unreadable_locks(stale: bool, conn: ConnState) -> None:
    result = resolve_layer(
        _inputs(persisted_unreadable=True, stale=stale, conn=conn, console_state="normal")
    )
    expected = {
        ConnState.LATCHED: Content.TOKEN_REJECTED,
        ConnState.BANNED: Content.BANNED,
        ConnState.ADMIN_REFUSED: Content.ADMIN_REFUSED,
    }.get(conn, Content.LOCKED)
    assert result.content is expected


@pytest.mark.parametrize("state", ["away_locked", "threat_locked"])
@pytest.mark.parametrize("offline", [0, 599, 600, 100000])
def test_lost_while_locked_stays_locked(state: str, offline: int) -> None:
    result = resolve_layer(
        _inputs(
            console_state=state, stale=True, conn=ConnState.RECONNECTING, offline_seconds=offline
        )
    )
    assert result.content is Content.LOCKED
    assert result.reconnecting is False


@pytest.mark.parametrize(
    ("offline", "content", "reconnecting"),
    [
        (0, Content.FULL, True),
        (599, Content.FULL, True),
        (599.9, Content.FULL, True),
        (600, Content.LIMITED, False),
        (601, Content.LIMITED, False),
    ],
)
def test_lost_while_full_offline_edges(
    offline: float, content: Content, reconnecting: bool
) -> None:
    result = resolve_layer(
        _inputs(stale=True, conn=ConnState.RECONNECTING, offline_seconds=offline)
    )
    assert result.content is content
    assert result.reconnecting is reconnecting


def test_offline_never_keeps_full() -> None:
    result = resolve_layer(
        _inputs(
            stale=True,
            conn=ConnState.RECONNECTING,
            offline_seconds=10**9,
            limited_after_seconds=None,
        )
    )
    assert result.content is Content.FULL
    assert result.reconnecting is True


def test_configured_limit_applies() -> None:
    kw = {"stale": True, "conn": ConnState.RECONNECTING, "limited_after_seconds": 120}
    assert resolve_layer(_inputs(offline_seconds=119, **kw)).content is Content.FULL  # type: ignore[arg-type]
    assert resolve_layer(_inputs(offline_seconds=120, **kw)).content is Content.LIMITED  # type: ignore[arg-type]


def test_override_banner_kept_while_stale() -> None:
    result = resolve_layer(
        _inputs(console_state="owner_override", stale=True, conn=ConnState.RECONNECTING)
    )
    assert (result.content, result.reconnecting, result.override_banner) == (
        Content.FULL,
        True,
        True,
    )


def test_stale_after_reconnect_keeps_limited_until_fresh_value() -> None:
    # Reconnected (CONNECTED) but the snapshot is not applied yet, 700 s since the last data.
    stale = _inputs(stale=True, conn=ConnState.CONNECTED, offline_seconds=700)
    assert resolve_layer(stale).content is Content.LIMITED
    fresh = _inputs(stale=False, conn=ConnState.CONNECTED, offline_seconds=0)
    assert resolve_layer(fresh).content is Content.FULL


def test_stale_value_lock_missing_locks() -> None:
    result = resolve_layer(_inputs(console_state=None, stale=True, conn=ConnState.RECONNECTING))
    assert result.content is Content.LOCKED


@pytest.mark.parametrize(
    ("conn", "content"),
    [
        (ConnState.LATCHED, Content.TOKEN_REJECTED),
        (ConnState.BANNED, Content.BANNED),
        (ConnState.ADMIN_REFUSED, Content.ADMIN_REFUSED),
    ],
)
@pytest.mark.parametrize("last_known", list(LayerLoad))
def test_no_data_screens(conn: ConnState, content: Content, last_known: LayerLoad) -> None:
    result = resolve_layer(
        _inputs(conn=conn, stale=True, boot=True, console_state=None, last_known=last_known)
    )
    assert result.content is content
    assert result.reconnecting is False
    assert (result.journal == "admin_refused") is (conn is ConnState.ADMIN_REFUSED)


def test_other_conn_states_are_not_journalled() -> None:
    for conn in (ConnState.CONNECTING, ConnState.CONNECTED, ConnState.RECONNECTING):
        assert resolve_layer(_inputs(conn=conn)).journal is None


# Power


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_power_defaults_on_and_never_idles() -> None:
    clock = _Clock()
    power = PowerControl(clock=clock)
    clock.now += 10**7
    assert power.power is Power.ON


def test_screen_commands() -> None:
    power = PowerControl(clock=_Clock())
    power.screen_off()
    assert power.power is Power.DARK
    power.screen_on()
    assert power.power is Power.ON


def test_idle_timer_edge_and_touch_resets_it() -> None:
    clock = _Clock()
    power = PowerControl(60, clock=clock)
    clock.now += 59
    assert power.power is Power.ON
    assert power.touch() is False
    clock.now += 59
    assert power.power is Power.ON
    clock.now += 1
    assert power.power is Power.DARK


def test_first_touch_after_dark_only_wakes() -> None:
    power = PowerControl(clock=_Clock())
    power.screen_off()
    assert power.touch() is True
    assert power.power is Power.ON
    assert power.touch() is False


def test_first_touch_after_idle_dark_only_wakes() -> None:
    clock = _Clock()
    power = PowerControl(30, clock=clock)
    clock.now += 31
    assert power.touch() is True
    assert power.touch() is False


# layer.json


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data), encoding="ascii")


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("normal", LayerLoad.NOT_LOCKED),
        ("owner_override", LayerLoad.NOT_LOCKED),
        ("away_locked", LayerLoad.LOCKED),
        ("threat_locked", LayerLoad.LOCKED),
        ("unavailable", LayerLoad.LOCKED),
    ],
)
def test_store_round_trip(tmp_path: Path, state: str, expected: LayerLoad) -> None:
    store = LayerStore(tmp_path / "state" / "layer.json")
    assert store.load() is LayerLoad.MISSING
    store.save(state, NOW)
    assert store.load() is expected
    data = json.loads((tmp_path / "state" / "layer.json").read_text(encoding="ascii"))
    assert data == {"version": 1, "console_state": state, "saved_at": NOW.isoformat()}


def test_store_write_leaves_no_temp_file(tmp_path: Path) -> None:
    store = LayerStore(tmp_path / "layer.json")
    store.save("normal", NOW)
    store.save("away_locked", NOW)
    assert [p.name for p in tmp_path.iterdir()] == ["layer.json"]


def test_store_failed_write_leaves_no_temp_file_and_keeps_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LayerStore(tmp_path / "layer.json")
    store.save("away_locked", NOW)

    def boom(src: str, dst: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr("hapanel.engine.layer.os.replace", boom)
    with pytest.raises(OSError):
        store.save("normal", NOW)
    assert [p.name for p in tmp_path.iterdir()] == ["layer.json"]
    assert store.load() is LayerLoad.LOCKED


@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        b"",
        b"\xff\xfe",
        b"[]",
        b"null",
        json.dumps({"version": 2, "console_state": "normal", "saved_at": "x"}).encode(),
        json.dumps({"version": True, "console_state": "normal", "saved_at": "x"}).encode(),
        json.dumps({"version": "1", "console_state": "normal", "saved_at": "x"}).encode(),
        json.dumps({"console_state": "normal", "saved_at": "x"}).encode(),
        json.dumps({"version": 1, "saved_at": "x"}).encode(),
        json.dumps({"version": 1, "console_state": 3, "saved_at": "x"}).encode(),
        json.dumps({"version": 1, "console_state": "normal", "saved_at": 5}).encode(),
        b"[" * 100000,
    ],
)
def test_store_unreadable(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "layer.json"
    path.write_bytes(content)
    assert LayerStore(path).load() is LayerLoad.UNREADABLE


def test_unreadable_flag_locks_a_fresh_normal_console_state() -> None:
    inputs = _inputs(persisted_unreadable=True, console_state="normal", stale=False)
    assert resolve_layer(inputs).content is Content.LOCKED
    assert resolve_layer(_inputs(persisted_unreadable=False)).content is Content.FULL


def test_store_unreadable_flag_clears_after_a_successful_save(tmp_path: Path) -> None:
    path = tmp_path / "layer.json"
    path.write_bytes(b"{not json")
    store = LayerStore(path)
    assert store.unreadable is False  # nothing is read before load
    assert store.load() is LayerLoad.UNREADABLE
    assert store.unreadable is True
    store.save("normal", NOW)
    assert store.unreadable is False
    assert store.load() is LayerLoad.NOT_LOCKED
    assert store.unreadable is False


def test_store_unreadable_flag_stays_when_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "layer.json"
    path.write_bytes(b"{not json")
    store = LayerStore(path)
    store.load()

    def boom(src: str, dst: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr("hapanel.engine.layer.os.replace", boom)
    with pytest.raises(OSError):
        store.save("normal", NOW)
    assert store.unreadable is True
    monkeypatch.undo()
    store.save("normal", NOW)
    assert store.unreadable is False


def test_store_directory_in_place_of_file_is_unreadable(tmp_path: Path) -> None:
    path = tmp_path / "layer.json"
    path.mkdir()
    assert LayerStore(path).load() is LayerLoad.UNREADABLE


def test_boot_with_each_layer_file_state(tmp_path: Path) -> None:
    path = tmp_path / "layer.json"
    store = LayerStore(path)
    cases: list[tuple[str | None, Content]] = [
        (None, Content.LIMITED),
        ("normal", Content.LIMITED),
        ("away_locked", Content.LOCKED),
        ("corrupt", Content.LOCKED),
    ]
    for state, expected in cases:
        path.unlink(missing_ok=True)
        if state == "corrupt":
            path.write_text("{", encoding="ascii")
        elif state is not None:
            store.save(state, NOW)
        loaded = store.load()
        result = resolve_layer(
            _inputs(console_state=None, stale=True, boot=True, last_known=loaded)
        )
        assert result.content is expected
