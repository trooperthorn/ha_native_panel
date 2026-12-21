"""The drop-in example, sysusers.d entry and default config, checked as text (offline)."""

import hashlib
import re
from pathlib import Path

import pytest

from hapanel.engine.config import load_config

DATA = Path(__file__).resolve().parent.parent / "data"
EXAMPLE = DATA / "systemd" / "hapanel-shadow.service.d" / "ha-address.conf.example"
PANEL_EXAMPLE = DATA / "systemd" / "hapanel.service.d" / "panel-ha-address.conf.example"
SYSUSERS = DATA / "sysusers.d" / "hapanel.conf"
CONFIG = DATA / "config.toml"
IPV4 = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


def test_example_dropin() -> None:
    text = EXAMPLE.read_text(encoding="ascii")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines == ["[Service]", "IPAddressAllow=<ha-ip>/32"]
    assert "<ha-ip>" in text
    assert not IPV4.search(text)


def test_panel_example_dropin() -> None:
    text = PANEL_EXAMPLE.read_text(encoding="ascii")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines == ["[Service]", "IPAddressAllow=<ha-ip>/32"]
    assert "<ha-ip>" in text
    assert not IPV4.search(text)
    assert "/etc/systemd/system/hapanel.service.d/" in text


def test_shipped_bytes_do_not_change_by_accident() -> None:
    pins = {
        CONFIG: "8b9b0a55517b299966d02096cf48e53c606adf3e4272f8996369d6fad7ae50fd",
        EXAMPLE: "a841434e8b415d66774c8f32f297ebc684f3e31d2c967f0b1f4f9cb353d149ea",
    }
    for path, digest in pins.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, path.name


def test_sysusers_line_exact() -> None:
    text = SYSUSERS.read_text(encoding="ascii")
    lines = [ln for ln in text.splitlines() if not ln.startswith("#")]
    assert lines == ['u hapanel - "hapanel panel" /var/lib/hapanel /usr/sbin/nologin']


def test_no_tmpfiles_d() -> None:
    assert not (DATA / "tmpfiles.d").exists()


def test_default_config_loads() -> None:
    text = CONFIG.read_text(encoding="ascii")
    assert not IPV4.search(text)
    assert load_config(CONFIG).ha_url is None


@pytest.mark.parametrize("path", [EXAMPLE, PANEL_EXAMPLE, SYSUSERS, CONFIG], ids=lambda p: p.name)
def test_ascii_without_em_dash(path: Path) -> None:
    data = path.read_bytes()
    data.decode("ascii")
    assert b"\xe2\x80\x94" not in data
    assert b"\r" not in data
