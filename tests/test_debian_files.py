"""Debian packaging files, checked as text (offline; the .deb is built only in CI)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEBIAN = ROOT / "debian"
ALLOWED_DEPENDS = {"${misc:Depends}", "${python3:Depends}"}


def _text(name: str) -> str:
    return (DEBIAN / name).read_text(encoding="ascii")


def _binary_stanza() -> dict[str, str]:
    stanzas = _text("control").split("\n\n")
    binary = next(s for s in stanzas if s.startswith("Package:"))
    fields: dict[str, str] = {}
    key = ""
    for line in binary.splitlines():
        if line[:1] in (" ", "\t"):
            fields[key] += "\n" + line.strip()
        else:
            key, _, value = line.partition(":")
            fields[key] = value.strip()
    return fields


def test_control_depends_allowlist() -> None:
    depends = {d.strip() for d in _binary_stanza()["Depends"].split(",") if d.strip()}
    assert depends == ALLOWED_DEPENDS
    lowered = _text("control").lower()
    for banned in ("pyside6", "python3-gi", "gir1.2", "pip"):
        assert banned not in lowered


def test_control_basics() -> None:
    text = _text("control")
    assert _binary_stanza()["Architecture"] == "all"
    assert _binary_stanza()["Package"] == "hapanel"
    assert re.search(r"^Source: hapanel$", text, re.M)
    assert re.search(r"^Rules-Requires-Root: no$", text, re.M)
    assert "python3-setuptools (>= 77)" in text
    assert "debhelper-compat (= 13)" in text
    for dep in ("dh-python", "pybuild-plugin-pyproject"):
        assert dep in text


def test_rules() -> None:
    text = _text("rules")
    assert "--no-enable --no-start --restart-after-upgrade" in text
    assert "--no-stop-on-upgrade" not in text
    assert "/usr/sbin" in text
    assert "hapanel-set-token" in text
    assert "ln -s" not in text
    assert "symlink" not in text.lower()
    assert "systemctl" not in text
    assert "cp data/systemd/hapanel-shadow.service debian/hapanel.hapanel-shadow.service" in text
    assert "cp data/sysusers.d/hapanel.conf debian/hapanel.sysusers" in text
    assert "override_dh_auto_test:\n\n" in text


def test_source_format_native() -> None:
    assert _text("source/format").strip() == "3.0 (native)"


def test_changelog_matches_pyproject() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="ascii"))["project"][
        "version"
    ]
    first = _text("changelog").splitlines()[0]
    assert first.startswith(f"hapanel ({version}) ")


def test_install_and_copyright() -> None:
    install = _text("hapanel.install").split()
    assert install == [
        "data/config.toml",
        "etc/hapanel",
        "data/systemd/hapanel-shadow.service.d/ha-address.conf.example",
        "etc/hapanel",
    ]
    assert "Apache-2.0" in _text("copyright")


def test_sources_exist() -> None:
    for rel in (
        "data/systemd/hapanel-shadow.service",
        "data/sysusers.d/hapanel.conf",
        "data/config.toml",
        "data/systemd/hapanel-shadow.service.d/ha-address.conf.example",
    ):
        assert (ROOT / rel).is_file()


def test_ascii_no_em_dash_and_lf() -> None:
    for path in DEBIAN.rglob("*"):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        raw.decode("ascii")
        assert b"\r" not in raw, path
        assert "\u2014" not in raw.decode("ascii")
