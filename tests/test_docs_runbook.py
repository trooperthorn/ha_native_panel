"""The bench runbook (docs/BENCH.md) names the Sean-only steps in order (offline)."""

import ipaddress
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "docs" / "BENCH.md"


def _text() -> str:
    return BENCH.read_text(encoding="ascii")


def _install_section() -> str:
    text = _text()
    start = text.index("## 1. Install")
    return text[start : text.index("\n## 2.", start)]


def test_install_steps_in_order() -> None:
    section = _install_section()
    needles = [
        "Signed-By:",
        "apt install",
        "ha-address.conf",
        "daemon-reload",
        "/etc/hapanel/config.toml",
        "IPAddressAllow=",
        "sudo hapanel-set-token",
        "systemctl enable --now hapanel-shadow",
        "systemd-analyze security",
    ]
    positions = [section.index(n) for n in needles]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    numbered = re.findall(r"^(\d+)\. ", section, re.MULTILINE)
    assert numbered == [str(i) for i in range(1, 8)]


def test_config_url_after_dropin_before_token_and_enable() -> None:
    section = _install_section()
    dropin = section.index("daemon-reload")
    url = section.index("/etc/hapanel/config.toml")
    token = section.index("sudo hapanel-set-token")
    enable = section.index("systemctl enable --now")
    assert dropin < url < token < enable


def test_marked_sean_only() -> None:
    text = _text()
    assert "Sean-only" in text
    assert "## 1. Install (Sean-only)" in text
    assert "## 3. Rollback (Sean-only)" in text
    assert "No agent runs any of it" in text


def test_soak_and_rollback_content() -> None:
    text = _text()
    assert "/etc/systemd/journald.conf.d/hapanel.conf" in text
    assert "Storage=persistent" in text
    assert "SystemMaxUse=64M" in text
    for word in ("memory_peak", "memory_target", "600 MB", "20 spot checks", "--digest"):
        assert word in text
    rollback = text[text.index("## 3. Rollback") :]
    assert "systemctl disable --now hapanel-shadow" in rollback
    assert "apt purge hapanel" in rollback
    assert "Nothing on Home Assistant changes" in rollback
    assert "/etc/credstore/hapanel-ha-token" in rollback
    assert "hapanel-shadow.service.d" in rollback
    assert "daemon-reload" in rollback
    assert "long-lived access token" in rollback


def test_token_step_warns_about_shell_history() -> None:
    section = _install_section()
    start = section.index("\n5. ")
    step = section[start : section.index("\n6. ", start)]
    flat = " ".join(step.split())
    assert "hidden prompt" in flat
    assert "shell history" in flat
    warning = re.search(r"Do not pipe[^.]*\.", flat)
    assert warning is not None
    assert not re.search(r"echo\s+\S+\s*\|", flat.replace(warning.group(0), ""))


def _ipv6_literals(text: str) -> list[str]:
    found = []
    for tok in re.split(r"[\s\[\]()/,'\"]+", text):
        if ":" not in tok:
            continue
        try:
            ipaddress.ip_address(tok.strip("."))
        except ValueError:
            continue
        found.append(tok)
    return found


def test_no_ip_literal_or_token_like_string() -> None:
    text = _text()
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text)
    assert not re.search(r"\beyJ[A-Za-z0-9_-]*", text)
    assert not re.search(r"\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b", text)
    assert not re.search(r"\b[A-Za-z0-9+_]{32,}={0,2}", text)
    assert _ipv6_literals(text) == []


@pytest.mark.parametrize("literal", ["fd00::3", "[fd00::3]:8123", "ws://[fd00::3]:8123/api"])
def test_ipv6_guard_catches_literal(literal: str) -> None:
    assert _ipv6_literals(_text() + "\nHome Assistant at " + literal + " here.\n")


def test_ascii_without_em_dash() -> None:
    raw = BENCH.read_bytes()
    raw.decode("ascii")
    assert b"\xe2\x80\x94" not in raw


def _soak_section() -> str:
    text = _text()
    start = text.index("## 2.")
    return text[start : text.index("\n## 3.", start)]


def test_digest_dropin_clears_execstart() -> None:
    section = _soak_section()
    assert "digest.conf" in section
    lines = section.splitlines()
    clear = lines.index("ExecStart=")
    assert any(
        line.startswith("ExecStart=") and "--digest" in line for line in lines[clear + 1 :]
    )


