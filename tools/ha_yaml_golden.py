"""Regenerate tests/fixtures/dashboards.golden.json with Home Assistant's own YAML loader.

Run from the dev venv (annotatedyaml is a dev dependency, pinned to the version Home Assistant
pins):

    python tools/ha_yaml_golden.py [--out PATH]

For every entry file of tests/fixtures/equivalence the file holds what annotatedyaml's
`load_yaml_dict` returns, as JSON. tests/test_loader_equivalence.py compares the offline loader
with it and with a live annotatedyaml run, and checks that regenerating gives no diff.
"""

import argparse
import json
import sys
from pathlib import Path

from annotatedyaml import load_yaml_dict

REPO = Path(__file__).resolve().parent.parent
FIXTURE_ROOT = REPO / "tests" / "fixtures" / "equivalence"
GOLDEN = REPO / "tests" / "fixtures" / "dashboards.golden.json"


def entry_files(root: Path) -> list[str]:
    """Entry files, relative to `root`: its top-level `*.yaml` files and those in `chain/`."""
    names = [p.relative_to(root).as_posix() for p in root.glob("*.yaml")]
    names += [p.relative_to(root).as_posix() for p in root.glob("chain/*.yaml")]
    return sorted(names)


def render(root: Path = FIXTURE_ROOT) -> str:
    golden = {rel: load_yaml_dict(str(root / rel)) for rel in entry_files(root)}
    return json.dumps(golden, indent=2, ensure_ascii=True, default=str) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=GOLDEN)
    args = parser.parse_args()
    text = render()
    with args.out.open("w", encoding="ascii", newline="\n") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
