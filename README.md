# ha_native_panel

A native Home Assistant wall panel for a Raspberry Pi 4 on Raspberry Pi OS (trixie): a Python engine that follows Home Assistant over its WebSocket API, and a Qt Quick screen built from a fixed library of QML card components through Debian's PySide6. It replaces the Chromium kiosk on the wall display.

Status: scaffolding. The engine has the Home Assistant WebSocket client (`hapanel.engine.ha.conn`), the reconnect supervisor (`hapanel.engine.ha.supervisor`), the entity store (`hapanel.engine.ha.store`) and the entity session that feeds it across reconnects (`hapanel.engine.ha.session`), and the registry models and parsers (`hapanel.engine.ha.registries`); the offline dashboard YAML loader (`hapanel.engine.importer.yaml_loader`) reads dashboards with Home Assistant's include semantics and confines every path to its root, and a test checks it against Home Assistant's own loader (annotatedyaml) and a committed golden file (`tools/ha_yaml_golden.py` regenerates it). The decluttering expander (`hapanel.engine.importer.decluttering`) ports the fork's template engine with its quirks and expands every card that uses neither `for_each` nor `repeat`; failures are kept as records for the coverage report. The structural `for_each` expander (`hapanel.engine.importer.for_each`) matches entities against the registries and states, expands template-authored text with the fork's engine and inserts the match values into the parsed template without text substitution; wiring it into `expand_dashboard` is left to the model slice. A Node oracle (`tools/oracle/`) runs the fork's real `template-engine.ts` and `tests/test_decluttering_oracle.py` requires zero diffs against the Python port; set `DECLUTTERING_SRC` to the fork's `src` directory to run it locally (it skips without node or that variable, and fails when `CI=true`). `python -m pytest -m nightly` runs the Hypothesis property tests, which CI runs on a schedule. The card registry (`hapanel.engine.importer.cards`) holds the exact card type keys with their release 1 classes and a hand-written schema mechanism that records unknown keys as paths only; it now has schemas for the logic-port and custom card types (bubble-card per `card_type`, `sub_button` entries checked one by one), and is not yet wired into the import pipeline. The entity extractor (`hapanel.engine.importer.entities`) lists the entity ids a card names, returns candidate-set descriptors for auto-entities and `for_each`, and reads the visibility condition grammar (unsupported condition kinds make the card a placeholder). The action extractor (`hapanel.engine.importer.actions`) turns a card's explicit and implied actions into `ActionSpec` records: frontend defaults, toggle service pairs, target lifting, and refusal of url, fire-dom-event, assist, unknown and non-entity-target actions. `control_actions` in the same module adds the service calls that card controls make without an action key (tile features, entity rows, alarm-panel, thermostat, humidifier, bubble slider and pop-up header switch, mini-media-player, alarmo-card), each naming its variable field and kind for the action gate. The auto-entities evaluator (`hapanel.engine.importer.auto_entities`) resolves a card's filter against the registries and states (domain, integration, attributes.device_class, state comparisons, entity_id glob or regex, not, exclude, sort, unique, show_empty, options merge) into a generated card config and a candidate set for the subscription; its semantics come from upstream tag v1.16.1 (MIT), partly UNVERIFIED. The action policy (`hapanel.engine.actions.policy`) normalises a service call the way Home Assistant reads it, applies the deny list to the service and every target (registry entries now carry their integration `platform`), and gives each call its confirmation class; the gate that uses it is a later slice. Nothing here runs on a panel yet. The disposable dev Home Assistant recipe for WSL named in PLAN.md is deferred to the M1 slices.

Licensed under the Apache License, Version 2.0 (see `LICENSE`).

## Development on Windows

Debian trixie ships Python 3.13, so the development environment uses 3.13 too.

```
py -3.13 -m venv .venv
.venv/Scripts/python -m pip install -e .[dev]
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m mypy
```

mypy reads its settings and its `files = src` from `pyproject.toml`. Runtime dependencies are pinned in `pyproject.toml` to the versions Debian trixie packages. Tests are guarded to reach loopback only (`tests/conftest.py`). Tests and agents never contact the production Home Assistant host; see "Isolation switches" in the architecture document.

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the stack, the process and module layout, the Home Assistant connection rules, the action gate, the security model and the isolation switches.

The engine reads `/etc/hapanel/config.toml` (`hapanel.engine.config`); `HAPANEL_HA_URL` overrides its `[ha] url`, and the token comes only from `$CREDENTIALS_DIRECTORY/hapanel-ha-token`.