def test_digest_restart_warns_about_soak_evidence() -> None:
    flat = " ".join(_soak_section().split())
    start = flat.index("Store equals Home Assistant")
    paragraph = flat[start : start + 600]
    assert ("memory_peak" in paragraph and "restart" in paragraph) or (
        "after the seven-day" in paragraph
    )


def _between(start: str, end: str) -> str:
    text = _text()
    first = text.index(start)
    return text[first : text.index(end, first)]


def _panel_install_section() -> str:
    return _between("## 4. Panel units", "\n## 5.")


def _panel_rollback_section() -> str:
    return _between("## 5. Panel rollback", "\n## Reading")


def test_panel_sections_marked_sean_only() -> None:
    text = _text()
    assert "## 4. Panel units, install (Sean-only, UNVERIFIED until M0.9)" in text
    assert "## 5. Panel rollback (Sean-only)" in text
    assert _text().index("## 3. Rollback") < text.index("## 4. Panel units")
    # The M2 sections keep their numbers.
    for heading in ("## 1. Install", "## 2. Soak evidence", "## 3. Rollback"):
        assert text.count(heading) == 1


def test_panel_install_steps_in_order() -> None:
    section = _panel_install_section()
    needles = [
        "sudo apt update`, then `apt-get -s install hapanel",
        "sudo apt install hapanel",
        "systemctl is-enabled",
        "panel-ha-address.conf.example",
        "daemon-reload",
        "systemctl disable --now hapanel-shadow",
        "systemctl start hapanel`",
        "loginctl list-sessions",
        "screen main",
        "systemd-analyze security hapanel.service",
        "systemctl enable hapanel`",
    ]
    positions = [section.index(n) for n in needles]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    assert "SSH" in section
    assert "Sean-only" in section


def test_panel_rollback_steps_in_order() -> None:
    section = _panel_rollback_section()
    needles = [
        "systemctl disable --now hapanel`",
        "systemctl stop hapanel-session",
        "systemctl start getty@tty1",
        "sudo rm /etc/systemd/system/hapanel.service.d/ha-address.conf",
        "daemon-reload",
        "systemctl enable --now hapanel-shadow",
        "apt install hapanel=",
    ]
    positions = [section.index(n) for n in needles]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    flat = " ".join(section.split())
    assert "does not return by itself" in flat
    assert "SSH access must work before the session is started" in flat
    assert "Sean-only" in section


def test_bench_section_names_every_health_field_and_cleans_up() -> None:
    from hapanel.engine.health import GuiStats

    text = _text()
    start = text.index("## 6. M3 bench acceptance")
    section = text[start : text.index("\n## Reading", start)]
    for part in GuiStats().take().split():
        assert f"`{part.split('=')[0]}`" in section, part
    assert "Sean-only" in section
    dropin = "/etc/systemd/system/hapanel.service.d/bench.conf"
    assert section.index(dropin) < section.index(f"sudo rm {dropin}")
    for tool in re.findall(r"tools/[\w./-]+\w", section):
        assert (ROOT / tool).is_file(), tool


def test_runbook_never_mentions_boot_files() -> None:
    lowered = _text().lower()
    assert "cmdline.txt" not in lowered
    assert "config.txt" not in lowered


def _example_names() -> list[str]:
    lines = (ROOT / "debian" / "hapanel.examples").read_text(encoding="ascii").split()
    return [line.rsplit("/", 1)[-1] for line in lines]


def test_every_example_has_a_manual_step_and_an_undo() -> None:
    names = _example_names()
    assert len(names) == 3
    section = _panel_install_section()
    for name in names:
        match = re.search(r"^- `" + re.escape(name) + r"`.*?(?=^- `|^## |\Z)", section, re.S | re.M)
        assert match is not None, name
        flat = " ".join(match.group(0).split())
        assert "Manual step:" in flat, name
        assert "Undo:" in flat, name


def test_output_example_never_starts_the_session() -> None:
    section = _panel_install_section()
    flat = " ".join(section.split())
    assert "systemctl restart hapanel-session" not in flat.replace("`restart` would", "")
    assert "systemctl try-restart hapanel-session" in flat
    rollback = " ".join(_panel_rollback_section().split())
    assert "do not restart the session" in rollback
    assert "systemctl restart hapanel-session" not in rollback


def test_install_section_warns_about_shadow_restart() -> None:
    flat = " ".join(_panel_install_section().split())
    assert "restart a running `hapanel-shadow`" in flat
    assert "leaves a running `hapanel-shadow` as it is" not in flat
