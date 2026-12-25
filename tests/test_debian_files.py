"""Debian packaging files, checked as text (offline; the .deb is built only in CI)."""

import re
import tomllib
from pathlib import Path

import pytest

from hapanel import cli

ROOT = Path(__file__).resolve().parent.parent
DEBIAN = ROOT / "debian"
ALLOWED_DEPENDS = {
    "${misc:Depends}",
    "${python3:Depends}",
    "python3-pyside6.qtcore",
    "python3-pyside6.qtgui",
    "python3-pyside6.qtqml",
    "python3-pyside6.qtquick",
    "python3-pyside6.qtnetwork",
    "qml6-module-qtquick",
    "qml6-module-qtquick-shapes",
    "qml6-module-qtquick-controls",
    "qml6-module-qtquick-layouts",
    "qml6-module-qtquick3d",
    "qt6-wayland",
    "fonts-roboto",
    "fonts-noto-color-emoji",
    "labwc",
    "wlr-randr",
    "wlopm",
}


EXAMPLES = (
    "data/examples/labwc-output.sh.example",
    "data/examples/logind-hapanel.conf.example",
    "data/examples/udev-touch.rules.example",
)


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
    for banned in ("vectorimage", "markdown-it"):
        assert banned not in lowered
    assert not re.search(r"\bpip\b", lowered)


def test_the_live_video_packages_are_only_suggested() -> None:
    """The packaged unit shows stills, so an install must not pull GStreamer in."""
    suggests = {d.strip() for d in _binary_stanza()["Suggests"].split(",") if d.strip()}
    assert suggests == {
        "gstreamer1.0-alsa", "gstreamer1.0-gl", "gstreamer1.0-nice", "gstreamer1.0-plugins-bad",
        "gstreamer1.0-plugins-base",
        "gstreamer1.0-plugins-good", "gstreamer1.0-qt6", "python3-gi", "gir1.2-gst-plugins-bad-1.0",
    }
    assert "Recommends" not in _binary_stanza()


def test_description_covers_panel_shadow_and_token_tool() -> None:
    description = _binary_stanza()["Description"]
    assert "engine" not in description.split("\n")[0].lower()
    assert "only an engine" not in description.lower()
    for word in ("panel", "shadow", "hapanel-set-token"):
        assert word in description.lower()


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
    # The retry holds the screen while it waits, so an upgrade must not restart it.
    assert text.count("--no-stop-on-upgrade") == 1
    retry = "\tdh_installsystemd --name=hapanel-retry --no-enable --no-start --no-stop-on-upgrade\n"
    assert retry in text
    assert "/usr/sbin" in text
    assert "hapanel-set-token" in text
    assert "ln -s" not in text
    assert "symlink" not in text.lower()
    assert "systemctl" not in text
    assert "cp data/systemd/hapanel-shadow.service debian/hapanel.hapanel-shadow.service" in text
    assert "cp data/sysusers.d/hapanel.conf debian/hapanel.sysusers" in text
    assert "cp data/systemd/hapanel.service debian/hapanel.hapanel.service" in text
    for name in ("hapanel", "hapanel-shadow", "hapanel-session", "hapanel-recovery"):
        call = f"\tdh_installsystemd --name={name} --no-enable --no-start --restart-after-upgrade\n"
        assert call in text
    assert text.count("dh_installsystemd --name=") == 5
    for name in ("hapanel-session", "hapanel-recovery", "hapanel-retry"):
        assert f"cp data/systemd/{name}.service debian/hapanel.{name}.service" in text
        clean = text.split("execute_after_dh_clean:\n", 1)[1]
        assert f"debian/hapanel.{name}.service" in clean
    docs = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    packaging = docs.split("**Debian packaging (M2", 1)[1].split("\n\n", 1)[0]
    for name in re.findall(r"dh_installsystemd --name=(\S+)", text):
        assert f"`--name={name}`" in packaging
    # dh_installsysusers is not in the compat 13 sequence, so the override must call it.
    override = text.split("override_dh_installsystemd:\n", 1)[1].split("\n\n", 1)[0]
    assert "\tdh_installsysusers" in override
    assert "execute_before_dh_installsysusers" not in text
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
        "data/systemd/hapanel.service.d/panel-ha-address.conf.example",
        "etc/hapanel",
        "data/systemd/hapanel.service.d/panel-live-video.conf.example",
        "etc/hapanel",
        "data/labwc/rc.xml",
        "etc/hapanel/labwc",
        "data/labwc/menu.xml",
        "etc/hapanel/labwc",
        "data/labwc/autostart",
        "etc/hapanel/labwc",
        "data/pam.d/hapanel-session",
        "etc/pam.d",
    ]
    assert "Apache-2.0" in _text("copyright")


