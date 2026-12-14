"""Offline dashboard YAML loader: include semantics, refusals and path confinement."""

import hashlib
import importlib.util
import json
import logging
import sys
from pathlib import Path

import pytest

from hapanel.engine.importer.yaml_loader import (
    PathEscape,
    SecretRefused,
    YamlLoadError,
    load_dashboard,
)

FIXTURES = Path(__file__).parent / "fixtures" / "dashboards"


def put(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_fixture_overview_resolves_to_expected_json() -> None:
    config = load_dashboard(FIXTURES, "overview.yaml")
    assert config == {
        "title": "Overview",
        "decluttering_templates": {
            "room_light": {
                "default": [{"name": "Light"}],
                "card": {"type": "tile", "entity": "[[entity]]", "name": "[[name]]"},
            }
        },
        "views": [
            {
                "title": "Den",
                "path": "den",
                "cards": [
                    {
                        "type": "custom:decluttering-card",
                        "template": "room_light",
                        "variables": [{"entity": "light.den_lamp"}, {"name": "Den lamp"}],
                    }
                ],
            },
            {
                "title": "Hall",
                "path": "hall",
                "cards": [{"type": "tile", "entity": "light.hall_ceiling"}],
            },
        ],
    }


def test_include_is_relative_to_including_file(tmp_path: Path) -> None:
    put(tmp_path, "a/main.yaml", "x: !include sub/leaf.yml\n")
    put(tmp_path, "a/sub/leaf.yml", "v: 1\n")
    assert load_dashboard(tmp_path, "a/main.yaml") == {"x": {"v": 1}}


def test_include_refuses_non_yaml(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include data.json\n")
    put(tmp_path, "data.json", "{}")
    with pytest.raises(YamlLoadError, match="main.yaml:1"):
        load_dashboard(tmp_path, "main.yaml")


def test_directory_order_hidden_and_extension_rules(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_list d\n")
    put(tmp_path, "d/b.yaml", "n: b\n")
    put(tmp_path, "d/a.yaml", "n: a\n")
    put(tmp_path, "d/c.yml", "n: yml\n")
    put(tmp_path, "d/.hidden.yaml", "n: hidden\n")
    put(tmp_path, "d/secrets.yaml", "key: [unclosed\n")  # never opened, so never parsed
    put(tmp_path, "d/zz/z.yaml", "n: zz\n")
    put(tmp_path, "d/aa/y.yaml", "n: aa\n")
    put(tmp_path, "d/.git/g.yaml", "n: pruned\n")
    put(tmp_path, "d/aa/secrets.yaml", "key: [unclosed\n")
    got = load_dashboard(tmp_path, "main.yaml")
    assert [i["n"] for i in got["x"]] == ["a", "b", "aa", "zz"]


def test_dir_named_uses_stem_and_maps_empty_to_empty_dict(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_named d\n")
    put(tmp_path, "d/one.yaml", "k: 1\n")
    put(tmp_path, "d/empty.yaml", "")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": {"one": {"k": 1}, "empty": {}}}


def test_dir_list_drops_empty_files(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_list d\n")
    put(tmp_path, "d/a.yaml", "")
    put(tmp_path, "d/b.yaml", "- 1\n")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": [[1]]}


def test_include_of_empty_file_is_empty_dict(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include e.yaml\n")
    put(tmp_path, "e.yaml", "# nothing\n")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": {}}


def test_merge_list_ignores_non_lists(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_merge_list d\n")
    put(tmp_path, "d/a.yaml", "- 1\n- 2\n")
    put(tmp_path, "d/b.yaml", "k: v\n")
    put(tmp_path, "d/c.yaml", "")
    put(tmp_path, "d/s/d.yaml", "- 3\n")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": [1, 2, 3]}


def test_merge_named_ignores_non_dicts_and_later_wins(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_merge_named d\n")
    put(tmp_path, "d/a.yaml", "k: 1\nj: 1\n")
    put(tmp_path, "d/b.yaml", "- 9\n")
    put(tmp_path, "d/c.yaml", "k: 2\n")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": {"k": 2, "j": 1}}


def test_merge_named_skips_empty_files(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "x: !include_dir_merge_named d\n")
    put(tmp_path, "d/a.yaml", "k: 1\n")
    put(tmp_path, "d/b.yaml", "")
    put(tmp_path, "d/c.yaml", "j: 2\n")
    assert load_dashboard(tmp_path, "main.yaml") == {"x": {"k": 1, "j": 2}}


@pytest.mark.parametrize(
    "tag",
    ["!include", "!include_dir_list", "!include_dir_named", "!include_dir_merge_list",
     "!include_dir_merge_named"],
)
def test_empty_tag_argument_is_an_error(tmp_path: Path, tag: str) -> None:
    put(tmp_path, "main.yaml", f"x: {tag}\n")
    with pytest.raises(YamlLoadError, match="non-empty path"):
        load_dashboard(tmp_path, "main.yaml")


def test_duplicate_keys_warn_and_last_wins(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    put(tmp_path, "main.yaml", "k: 1\nk: 2\n")
    with caplog.at_level(logging.WARNING):
        assert load_dashboard(tmp_path, "main.yaml") == {"k": 2}
    assert "duplicate key in main.yaml:2" in caplog.text


def test_secret_is_refused_with_file_and_line(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "a: 1\nb: !secret my_token\n")
    with pytest.raises(SecretRefused, match=r"main\.yaml:2") as info:
        load_dashboard(tmp_path, "main.yaml")
    assert "my_token" not in str(info.value)


@pytest.mark.parametrize("tag", ["!env_var HOME", "!input foo", "!other x"])
def test_other_tags_are_refused(tmp_path: Path, tag: str) -> None:
    put(tmp_path, "main.yaml", f"x: {tag}\n")
    with pytest.raises(YamlLoadError, match="refused"):
        load_dashboard(tmp_path, "main.yaml")


def test_dotdot_traversal_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    put(root, "main.yaml", "x: !include ../outside.yaml\n")
    put(tmp_path, "outside.yaml", "v: 1\n")
    with pytest.raises(PathEscape):
        load_dashboard(root, "main.yaml")


def test_dotdot_directory_include_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    put(root, "main.yaml", "x: !include_dir_list ../other\n")
    put(tmp_path, "other/a.yaml", "v: 1\n")
    with pytest.raises(PathEscape):
        load_dashboard(root, "main.yaml")


def test_relpath_outside_root_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    put(tmp_path, "outside.yaml", "v: 1\n")
    with pytest.raises(PathEscape):
        load_dashboard(root, "../outside.yaml")


def test_symlink_escape_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    put(root, "main.yaml", "x: !include link.yaml\ny: !include_dir_list d\n")
    put(tmp_path, "outside.yaml", "v: 1\n")
    try:
        (root / "link.yaml").symlink_to(tmp_path / "outside.yaml")
        (root / "d").mkdir()
        (root / "d" / "dirlink").symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    with pytest.raises(PathEscape):
        load_dashboard(root, "main.yaml")
    put(root, "main.yaml", "y: !include_dir_list d\n")
    with pytest.raises(PathEscape):
        load_dashboard(root, "main.yaml")


def test_include_cycle_is_an_error(tmp_path: Path) -> None:
    put(tmp_path, "a.yaml", "x: !include b.yaml\n")
    put(tmp_path, "b.yaml", "x: !include a.yaml\n")
    with pytest.raises(YamlLoadError, match="cycle"):
        load_dashboard(tmp_path, "a.yaml")


def test_syntax_error_names_file_and_line_without_content(tmp_path: Path) -> None:
    put(tmp_path, "main.yaml", "ok: 1\nbad: [oops-marker\n")
    with pytest.raises(YamlLoadError, match=r"main\.yaml") as info:
        load_dashboard(tmp_path, "main.yaml")
    assert "oops-marker" not in str(info.value)


def test_log_holds_hash_and_never_content(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    put(tmp_path, "main.yaml", "title: distinctive-content-marker\n")
    with caplog.at_level(logging.DEBUG):
        data = load_dashboard(tmp_path, "main.yaml")
    digest = hashlib.sha256(
        json.dumps(data, default=str, ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    assert f"sha256={digest}" in caplog.text
    assert "distinctive-content-marker" not in caplog.text


def test_golden_tool_keeps_old_file_when_render_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("annotatedyaml")
    path = Path(__file__).parent.parent / "tools" / "ha_yaml_golden.py"
    spec = importlib.util.spec_from_file_location("ha_yaml_golden_main_test", path)
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    out = tmp_path / "golden.json"
    out.write_text("old", encoding="ascii")

    def broken() -> str:
        raise RuntimeError("fixture failed")

    monkeypatch.setattr(tool, "render", broken)
    monkeypatch.setattr(sys, "argv", ["ha_yaml_golden.py", "--out", str(out)])
    with pytest.raises(RuntimeError, match="fixture failed"):
        tool.main()
    assert out.read_text(encoding="ascii") == "old"
