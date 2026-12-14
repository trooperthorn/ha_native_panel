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
        "gh attestation verify",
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