def test_sources_exist() -> None:
    for rel in (
        "data/systemd/hapanel-shadow.service",
        "data/sysusers.d/hapanel.conf",
        "data/config.toml",
        "data/systemd/hapanel-shadow.service.d/ha-address.conf.example",
        "data/systemd/hapanel-session.service",
        "data/systemd/hapanel-recovery.service",
        "data/systemd/hapanel-retry.service",
        "data/systemd/hapanel.service",
        "data/systemd/hapanel.service.d/panel-ha-address.conf.example",
        "data/systemd/hapanel.service.d/panel-live-video.conf.example",
        "data/labwc/rc.xml",
        "data/labwc/menu.xml",
        "data/labwc/autostart",
        "data/pam.d/hapanel-session",
        *EXAMPLES,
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


MAN_PAGES = ("hapanel.1", "hapanel-set-token.8", "hapanel-set-pin.8")


def _exit_constants(module: str) -> dict[str, int]:
    text = (ROOT / "src" / "hapanel" / f"{module}.py").read_text(encoding="ascii")
    return {m[1]: int(m[2]) for m in re.finditer(r"^(EXIT_[A-Z_]+) = (\d+)$", text, re.M)}


def _exit_status_section(page: str) -> str:
    return _text(page).split(".SH EXIT STATUS", 1)[1].split(".SH ", 1)[0]


def _documented_codes(page: str) -> set[int]:
    return {int(m[1]) for m in re.finditer(r"^\.B (\d+)$", _exit_status_section(page), re.M)}


def test_man_pages_listed_and_ascii() -> None:
    assert _text("hapanel.manpages").split() == [f"debian/{name}" for name in MAN_PAGES]
    for name in MAN_PAGES:
        assert (DEBIAN / name).is_file()
        _text(name)
        assert _text(name).startswith(".TH ")
        for section in ("NAME", "SYNOPSIS", "DESCRIPTION", "EXIT STATUS", "FILES"):
            assert f".SH {section}\n" in _text(name), (name, section)


def test_hapanel_man_page_names_every_exit_code() -> None:
    codes = set(_exit_constants("shadow").values()) | set(_exit_constants("cli").values())
    assert {0, 1, 5, 6, 7} <= codes
    assert codes | {2} <= _documented_codes("hapanel.1")


def test_usage_error_exits_2() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main([])
    assert raised.value.code == 2


def test_set_token_man_page_names_every_exit_code() -> None:
    codes = set(_exit_constants("settoken").values())
    assert codes == {0, 1, 2}
    assert codes <= _documented_codes("hapanel-set-token.8")


def test_set_pin_man_page_names_every_exit_code() -> None:
    codes = set(_exit_constants("setpin").values())
    assert codes == {0, 1, 2} and codes <= _documented_codes("hapanel-set-pin.8")


def test_the_pin_hash_library_maps_to_its_debian_name() -> None:
    assert _text("py3dist-overrides") == "argon2-cffi python3-argon2\n"


def test_man_pages_contain_no_token_example() -> None:
    for name in MAN_PAGES:
        assert "eyJ" not in _text(name)


def test_lintian_overrides_are_exactly_these_documented_tags() -> None:
    lines = _text("hapanel.lintian-overrides").splitlines()
    tags = [ln for ln in lines if ln.strip() and not ln.startswith("#")]
    assert tags == [
        "hapanel: initial-upload-closes-no-bugs",
        "hapanel: duplicate-font-file *hapanel/assets/mdi/materialdesignicons-webfont.ttf*",
    ]
    for tag in tags:
        assert lines[lines.index(tag) - 1].startswith("#")


TRIGGER_PATHS = (
    "/usr/lib/python3.13",
    "/usr/lib/python3/dist-packages",
    "/usr/lib/aarch64-linux-gnu/libssl.so.3",
    "/usr/lib/aarch64-linux-gnu/libcrypto.so.3",
    "/usr/lib/x86_64-linux-gnu/libssl.so.3",
    "/usr/lib/x86_64-linux-gnu/libcrypto.so.3",
    *(
        f"/usr/lib/{arch}/{name}"
        for arch in ("aarch64-linux-gnu", "x86_64-linux-gnu")
        for name in (
            "libQt6Core.so.6",
            "libQt6Gui.so.6",
            "libQt6Network.so.6",
            "libQt6Qml.so.6",
            "libQt6Quick.so.6",
            "qt6",
        )
    ),
)


def test_triggers_file_lists_paths_noawait() -> None:
    lines = _text("hapanel.triggers").splitlines()
    assert lines == [f"interest-noawait {path}" for path in TRIGGER_PATHS]


def test_qt_trigger_paths_cover_both_multiarch_directories() -> None:
    paths = [ln.split(" ", 1)[1] for ln in _text("hapanel.triggers").splitlines()]
    for arch in ("aarch64-linux-gnu", "x86_64-linux-gnu"):
        for name in (
            "libQt6Core.so.6",
            "libQt6Gui.so.6",
            "libQt6Network.so.6",
            "libQt6Qml.so.6",
            "libQt6Quick.so.6",
            "qt6",
        ):
            assert f"/usr/lib/{arch}/{name}" in paths
    assert len(paths) == len(set(paths))


def test_postinst_triggered_branch_only() -> None:
    text = _text("hapanel.postinst")
    assert text.startswith("#!/bin/sh\n")
    assert re.search(r"^set -e$", text, re.M)
    assert "#DEBHELPER#" in text
    assert "configure" not in text
    branch = text.split("triggered)", 1)[1].split(";;", 1)[0]
    assert "[ -d /run/systemd/system ]" in branch
    assert "deb-systemd-invoke try-restart hapanel-shadow.service || true" in branch
    assert "deb-systemd-invoke try-restart hapanel.service || true" in branch
    assert "hapanel-session" not in text
    guard = branch.index("/run/systemd/system")
    assert guard < branch.index("try-restart hapanel-shadow.service")
    assert guard < branch.index("try-restart hapanel.service")


def _maintainer_scripts() -> list[Path]:
    found = [
        p
        for pattern in ("*.postinst", "*.preinst", "*.prerm", "*.postrm")
        for p in DEBIAN.glob(pattern)
    ]
    assert found
    return found


def test_maintainer_scripts_never_call_systemctl_or_start() -> None:
    for path in _maintainer_scripts():
        text = path.read_text(encoding="ascii")
        assert "systemctl" not in text, path
        for line in text.splitlines():
            if "deb-systemd-invoke" in line:
                assert re.search(r"deb-systemd-invoke try-restart ", line), line
        for word in ("invoke-rc.d", "init.d"):
            assert word not in text, (path, word)
        assert not re.search(r"^\s*service\s", text, re.M), path
        stripped = text.replace("try-restart", "").replace("#DEBHELPER#", "")
        assert not re.search(r"\b(start|restart|reload|stop)\b", stripped), path


def test_ci_deb_job_is_pinned_and_attests_on_push() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="ascii")
    job = ci.split("\n  deb:\n", 1)[1]
    assert re.search(r"image: debian:trixie@sha256:[0-9a-f]{64}\n", job)
    assert "runs-on: ubuntu-24.04-arm" in job
    head = ci.split("jobs:", 1)[0]
    assert re.search(r"^permissions:\n  contents: read\n\n", head, re.M)
    assert len(re.findall(r"^\s*[a-z-]+: (?:read|write|none)$", head, re.M)) == 1
    deb_job, attest_job = job.split("\n  attest:\n", 1)
    for perm in ("id-token", "attestations"):
        assert perm not in deb_job
        assert perm in attest_job
    assert ci.count("id-token") == attest_job.count("id-token")
    assert ci.count("attestations") == attest_job.count("attestations")
    deb_perms = re.search(r"\n    permissions:\n((?:      .*\n)+)", deb_job)
    assert deb_perms is not None
    assert deb_perms.group(1) == "      contents: read\n"
    assert "run:" not in attest_job
    assert "checkout" not in attest_job
    assert "needs: deb" in attest_job
    assert "if: github.event_name == 'push'" in attest_job
    assert "sha256sum" in deb_job
    attest = attest_job.split("actions/attest-build-provenance@", 1)
    assert re.match(r"[0-9a-f]{40} ", attest[1])
    assert "subject-digest: sha256:${{ needs.deb.outputs." in attest[1]
    assert "lintian --fail-on error,warning --allow-root" in job


