"""The labwc session unit, its labwc configuration and the PAM file (offline, text only)."""

import configparser
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIT = ROOT / "data" / "systemd" / "hapanel-session.service"
LABWC = ROOT / "data" / "labwc"


def _unit_text() -> str:
    return UNIT.read_text(encoding="ascii")


def _sections() -> dict[str, dict[str, str]]:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read_string(_unit_text())
    return {name: dict(parser[name]) for name in parser.sections()}


def test_unit_directives() -> None:
    sections = _sections()
    assert set(sections) == {"Unit", "Service"}
    unit, service = sections["Unit"], sections["Service"]
    assert unit["Documentation"] == "man:hapanel(1)"
    assert unit["Conflicts"] == "getty@tty1.service"
    assert unit["After"] == "getty@tty1.service systemd-user-sessions.service"
    assert unit["StartLimitIntervalSec"] == "300"
    assert unit["StartLimitBurst"] == "5"
    assert service["Type"] == "simple"
    assert service["User"] == "hapanel"
    assert service["PAMName"] == "hapanel-session"
    assert service["TTYPath"] == "/dev/tty1"
    assert service["StandardInput"] == "tty-fail"
    for key in ("TTYReset", "TTYVHangup", "TTYVTDisallocate"):
        assert service[key] == "yes"
    assert service["Restart"] == "always"
    assert service["RuntimeDirectory"] == "hapanel-session"
    assert service["RuntimeDirectoryMode"] == "0700"
    assert service["ExecStart"] == (
        "/usr/bin/env XDG_RUNTIME_DIR=/run/hapanel-session /usr/bin/labwc -C /etc/hapanel/labwc"
    )
    assert service["RestrictAddressFamilies"] == "AF_UNIX AF_NETLINK"
    assert service["IPAddressDeny"] == "any"
    assert "NotifyAccess" not in service
    assert "Environment" not in service
    # Any of these makes the device cgroup an allow-list, which could deny tty1 and the GPU.
    for key in ("ProtectClock", "DeviceAllow", "DevicePolicy", "PrivateDevices"):
        assert key not in service


def test_no_install_section_so_only_the_panel_unit_pulls_it_in() -> None:
    assert "[Install]" not in _unit_text().splitlines()
    assert "Install" not in _sections()
    assert "WantedBy" not in _unit_text()


def test_unit_has_no_credential_switch_address_or_uid_specifier() -> None:
    text = _unit_text()
    assert "LoadCredential" not in text
    assert "HAPANEL_" not in text
    assert "%U" not in text and "%u" not in text
    assert "IPAddressAllow" not in text
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", text)
    assert "://" not in text


def test_header_names_every_unverified_item() -> None:
    header = _unit_text().split("[Unit]", 1)[0]
    assert "UNVERIFIED" in header
    for item in (
        "M0.9",
        "H6",
        "pam_systemd",
        "NotifyAccess=all",
        "IPAddressDeny=",
        "RestrictAddressFamilies=AF_UNIX AF_NETLINK",
        "session scope",
        "PAMName=",
    ):
        assert item in header, item


def _actions(root: ET.Element) -> list[str]:
    return [a.get("name", "") for a in root.iter("action")]


def test_rc_xml_maps_touch_to_the_output_the_rotation_example_names() -> None:
    # Unmapped touch does not follow the wlr-randr transform (seen on the Pi).
    root = ET.parse(LABWC / "rc.xml").getroot()  # noqa: S314 - repo file
    touches = root.findall("touch")
    assert [t.attrib for t in touches] == [{"mapToOutput": "HDMI-A-1"}]
    example = LABWC.parent / "examples" / "labwc-output.sh.example"
    assert "wlr-randr --output HDMI-A-1 " in example.read_text(encoding="ascii")


def test_rc_xml_has_one_harmless_keybind_and_no_escape_action() -> None:
    root = ET.parse(LABWC / "rc.xml").getroot()  # noqa: S314 - repo file
    assert root.tag == "labwc_config"
    keybinds = list(root.iter("keybind"))
    assert len(keybinds) == 1
    assert [a.get("name") for a in keybinds[0].iter("action")] == ["Focus"]
    assert root.find("keyboard/default") is None
    assert root.find("mouse/default") is None
    names = _actions(root)
    for banned in ("Execute", "ToggleFullscreen", "ShowMenu", "Exit", "Close", "Reconfigure"):
        assert banned not in names
    assert "Maximize" in names
    rule = root.find("windowRules/windowRule")
    assert rule is not None
    assert rule.get("identifier") == "*"
    assert rule.findtext("serverDecoration") == "no"
    # No mousebind opens a menu (the root menu is empty as well).
    for mousebind in root.iter("mousebind"):
        assert [a.get("name") for a in mousebind.iter("action")] == ["Focus"]


def test_menu_xml_root_menu_is_empty() -> None:
    root = ET.parse(LABWC / "menu.xml").getroot()  # noqa: S314 - repo file
    menus = list(root.iter("menu"))
    assert len(menus) == 1
    assert menus[0].get("id") == "root-menu"
    assert len(menus[0]) == 0
    assert not list(root.iter("item"))
    assert "Execute" not in (LABWC / "menu.xml").read_text(encoding="ascii")


def test_autostart_has_no_shebang_and_runs_only_the_output_file() -> None:
    text = (LABWC / "autostart").read_text(encoding="ascii")
    assert not text.startswith("#!")
    code = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert code == [
        "if [ -f /etc/hapanel/labwc-output.sh ]; then",
        ". /etc/hapanel/labwc-output.sh",
        "fi",
    ]
    assert not (ROOT / "data" / "labwc" / "labwc-output.sh").exists()
    assert not (ROOT / "data" / "labwc-output.sh").exists()


def test_pam_file_has_only_account_and_session_lines() -> None:
    text = (ROOT / "data" / "pam.d" / "hapanel-session").read_text(encoding="ascii")
    lines = [ln.split() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines
    assert {ln[0] for ln in lines} == {"account", "session"}
    modules = {ln[2] for ln in lines}
    assert modules == {"pam_unix.so", "pam_systemd.so"}
    assert any(ln[0] == "account" and ln[2] == "pam_unix.so" for ln in lines)
    assert any(ln[0] == "session" and ln[2] == "pam_systemd.so" for ln in lines)


def test_shadow_unit_still_has_its_install_section_and_switches() -> None:
    text = (ROOT / "data" / "systemd" / "hapanel-shadow.service").read_text(encoding="ascii")
    assert "[Install]\nWantedBy=multi-user.target" in text
    assert "HAPANEL_MEDIA=off" in text
    assert "Conflicts" not in text
