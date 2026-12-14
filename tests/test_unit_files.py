"""The shipped systemd unit for the M2 headless shadow, checked as text (offline)."""

from pathlib import Path

import pytest

from hapanel.engine.config import CREDENTIAL_FILE_NAME

UNIT = Path(__file__).resolve().parent.parent / "data" / "systemd" / "hapanel-shadow.service"


def _parse(text: str) -> dict[str, dict[str, list[str]]]:
    sections: dict[str, dict[str, list[str]]] = {}
    current = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            sections.setdefault(current, {})
            continue
        key, sep, value = line.partition("=")
        assert sep, f"not a directive: {line!r}"
        assert current, "directive outside a section"
        sections[current].setdefault(key.strip(), []).append(value.strip())
    return sections


@pytest.fixture(scope="module")
def unit() -> dict[str, dict[str, list[str]]]:
    return _parse(UNIT.read_text(encoding="ascii"))


def _one(unit: dict[str, dict[str, list[str]]], section: str, key: str) -> str:
    values = unit[section][key]
    assert len(values) == 1
    return values[0]


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("Unit", "Description", "Home Assistant panel, headless read-only shadow"),
        ("Unit", "After", "network-online.target"),
        ("Unit", "Wants", "network-online.target"),
        ("Unit", "StartLimitIntervalSec", "300"),
        ("Unit", "StartLimitBurst", "5"),
        ("Service", "Type", "notify"),
        ("Service", "ExecStart", "/usr/bin/hapanel shadow --config /etc/hapanel/config.toml"),
        ("Service", "User", "hapanel"),
        ("Service", "StateDirectory", "hapanel"),
        ("Service", "StateDirectoryMode", "0700"),
        ("Service", "WatchdogSec", "30s"),
        ("Service", "Restart", "always"),
        ("Service", "RestartSec", "5"),
        ("Service", "RestartPreventExitStatus", "5 7"),
        ("Service", "NoNewPrivileges", "yes"),
        ("Service", "CapabilityBoundingSet", ""),
        ("Service", "AmbientCapabilities", ""),
        ("Service", "ProtectSystem", "strict"),
        ("Service", "ProtectHome", "yes"),
        ("Service", "PrivateTmp", "yes"),
        ("Service", "PrivateDevices", "yes"),
        ("Service", "IPAddressDeny", "any"),
        ("Service", "RestrictAddressFamilies", "AF_UNIX AF_INET AF_INET6 AF_NETLINK"),
        ("Service", "RestrictNamespaces", "yes"),
        ("Service", "LockPersonality", "yes"),
        ("Service", "RestrictSUIDSGID", "yes"),
        ("Service", "ProtectKernelTunables", "yes"),
        ("Service", "ProtectKernelModules", "yes"),
        ("Service", "ProtectKernelLogs", "yes"),
        ("Service", "ProtectControlGroups", "yes"),
        ("Service", "ProtectClock", "yes"),
        ("Service", "ProtectHostname", "yes"),
        ("Service", "SystemCallFilter", "@system-service"),
        ("Service", "SystemCallErrorNumber", "EPERM"),
        ("Service", "SystemCallArchitectures", "native"),
        ("Service", "UMask", "0077"),
        ("Service", "MemoryDenyWriteExecute", "yes"),
        ("Install", "WantedBy", "multi-user.target"),
    ],
)
def test_directive(
    unit: dict[str, dict[str, list[str]]], section: str, key: str, value: str
) -> None:
    assert _one(unit, section, key) == value


def test_switches_are_explicit(unit: dict[str, dict[str, list[str]]]) -> None:
    env = dict(item.split("=", 1) for item in _one(unit, "Service", "Environment").split())
    assert env == {
        "HAPANEL_READONLY": "1",
        "HAPANEL_ACTIONS": "off",
        "HAPANEL_BRIDGE": "off",
        "HAPANEL_MEDIA": "off",
    }


def test_credential_name_and_absolute_path(unit: dict[str, dict[str, list[str]]]) -> None:
    name, _, path = _one(unit, "Service", "LoadCredential").partition(":")
    assert name == CREDENTIAL_FILE_NAME
    assert path.startswith("/")
    assert path == f"/etc/credstore/{CREDENTIAL_FILE_NAME}"


def test_no_address_allow_and_no_memory_cap(unit: dict[str, dict[str, list[str]]]) -> None:
    service = unit["Service"]
    assert "IPAddressAllow" not in service
    assert "MemoryMax" not in service
    assert "OnFailure" not in service
    assert "OnFailure" not in unit["Unit"]


def test_directives_stay_in_their_sections(unit: dict[str, dict[str, list[str]]]) -> None:
    assert set(unit) == {"Unit", "Service", "Install"}
    assert not {k for k in unit["Service"] if k.startswith("StartLimit")}
    assert "WantedBy" not in unit["Service"]


def test_no_display_session_settings(unit: dict[str, dict[str, list[str]]]) -> None:
    keys = {k.lower() for k in unit["Service"]}
    forbidden = ("pam", "tty", "wayland", "bridge", "xdg", "devicepolicy", "deviceallow")
    assert not [k for k in keys if any(word in k for word in forbidden)]
    env = _one(unit, "Service", "Environment")
    assert "WAYLAND" not in env
    assert "XDG_RUNTIME_DIR" not in env


def test_unverified_items_are_marked() -> None:
    text = UNIT.read_text(encoding="ascii")
    assert "UNVERIFIED" in text
    for item in ("PrivateDevices", "MemoryDenyWriteExecute", "AF_NETLINK"):
        assert item in text.split("[Unit]")[0]


def test_ascii_without_em_dash() -> None:
    raw = UNIT.read_bytes()
    raw.decode("ascii")
    assert b"\r" not in raw
    assert "\u2014" not in raw.decode("ascii")
