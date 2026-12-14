"""Isolation switches: defaults, accepted values, refused values, HA URL rules."""

import pytest

from hapanel.engine.switches import Switches

SAFE = Switches(readonly=True, actions_off=True, bridge_off=True, media_off=True, ha_url=None)


def test_defaults_when_unset_are_safe() -> None:
    assert Switches.from_env({}) == SAFE


@pytest.mark.parametrize(("value", "expected"), [("0", False), ("1", True)])
def test_readonly_valid(value: str, expected: bool) -> None:
    assert Switches.from_env({"HAPANEL_READONLY": value}).readonly is expected


@pytest.mark.parametrize("value", ["", "2", "true", "on", "off", " 1", "yes"])
def test_readonly_invalid(value: str) -> None:
    with pytest.raises(ValueError, match="HAPANEL_READONLY"):
        Switches.from_env({"HAPANEL_READONLY": value})


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("HAPANEL_ACTIONS", "actions_off"),
        ("HAPANEL_BRIDGE", "bridge_off"),
        ("HAPANEL_MEDIA", "media_off"),
    ],
)
class TestOnOff:
    @pytest.mark.parametrize(("value", "off"), [("on", False), ("off", True)])
    def test_valid(self, name: str, field: str, value: str, off: bool) -> None:
        assert getattr(Switches.from_env({name: value}), field) is off

    @pytest.mark.parametrize("value", ["", "0", "1", "ON", "Off", "true", "yes", " on"])
    def test_invalid(self, name: str, field: str, value: str) -> None:
        with pytest.raises(ValueError, match=name):
            Switches.from_env({name: value})

    def test_other_fields_stay_safe(self, name: str, field: str) -> None:
        got = Switches.from_env({name: "on"})
        assert got.readonly is True
        assert getattr(got, field) is False


def test_all_explicit_production_shape() -> None:
    got = Switches.from_env(
        {
            "HAPANEL_READONLY": "0",
            "HAPANEL_ACTIONS": "on",
            "HAPANEL_BRIDGE": "on",
            "HAPANEL_MEDIA": "on",
            "HAPANEL_HA_URL": "ws://192.0.2.10:8123/api/websocket",
        }
    )
    assert got == Switches(False, False, False, False, "ws://192.0.2.10:8123/api/websocket")


def test_switches_are_frozen() -> None:
    with pytest.raises(AttributeError):
        SAFE.readonly = False  # type: ignore[misc]


@pytest.mark.parametrize(
    "url",
    [
        "ws://192.0.2.10/api/websocket",
        "ws://192.0.2.10:8123/api/websocket",
        "wss://192.0.2.10:8123/api/websocket",
        "ws://127.0.0.1:1/api/websocket",
        "ws://[::1]:8123/api/websocket",
        "wss://[2001:db8::10]/api/websocket",
    ],
)
def test_url_accepted(url: str) -> None:
    assert Switches.from_env({"HAPANEL_HA_URL": url}).ha_url == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ws://homeassistant.local:8123/api/websocket",
        "ws://localhost:8123/api/websocket",
        "ws://ha.example.com/api/websocket",
        "ws://192.0.2.10:8123/api/websocket?x=1",
        "ws://192.0.2.10:8123/api/websocket?",
        "ws://192.0.2.10:8123/api/websocket#frag",
        "ws://user:pw@192.0.2.10:8123/api/websocket",
        "ws://user@192.0.2.10:8123/api/websocket",
        "ws://192.0.2.10:8123/",
        "ws://192.0.2.10:8123",
        "ws://192.0.2.10:8123/api/websocket/",
        "ws://192.0.2.10:8123/api/websocket/extra",
        "ws://192.0.2.10:8123/API/websocket",
        "http://192.0.2.10:8123/api/websocket",
        "https://192.0.2.10:8123/api/websocket",
        "192.0.2.10:8123/api/websocket",
        "ws://192.0.2.10:notaport/api/websocket",
        "ws://[fe80::1%25eth0]/api/websocket",
        "ws://[fe80::1%eth0]/api/websocket",
        "ws:///api/websocket",
        "ws://1/api/websocket",
    ],
)
def test_url_refused(url: str) -> None:
    with pytest.raises(ValueError, match="HAPANEL_HA_URL"):
        Switches.from_env({"HAPANEL_HA_URL": url})


def test_url_error_never_echoes_userinfo() -> None:
    with pytest.raises(ValueError, match="HAPANEL_HA_URL") as info:
        Switches.from_env({"HAPANEL_HA_URL": "ws://alice:s3cret@192.0.2.10/api/websocket"})
    assert "s3cret" not in str(info.value)
    assert "alice" not in str(info.value)


@pytest.mark.parametrize(
    "url",
    [
        " ws://192.0.2.10/api/websocket",
        "ws://192.0.2.10/api/web\nsocket",
        "ws://192.0.2.10\t/api/websocket",
        "ws://192.0.2.10/api/websocket\n",
        "ws://192.0.2.10/api/websocket ",
        "ws://192.0.2.10/api/web\rsocket",
        "ws://192.0.2.10/api/web\x7fsocket",
        "ws://192.0.2.10/api/web\x00socket",
        "WS://192.0.2.10/api/websocket",
        "Wss://192.0.2.10/api/websocket",
        "ws://192.0.2.10:/api/websocket",
        "ws://192.0.2.10:0/api/websocket",
        "ws://0.0.0.0/api/websocket",
        "ws://[::]/api/websocket",
        "ws://224.0.0.1/api/websocket",
        "ws://[ff02::1]/api/websocket",
        "ws://[::ffff:192.0.2.1]/api/websocket",
    ],
)
def test_url_refused_without_echo(url: str) -> None:
    """Values urlsplit would quietly normalise, and degenerate hosts, are refused unechoed."""
    with pytest.raises(ValueError, match="HAPANEL_HA_URL") as info:
        Switches.from_env({"HAPANEL_HA_URL": url})
    assert url not in str(info.value)
    assert url.strip() not in str(info.value)
    assert "192.0.2" not in str(info.value)
