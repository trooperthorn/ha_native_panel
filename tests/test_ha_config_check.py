"""tools/ha-config-check/check.py on a synthetic tree (PLAN.md 5.5, decision j)."""

import builtins
import importlib.util
import io
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from hapanel.cli import main as hapanel_main

SENTINEL = "SENTINEL-CHECK-8842"
DECOY_SENTINEL = "SENTINEL-DECOY-5513"
CHECK_PY = Path(__file__).resolve().parent.parent / "tools" / "ha-config-check" / "check.py"

DASHBOARD = """\
views:
  - path: home
    type: sections
    sections:
      - cards:
          - type: custom:no-such-card
"""

DASHBOARD_MORE = DASHBOARD + "          - type: custom:no-such-card\n"

THEME = """\
optimized:
  card-mod-theme: optimized
  card-mod-card: "ha-card { color: red; }"
"""

THEME_CHANGED = THEME.replace("red", "blue")


@pytest.fixture(scope="module")
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_config_check", CHECK_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Site:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "ha-config"
        self.cfg = tmp_path / "cfg"
        (self.root / "dashboards").mkdir(parents=True)
        (self.root / "themes").mkdir()
        self.cfg.mkdir()
        self.dashboard = self.root / "dashboards" / "overview.yaml"
        self.theme = self.root / "themes" / "optimized.yaml"
        self.dashboard.write_text(DASHBOARD, encoding="utf-8")
        self.theme.write_text(THEME, encoding="utf-8")
        self.decoy = self.root / "secrets.yaml"
        self.decoy.write_text(f"token: {DECOY_SENTINEL}\n", encoding="utf-8")
        self.config = self.cfg / "check.toml"
        self.write_config()

    def write_config(
        self, dashboard_path: str = "dashboards/overview.yaml", baseline: str = "baseline.json"
    ) -> None:
        self.config.write_text(
            f'root = "{self.root.as_posix()}"\n'
            'theme = "themes/optimized.yaml"\n'
            'theme_name = "optimized"\n'
            "[[dashboard]]\n"
            'name = "Overview"\n'
            f'path = "{dashboard_path}"\n'
            f'baseline = "{baseline}"\n',
            encoding="utf-8",
        )

    def record(self, tmp_path: Path) -> None:
        """Set the baseline and the fingerprint the way the README tells Sean to."""
        report = tmp_path / "first.json"
        assert hapanel_main(
            ["import", "--root", str(self.root / "dashboards"), "--dashboard", "overview.yaml",
             "--report", str(report)]
        ) == 0
        assert hapanel_main(
            ["coverage", "--report", str(report), "--baseline", str(self.cfg / "baseline.json"),
             "--write-baseline", "--theme-root", str(self.root / "themes"),
             "--theme", "optimized.yaml", "--theme-name", "optimized",
             "--fingerprint", str(self.cfg / "fingerprint.txt"), "--write-fingerprint"]
        ) == 0


