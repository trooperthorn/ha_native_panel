"""The shipped panel unit (hapanel.service), checked as text (offline)."""

import re
from pathlib import Path

import pytest

from hapanel.engine.config import CREDENTIAL_FILE_NAME
from hapanel.engine.switches import Switches, check_live_switches

DATA = Path(__file__).resolve().parent.parent / "data" / "systemd"
UNIT = DATA / "hapanel.service"
SESSION = DATA / "hapanel-session.service"

Sections = dict[str, dict[str, list[str]]]


def _parse(text: str) -> Sections:
    sections: Sections = {}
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
def unit() -> Sections:
    return _parse(UNIT.read_text(encoding="ascii"))


def _one(unit: Sections, section: str, key: str) -> str:
    values = unit[section][key]
    assert len(values) == 1
    return values[0]


def _env(unit: Sections) -> dict[str, str]:
    pairs = (item for line in unit["Service"]["Environment"] for item in line.split())
    return dict(item.split("=", 1) for item in pairs)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("Unit", "Description", "Home Assistant panel, wall display"),
        ("Unit", "Documentation", "man:hapanel(1)"),
        ("Unit", "Requires", "hapanel-session.service"),
        (
            "Unit",
            "After",
            "hapanel-session.service hapanel-shadow.service network-online.target",
        ),
        ("Unit", "Wants", "network-online.target"),
        ("Unit", "Conflicts", "hapanel-shadow.service"),
        ("Unit", "StartLimitIntervalSec", "300"),
        ("Unit", "StartLimitBurst", "5"),
        ("Unit", "OnFailure", "hapanel-recovery.service hapanel-retry.service"),
        ("Service", "Type", "notify"),
        ("Service", "ExecStart", "/usr/bin/hapanel panel --config /etc/hapanel/config.toml"),
        ("Service", "User", "hapanel"),
        ("Service", "SupplementaryGroups", "video render"),
        ("Service", "ImportCredential", "hapanel-pin"),
        ("Service", "StateDirectory", "hapanel"),
        ("Service", "StateDirectoryMode", "0700"),
        ("Service", "CacheDirectory", "hapanel"),
        ("Service", "WatchdogSec", "30s"),
        ("Service", "Restart", "always"),
        ("Service", "RestartSec", "5"),
        # Without it OnFailure= can fire at every crash, not only at the start limit.
        ("Service", "RestartMode", "direct"),
        ("Service", "NoNewPrivileges", "yes"),
        ("Service", "CapabilityBoundingSet", ""),
        ("Service", "AmbientCapabilities", ""),
        ("Service", "ProtectSystem", "strict"),
        ("Service", "ProtectHome", "yes"),
        ("Service", "PrivateTmp", "yes"),
        ("Service", "DevicePolicy", "closed"),
        ("Service", "DeviceAllow", "char-drm rw"),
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
        ("Install", "WantedBy", "multi-user.target"),
    ],
)
def test_directive(unit: Sections, section: str, key: str, value: str) -> None:
    assert _one(unit, section, key) == value


def test_switches_are_the_exact_four_and_pass_the_live_check(unit: Sections) -> None:
    env = _env(unit)
    wanted = {
        "HAPANEL_READONLY": "1",
        "HAPANEL_ACTIONS": "off",
        "HAPANEL_BRIDGE": "off",
        "HAPANEL_MEDIA": "stills",
    }
    assert {k: v for k, v in env.items() if k.startswith("HAPANEL_")} == wanted
    switches = Switches.from_env(env)
    assert switches.media_stills
    check_live_switches(switches)


def test_display_environment(unit: Sections) -> None:
    env = _env(unit)
    assert env["QT_QPA_PLATFORM"] == "wayland"
    assert env["XDG_RUNTIME_DIR"] == "/run/hapanel-session"
    assert env["WAYLAND_DISPLAY"] == "wayland-0"
    for name in ("XDG_CACHE_HOME", "MESA_SHADER_CACHE_DIR", "QML_DISK_CACHE_PATH"):
        assert env[name].startswith("/var/cache/hapanel")


def test_runtime_dir_is_the_session_units(unit: Sections) -> None:
    session = _parse(SESSION.read_text(encoding="ascii"))
    assert f"/run/{_one(session, 'Service', 'RuntimeDirectory')}" == _env(unit)["XDG_RUNTIME_DIR"]


def test_credential(unit: Sections) -> None:
    name, _, path = _one(unit, "Service", "LoadCredential").partition(":")
    assert name == CREDENTIAL_FILE_NAME
    assert path == f"/etc/credstore/{CREDENTIAL_FILE_NAME}"


def test_socket_wait_is_bounded(unit: Sections) -> None:
    pre = _one(unit, "Service", "ExecStartPre")
    assert pre.startswith("/bin/sh -c ")
    assert "/run/hapanel-session/wayland-0" in pre
    bound = re.search(r"\$\$i -lt (\d+)", pre)
    assert bound is not None
    assert 0 < int(bound.group(1)) <= 100
    assert "sleep" in pre
    assert "i=$$((i+1))" in pre
    # The final test makes the step fail when the socket never appears.
    assert pre.rstrip("'").endswith("[ -S /run/hapanel-session/wayland-0 ]")


def test_forbidden_content(unit: Sections) -> None:
    text = UNIT.read_text(encoding="ascii")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    service = unit["Service"]
    for key in (
        "IPAddressAllow",
        "RestartPreventExitStatus",
        "PrivateDevices",
        "MemoryDenyWriteExecute",
        "MemoryMax",
    ):
        assert key not in service
    assert "OnFailure" not in service
    for word in ("HAPANEL_HA_URL", "HAPANEL_FAKE", "%U", "%u"):
        assert word not in code
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", code)
    assert "ws://" not in code
    assert "http" not in code


def test_directives_stay_in_their_sections(unit: Sections) -> None:
    assert set(unit) == {"Unit", "Service", "Install"}
    assert not {k for k in unit["Service"] if k.startswith("StartLimit")}
    assert "WantedBy" not in unit["Service"]


def test_unverified_items_are_marked() -> None:
    head = UNIT.read_text(encoding="ascii").split("[Unit]")[0]
    assert "UNVERIFIED" in head
    for item in ("M0.9", "U15", "U16", "U43", "MemoryDenyWriteExecute", "DeviceAllow"):
        assert item in head


def test_ascii_without_em_dash() -> None:
    raw = UNIT.read_bytes()
    raw.decode("ascii")
    assert b"\r" not in raw
    assert b"\xe2\x80\x94" not in raw