def test_gitignore_lists_debian_build_outputs() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="ascii").splitlines()
    for entry in (
        "debian/.debhelper/",
        "debian/hapanel/",
        "debian/files",
        "debian/*.substvars",
        "debian/debhelper-build-stamp",
        "debian/hapanel.hapanel-shadow.service",
        "debian/hapanel.hapanel-session.service",
        "debian/hapanel.hapanel-recovery.service",
        "debian/hapanel.hapanel-retry.service",
        "debian/hapanel.sysusers",
    ):
        assert entry in lines


def test_examples_are_docs_only_and_system_files_are_not_packaged() -> None:
    assert _text("hapanel.examples").split() == list(EXAMPLES)
    for rel in EXAMPLES:
        head = (ROOT / rel).read_text(encoding="ascii").splitlines()[0]
        assert head.startswith("# EXAMPLE, not active"), rel
    install = _text("hapanel.install").split()
    for target in install[1::2]:
        for banned in ("logind.conf.d", "udev", "getty", "boot", "cmdline", "config.txt"):
            assert banned not in target, target
    for source in install[0::2]:
        assert not source.startswith("data/examples/"), source
    for name in ("rules", "hapanel.install", "hapanel.examples"):
        for banned in ("logind.conf.d", "udev/rules.d", "getty@", "cmdline.txt", "config.txt"):
            assert banned not in _text(name), (name, banned)