@pytest.fixture
def site(tmp_path: Path, check: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Site:
    made = Site(tmp_path)
    monkeypatch.setattr(check, "FINGERPRINT", made.cfg / "fingerprint.txt")
    made.record(tmp_path)
    return made


def run_check(check: ModuleType, site: Site) -> tuple[int, str]:
    out = io.StringIO()
    code = check.run(site.config, out)
    assert isinstance(code, int)
    return code, out.getvalue()


def test_passes_on_the_recorded_state(check: ModuleType, site: Site) -> None:
    code, text = run_check(check, site)
    assert code == 0, text
    assert "passed" in text
    assert "ratchet: ok" in text
    assert "fingerprint: ok" in text


def test_fails_on_placeholder_rise(check: ModuleType, site: Site) -> None:
    site.dashboard.write_text(DASHBOARD_MORE, encoding="utf-8")
    code, text = run_check(check, site)
    assert code == 1
    assert "ratchet failure" in text
    assert "FAILED" in text


def test_fails_on_fingerprint_change(check: ModuleType, site: Site) -> None:
    site.theme.write_text(THEME_CHANGED, encoding="utf-8")
    code, text = run_check(check, site)
    assert code == 1
    assert "fingerprint failure" in text


def test_fails_without_a_baseline(check: ModuleType, site: Site) -> None:
    (site.cfg / "baseline.json").unlink()
    code, _ = run_check(check, site)
    assert code == 1


def test_never_opens_the_decoy(
    check: ModuleType, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    real_open = builtins.open

    def recording_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    monkeypatch.setattr("io.open", recording_open)
    code, text = run_check(check, site)
    assert code == 0, text
    names = {Path(p).name for p in opened}
    assert "overview.yaml" in names
    assert "optimized.yaml" in names
    assert "secrets.yaml" not in names
    assert not any(Path(p).resolve() == site.decoy.resolve() for p in opened)


@pytest.mark.parametrize(
    "bad",
    ["secrets.yaml", "../secrets.yaml", "dashboards/../secrets.yaml", "themes/optimized.yaml"],
)
def test_refuses_paths_outside_dashboards(check: ModuleType, site: Site, bad: str) -> None:
    site.write_config(bad)
    code, text = run_check(check, site)
    assert code == 1
    assert "outside dashboards/" in text


def test_refuses_a_theme_outside_themes(check: ModuleType, site: Site) -> None:
    text = site.config.read_text(encoding="utf-8").replace(
        "themes/optimized.yaml", "secrets.yaml"
    )
    site.config.write_text(text, encoding="utf-8")
    code, out = run_check(check, site)
    assert code == 1
    assert "outside themes/" in out


def test_failed_load_echoes_no_value(check: ModuleType, site: Site) -> None:
    site.dashboard.write_text(
        f"views:\n  - path: a\n    title: !secret {SENTINEL}\n", encoding="utf-8"
    )
    code, text = run_check(check, site)
    assert code == 1
    assert "FAIL import" in text
    assert SENTINEL not in text


def test_output_holds_no_fixture_sentinel(check: ModuleType, site: Site) -> None:
    site.dashboard.write_text(
        DASHBOARD + f"          - type: custom:no-such-card\n            name: {SENTINEL}\n",
        encoding="utf-8",
    )
    site.theme.write_text(THEME.replace("red", SENTINEL), encoding="utf-8")
    _, text = run_check(check, site)
    assert SENTINEL not in text
    assert DECOY_SENTINEL not in text


def test_bad_config_is_reported(check: ModuleType, site: Site) -> None:
    site.config.write_text("not = [valid", encoding="utf-8")
    code, text = run_check(check, site)
    assert code == 1
    assert "configuration error" in text


def test_baseline_outside_refused(check: ModuleType, tmp_path: Path) -> None:
    site = Site(tmp_path)
    site.write_config(baseline="../x.json")
    code, text = run_check(check, site)
    assert code == 1
    assert "configuration error: dashboard Overview baseline is outside" in text


def test_fingerprint_is_repo_file(
    check: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_file = CHECK_PY.parent.parent / "card_mod_fingerprint.txt"
    assert check.FINGERPRINT == repo_file.resolve()
    site = Site(tmp_path)
    assert "fingerprint =" not in site.config.read_text(encoding="utf-8")
    seen: list[list[str]] = []
    real_call = check._call

    def spy(argv: list[str]) -> tuple[int, list[str]]:
        seen.append(list(argv))
        return real_call(argv)

    monkeypatch.setattr(check, "_call", spy)
    # The repo file still holds UNSET, so the fingerprint check fails.
    site.record(tmp_path)
    code, text = run_check(check, site)
    assert code == 1, text
    given = [argv[argv.index("--fingerprint") + 1] for argv in seen if "--fingerprint" in argv]
    assert given == [str(repo_file.resolve())]


def test_local_files_ignored() -> None:
    repo = CHECK_PY.parent.parent.parent
    git = shutil.which("git")
    assert git is not None
    names = ["check.toml", "baseline-overview.json", "first-overview.json"]
    for name in names:
        result = subprocess.run(  # noqa: S603 - fixed argv, repo-relative names
            [git, "check-ignore", "-q", f"tools/ha-config-check/{name}"],
            cwd=repo, check=False,
        )
        assert result.returncode == 0, name


HOOK = CHECK_PY.parent / "pre-push"


def _git(*args: str) -> str:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    result = subprocess.run(  # noqa: S603 - fixed argv
        [git, *args], cwd=CHECK_PY.parent.parent.parent,
        check=False, capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.skip("not a git checkout")
    return result.stdout


def test_pre_push_is_executable() -> None:
    listing = _git("ls-files", "-s", "tools/ha-config-check/pre-push")
    if not listing.strip():
        pytest.skip("not a git checkout")
    assert listing.startswith("100755"), listing


def test_pre_push_eol_lf() -> None:
    attr = _git("check-attr", "eol", "--", "tools/ha-config-check/pre-push")
    assert attr.strip().endswith("eol: lf"), attr
    assert b"\r" not in HOOK.read_bytes()


def test_call_hides_unexpected_exception(
    check: ModuleType, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(argv: list[str]) -> int:
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr(check.cli, "main", boom)
    code, text = run_check(check, site)
    assert code == 1
    assert SENTINEL not in text
    assert "FAIL import" in text
    assert "internal error: RuntimeError" in text
