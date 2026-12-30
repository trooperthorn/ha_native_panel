"""The apt publishing workflow (.github/workflows/apt.yml) keeps its guards (offline)."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
APT = ROOT / ".github" / "workflows" / "apt.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _workflow(path: Path) -> dict[Any, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="ascii"))
    assert isinstance(loaded, dict)
    return loaded


def _steps() -> list[dict[str, Any]]:
    steps = _workflow(APT)["jobs"]["publish"]["steps"]
    assert isinstance(steps, list)
    return steps


def _index(text: str) -> int:
    for i, step in enumerate(_steps()):
        if text in str(step.get("run", "")):
            return i
    raise AssertionError(text)


def test_publishes_only_after_a_successful_ci_push_to_main() -> None:
    job = _workflow(APT)["jobs"]["publish"]
    condition = " ".join(job["if"].split())
    for part in (
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'push'",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
    ):
        assert part in condition
    # PyYAML reads the bare key `on` as True.
    trigger = _workflow(APT)[True]
    assert trigger == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}


def test_provenance_signing_and_apt_check_come_before_the_push() -> None:
    verify = _index("gh attestation verify")
    sign = _index("--clearsign")
    check = _index("file:/repo trixie main")
    push = _index("git push")
    # A push by the workflow token starts no Pages build, so one is requested after it.
    rebuild = _index("pages/builds")
    assert verify < sign < check < push < rebuild


def test_least_privilege() -> None:
    workflow = _workflow(APT)
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["publish"]["permissions"] == {
        "contents": "write",
        "actions": "read",
        "attestations": "read",
        "pages": "write",
    }
    # The signing key is the only secret, and only the signing step sees it.
    holders = [s for s in _steps() if "secrets." in str(s.get("env", ""))]
    assert len(holders) == 1
    assert "--clearsign" in holders[0]["run"]


def test_ci_never_runs_on_the_published_branch() -> None:
    # gh-pages holds only the published apt repository, so CI pushes are limited to main.
    assert _workflow(CI)[True]["push"] == {"branches": ["main"]}
