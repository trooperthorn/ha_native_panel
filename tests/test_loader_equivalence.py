"""The offline loader gives the same result as Home Assistant's own loader (PLAN.md 5.1).

Live: annotatedyaml's `load_yaml_dict` (the loader HA 2026.12 uses, pinned in the dev extra) and
`load_dashboard` read the same fixture tree. Offline: the same results are compared with the
committed tests/fixtures/dashboards.golden.json, which tools/ha_yaml_golden.py regenerates.
"""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from annotatedyaml import load_yaml_dict

from hapanel.engine.importer.yaml_loader import SecretRefused, YamlLoadError, load_dashboard

REPO = Path(__file__).parent.parent
ROOT = Path(__file__).parent / "fixtures" / "equivalence"
GOLDEN = Path(__file__).parent / "fixtures" / "dashboards.golden.json"


def _tool() -> Any:
    path = REPO / "tools" / "ha_yaml_golden.py"
    spec = importlib.util.spec_from_file_location("ha_yaml_golden", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


TOOL = _tool()
ENTRIES: list[str] = TOOL.entry_files(ROOT)


def as_json(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def test_entries_cover_the_tag_and_empty_file_cases() -> None:
    assert {"main.yaml", "empty_top.yaml", "empty.yaml", "comments_only_empty.yaml"} <= set(ENTRIES)
    text = (ROOT / "main.yaml").read_text(encoding="utf-8")
    for tag in (
        "!include ",
        "!include_dir_list",
        "!include_dir_named",
        "!include_dir_merge_list",
        "!include_dir_merge_named",
    ):
        assert tag in text


@pytest.mark.parametrize("rel", ENTRIES)
def test_offline_loader_equals_home_assistant_loader(rel: str) -> None:
    ours = load_dashboard(ROOT, rel)
    theirs = load_yaml_dict(str(ROOT / rel))
    assert ours == theirs
    assert as_json(ours) == as_json(theirs)


@pytest.mark.parametrize("rel", ENTRIES)
def test_offline_loader_equals_golden(rel: str) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="ascii"))
    assert as_json(load_dashboard(ROOT, rel)) == golden[rel]


def test_golden_covers_exactly_the_entries() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="ascii"))
    assert sorted(golden) == ENTRIES


def test_regenerating_the_golden_file_gives_no_diff(tmp_path: Path) -> None:
    out = tmp_path / "golden.json"
    out.write_text(TOOL.render(ROOT), encoding="ascii", newline="\n")
    assert out.read_bytes() == GOLDEN.read_bytes().replace(b"\r\n", b"\n")  # autocrlf checkouts


def test_secret_is_refused_not_compared() -> None:
    with pytest.raises(SecretRefused) as caught:
        load_dashboard(ROOT, "refused/secret.yaml")
    assert "my_token" not in str(caught.value)
    assert "refused/secret.yaml:2" in str(caught.value)


@pytest.mark.parametrize("name", ["env_var", "input"])
def test_env_var_and_input_are_refused_not_compared(name: str) -> None:
    with pytest.raises(YamlLoadError, match=f"tag !{name} is refused"):
        load_dashboard(ROOT, f"refused/{name}.yaml")