def test_session_files_are_lf_ascii_and_have_no_em_dash() -> None:
    for sub in ("labwc", "pam.d", "examples"):
        files = [p for p in (ROOT / "data" / sub).iterdir() if p.is_file()]
        assert files
        for path in files:
            raw = path.read_bytes()
            raw.decode("ascii")
            assert b"\r" not in raw, path
            assert b"\xe2\x80\x94" not in raw, path


def test_set_token_man_page_names_both_units_and_the_refusal() -> None:
    text = _text("hapanel-set-token.8").replace("\\-", "-")
    assert "hapanel.service" in text
    assert "hapanel-shadow.service" in text
    assert "both" in text


def _man_panel_options() -> list[str]:
    parser = cli._parser()
    subparsers = next(a for a in parser._actions if a.dest == "command")
    panel = subparsers.choices["panel"]
    return sorted(
        option
        for option in panel._option_string_actions
        if option.startswith("--") and option != "--help"
    )


def test_hapanel_man_page_documents_panel_and_its_options() -> None:
    page = _text("hapanel.1")
    options = _man_panel_options()
    assert options == ["--config", "--geometry-out", "--state-dir"]
    synopsis = page.split(".SH SYNOPSIS", 1)[1].split(".SH ", 1)[0]
    assert ".B hapanel panel" in synopsis
    panel_options = page.split(".SS panel", 1)[1].split(".SS ", 1)[0]
    for option in options:
        assert option.replace("-", "\\-") in synopsis
        assert option.replace("-", "\\-") in panel_options
    for word in ("HAPANEL_FAKE", "HAPANEL_MEDIA", "hapanel.service", "hapanel\\-session.service"):
        assert word in page
    name = page.split(".SH NAME", 1)[1].split(".SH ", 1)[0]
    assert "engine" not in name
