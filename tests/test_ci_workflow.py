"""The CI workflow, checked as text (offline)."""

from pathlib import Path

import yaml

CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def test_qt_job_requires_pyside6() -> None:
    workflow = yaml.safe_load(CI.read_text(encoding="ascii"))
    job = workflow["jobs"]["qt"]
    assert job["env"]["HAPANEL_QT_REQUIRED"] == "1"
    pytest_lines = [
        line
        for step in job["steps"]
        for line in str(step.get("run", "")).splitlines()
        if "-m pytest" in line
    ]
    assert len(pytest_lines) == 1
    assert "tests/qt" in pytest_lines[0]
    assert " -rs" in pytest_lines[0]
