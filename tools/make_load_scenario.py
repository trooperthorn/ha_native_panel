"""Make a fake scenario that changes state at a fixed rate, for the bench (GUI-DESIGN.md 6.4).

    python tools/make_load_scenario.py --rate 5 OUT

Copies the synthetic overview scenario to OUT (which must not exist) and replaces its timeline
with RATE state changes per second, looping, with the console state left at "normal". The
changes go round the scenario's lights (on, off) and numeric sensors. It works on files only.
"""

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).resolve().parent.parent / "tests/fixtures/scenarios/overview-synthetic"
BASE_EPOCH = 1796205600.0
MAX_RATE = 1000.0


def timeline(states: list[dict[str, Any]], rate: float) -> list[dict[str, Any]]:
    lights = [s["entity_id"] for s in states if s["entity_id"].startswith("light.")]
    numbers = [
        s["entity_id"] for s in states
        if s["entity_id"].startswith("sensor.") and s["state"].replace(".", "", 1).isdigit()
    ]
    # Every entity takes both of its values once per loop, so each event is a real change.
    turns = [(e, "off") for e in lights] + [(e, "10") for e in numbers]
    turns += [(e, "on") for e in lights] + [(e, "20") for e in numbers]
    events: list[dict[str, Any]] = []
    for index, (entity, state) in enumerate(turns, start=1):
        at = round(index / rate, 4)
        change = {"+": {"s": state, "lu": BASE_EPOCH + at}}
        events.append({"at": at, "event": {"c": {entity: change}}})
    return [*events, {"loop": True}]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="make a load scenario for the bench")
    parser.add_argument("--rate", type=float, required=True, help="state changes per second")
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if not 0 < args.rate <= MAX_RATE:
        parser.error(f"--rate must be above 0 and at most {MAX_RATE:g}")
    if args.out.exists():
        parser.error("OUT exists; name a new directory")
    states = json.loads((SOURCE / "states.json").read_text(encoding="utf-8"))
    shutil.copytree(SOURCE, args.out)
    lines = [json.dumps(item) for item in timeline(states, args.rate)]
    (args.out / "script.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(lines) - 1} changes at {args.rate:g} per second, looping")
    return 0


if __name__ == "__main__":
    sys.exit(main())
