"""The coverage report, U23 counting rules, ratchet and card-mod fingerprint (PLAN.md 5.5).

`coverage_rows(model)` gives one `CoverageRow` per card node, pop-up container, pop-up header and
pop-up content card: path, type, role, class, reason, entity references and actions (each with
one `GateClass` per service and any deny reason). A DROPPED pop-up is listed with its container,
header and contents, every row marked `live=False` (not subscribed, not allowlisted). A row holds
type names, paths, reasons and entity ids only, never a field value; a double-quoted name inside
a reason is replaced with `"..."` because the expander's reasons can quote a template name.

Totals count the live rows only, by class and by type. A pop-up header row is the pop-up
container's own configuration and is not counted again in the totals.

The U23 counting rules (two research reports disagree: 219 card nodes and 171 entity ids against
356 typed nodes and 154 `entity:` ids) are stated here and reported side by side. Both split the
count into the main view and the pop-ups. Nothing here reconciles U23: only Sean's run on the
real tree does that.

card-node rule (dashboard-inventory; cards review C1), `card_node_rule`:
  - a card node is a card the author wrote: a view's header card, a section card, a stack or
    conditional child, an auto-entities card and its generated card (its one template card);
  - a decluttering wrapper counts once and so does the card its template expanded to, so the
    expander's replaced wrappers are added (the model no longer holds them). Each wrapper path
    from `ExpansionResult.expanded_paths` goes to the pop-ups when it lies under a pop-up's path
    (inside its content cards), else to the main view; `wrappers_expanded` stays the total. A
    wrapper left in place is a node;
  - a `for_each` card counts once (the wrapper); the cards generated per match count zero;
  - a pop-up container counts once and so does each of its content cards; its header node is the
    same configuration and is not counted again; a DROPPED pop-up is authored and is counted.
    Convention (research rule C1): the container counts in `main` (it is a card of the view the
    author placed it in) and only its content cards count in `popups`;
  - view badges are excluded.

typed-node rule (cards review C2), `typed_node_rule`:
  - every mapping with a `type` key counts once: each card node (with a `type`), each view badge
    that has one, each section, and every mapping with a `type` key inside a card's validated
    fields (tile features, entity rows, `sub_button` entries, name items);
  - the same pop-up and `for_each` conventions as above; the wrappers the expander replaced are
    typed mappings and are added. A view's own `type` is NOT counted (the model cannot tell an
    explicit `type` from the default). Sections are counted whether or not they carry a `type`.

Lower bound: typed mappings and entity keys under unknown keys or in cards of unknown type are
not counted, so these figures are a lower bound on the A4 raw-tree counts.

entity rule, `entity_rule`: `ids` is the number of distinct explicit entity ids (the `entity_refs`
of the authored nodes, which hold the extractor ids and the ids their actions name, plus each
section's visibility ids), split by main view and pop-ups with the union as the total, and
`key_occurrences` is the number of `entity` keys in the validated fields. A bare-string view badge
is normalised by the model and counts as one `entity` key. Candidate sets (auto-entities,
`for_each`) are selectors and add no explicit id.

`write_report(path, model)` writes `{"version": 1, ...}` atomically (a temp file in the same
directory, fsync, `os.replace`). `ratchet(baseline, current)` returns the failures: a type that
is unsupported now and was not in the baseline, and a rise in the placeholder count; a drop
passes. A type is unsupported when it is not in the card registry (the plain `entity` view badge is
supported).

`card_mod_fingerprint(theme)` is the SHA-256 of a canonical JSON encoding of the keys that start
with "card-mod" in one theme; `load_theme(root, name)` reads that theme from `themes/` with the
offline loader. The rule is `themes/optimized.yaml:44-77` and its key names are UNVERIFIED
(agents do not read ha-config). `compare_fingerprint(recorded, current)` returns the failures.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hapanel.engine.actions.policy import GateClass
from hapanel.engine.importer.cards import REGISTRY, CardClass
from hapanel.engine.importer.model import CardNode, Dashboard, PopupDef, iter_nodes
from hapanel.engine.importer.yaml_loader import load_dashboard

REPORT_VERSION = 1
MISSING_TYPE = "<missing>"
CARD_MOD_PREFIX = "card-mod"
THEMES_FILE = "themes/optimized.yaml"
UNSET_FINGERPRINT = "UNSET"

ROLE_BADGE = "badge"
ROLE_CARD = "card"
ROLE_POPUP = "popup"
ROLE_POPUP_HEADER = "popup_header"
ROLE_POPUP_CONTENT = "popup_content"

_QUOTED = re.compile(r'"[^"]*"')


@dataclass(frozen=True)
class ActionRow:
    path: str
    kind: str
    services: tuple[str, ...]
    gate_classes: tuple[tuple[str, GateClass], ...]
    deny_reason: str  # the refusal reason of a refused action, else ""


@dataclass(frozen=True)
class CoverageRow:
    path: str
    type: str
    role: str
    card_class: str
    reason: str
    live: bool
    entity_refs: tuple[str, ...]
    actions: tuple[ActionRow, ...]


def _clean(reason: str) -> str:
    if reason.startswith("template "):
        reason = reason.partition("(")[0].rstrip()  # backstop: no template chain in a report
    return _QUOTED.sub('"..."', reason)


def _action_rows(node: CardNode) -> tuple[ActionRow, ...]:
    return tuple(
        ActionRow(
            entry.path,
            entry.spec.kind,
            entry.spec.services,
            tuple((service, cls) for service, cls in entry.spec.gate_classes),
            _clean(entry.spec.reason) if entry.spec.kind == "refused" else "",
        )
        for entry in node.actions
    )


def _row(node: CardNode, role: str, live: bool) -> CoverageRow:
    return CoverageRow(
        node.path, node.type, role, node.card_class.value, _clean(node.reason), live,
        node.entity_refs, _action_rows(node),
    )


def _popup_rows(popup: PopupDef) -> Iterator[CoverageRow]:
    live = popup.card_class is not CardClass.DROPPED
    yield CoverageRow(
        popup.path, popup.header.type, ROLE_POPUP, popup.card_class.value, _clean(popup.reason),
        live, (), (),
    )
    yield _row(popup.header, ROLE_POPUP_HEADER, live)
    for card in popup.cards:
        for node in iter_nodes(card):
            yield _row(node, ROLE_POPUP_CONTENT, live)


def coverage_rows(model: Dashboard) -> list[CoverageRow]:
    rows: list[CoverageRow] = []
    for view in model.views:
        for badge in view.badges:
            rows.extend(_row(n, ROLE_BADGE, True) for n in iter_nodes(badge))
        if view.header is not None and view.header.card is not None:
            rows.extend(_row(n, ROLE_CARD, True) for n in iter_nodes(view.header.card))
        for section in view.sections:
            for card in section.cards:
                rows.extend(_row(n, ROLE_CARD, True) for n in iter_nodes(card))
    for popup in model.popups:
        rows.extend(_popup_rows(popup))
    return rows


# --- the U23 counting rules -------------------------------------------------------------


@dataclass(frozen=True)
class _Authored:
    area: str  # "main" or "popups"
    role: str
    node: CardNode | None  # None for a section
    refs: tuple[str, ...]


def _authored_tree(node: CardNode) -> Iterator[CardNode]:
    """The node and its authored descendants: the cards a `for_each` generated are skipped."""
    yield node
    if node.provenance is not None and node.provenance.for_each:
        return
    for child in node.children:
        yield from _authored_tree(child)


def _authored(model: Dashboard) -> Iterator[_Authored]:
    for view in model.views:
        for badge in view.badges:
            yield _Authored("main", ROLE_BADGE, badge, badge.entity_refs)
        if view.header is not None and view.header.card is not None:
            for node in _authored_tree(view.header.card):
                yield _Authored("main", ROLE_CARD, node, node.entity_refs)
        for section in view.sections:
            yield _Authored("main", "section", None, section.entity_refs)
            for card in section.cards:
                for node in _authored_tree(card):
                    yield _Authored("main", ROLE_CARD, node, node.entity_refs)
    for popup in model.popups:
        yield _Authored("popups", ROLE_POPUP, popup.header, popup.header.entity_refs)
        for card in popup.cards:
            for node in _authored_tree(card):
                yield _Authored("popups", ROLE_POPUP_CONTENT, node, node.entity_refs)


def _typed_inside(value: Any) -> int:
    """Mappings with a `type` key inside a value (the value itself included)."""
    if isinstance(value, Mapping):
        own = 1 if "type" in value else 0
        return own + sum(_typed_inside(v) for v in value.values())
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return sum(_typed_inside(v) for v in value)
    return 0


def _entity_keys(value: Any) -> int:
    if isinstance(value, Mapping):
        return sum(1 for k in value if k == "entity") + sum(
            _entity_keys(v) for v in value.values()
        )
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return sum(_entity_keys(v) for v in value)
    return 0


def _split(main: int, popups: int) -> dict[str, int]:
    return {"main": main, "popups": popups, "total": main + popups}


def _with_wrappers(main: int, popups: int, wrappers: int, in_popups: int) -> dict[str, int]:
    """Add the wrappers: `in_popups` of the `wrappers` go to the pop-ups, the rest to main."""
    main += wrappers - in_popups
    popups += in_popups
    return {"main": main, "popups": popups, "wrappers_expanded": wrappers, "total": main + popups}


def _under(path: str, base: str) -> bool:
    return path.startswith((f"{base}.", f"{base}["))


def rule_counts(
    model: Dashboard, wrappers_expanded: int = 0, expanded_paths: Sequence[str] = ()
) -> dict[str, Any]:
    """The three U23 rules, side by side (see the module docstring)."""
    popup_paths = [popup.path for popup in model.popups]
    in_popups = min(
        wrappers_expanded,
        sum(1 for path in expanded_paths if any(_under(path, base) for base in popup_paths)),
    )
    card = {"main": 0, "popups": 0}
    typed = {"main": 0, "popups": 0}
    key_occurrences = {"main": 0, "popups": 0}
    ids: dict[str, set[str]] = {"main": set(), "popups": set()}
    for item in _authored(model):
        ids[item.area].update(item.refs)
        if item.node is None:  # a section: typed, never a card node
            typed[item.area] += 1
            continue
        node = item.node
        values = list(node.fields.values())
        # The node's own `type` is a top-level field, so only nested mappings are added.
        nested = sum(_typed_inside(v) for v in values)
        own_typed = 1 if "type" in node.fields else 0
        typed[item.area] += own_typed + nested
        if item.role != ROLE_BADGE:
            # Rule C1: the pop-up container counts in main, only its content in popups.
            card["main" if item.role == ROLE_POPUP else item.area] += 1
        key_occurrences[item.area] += sum(_entity_keys(v) for v in values) + (
            1 if "entity" in node.fields else 0
        )
    return {
        "card_node_rule": _with_wrappers(
            card["main"], card["popups"], wrappers_expanded, in_popups
        ),
        "typed_node_rule": _with_wrappers(
            typed["main"], typed["popups"], wrappers_expanded, in_popups
        ),
        "entity_rule": {
            "ids": {
                "main": len(ids["main"]),
                "popups": len(ids["popups"]),
                "total": len(ids["main"] | ids["popups"]),
            },
            "key_occurrences": _split(key_occurrences["main"], key_occurrences["popups"]),
        },
    }


# --- the report -------------------------------------------------------------------------


def _type_label(name: str) -> str:
    return name or MISSING_TYPE


def _encode_row(row: CoverageRow) -> dict[str, Any]:
    return {
        "path": row.path,
        "type": row.type,
        "role": row.role,
        "class": row.card_class,
        "reason": row.reason,
        "live": row.live,
        "entity_refs": list(row.entity_refs),
        "actions": [
            {
                "path": a.path,
                "kind": a.kind,
                "services": list(a.services),
                "gate_classes": [
                    {
                        "service": service,
                        "confirm": cls.confirm,
                        "pin_required": cls.pin_required,
                        "code_required": cls.code_required,
                    }
                    for service, cls in a.gate_classes
                ],
                "deny_reason": a.deny_reason,
            }
            for a in row.actions
        ],
    }


def build_report(
    model: Dashboard, wrappers_expanded: int = 0, expanded_paths: Sequence[str] = (),
    policy_inputs: str | None = None,
) -> dict[str, Any]:
    """The report as a JSON-ready map: rows, totals, the three rules and the unknown key paths.

    policy_inputs, when given, labels where the gate classes came from ("config" or "none")."""
    rows = coverage_rows(model)
    live = [r for r in rows if r.live and r.role != ROLE_POPUP_HEADER]
    by_class = {c.value: 0 for c in CardClass}
    by_type: dict[str, int] = {}
    for row in live:
        by_class[row.card_class] = by_class.get(row.card_class, 0) + 1
        label = _type_label(row.type)
        by_type[label] = by_type.get(label, 0) + 1
    unsupported = sorted({
        r.type for r in live
        if r.type and r.type not in REGISTRY and not (r.role == ROLE_BADGE and r.type == "entity")
    })
    report: dict[str, Any] = {
        "version": REPORT_VERSION,
        "totals": {
            "rows": len(rows),
            "live": len(live),
            "not_live": len([r for r in rows if not r.live]),
            "by_class": by_class,
            "by_type": dict(sorted(by_type.items())),
            "placeholders": by_class[CardClass.PLACEHOLDER.value],
            "unsupported_types": unsupported,
        },
        "rules": rule_counts(model, wrappers_expanded, expanded_paths),
        "unknown_keys": list(model.side_table),
        "rows": [_encode_row(r) for r in rows],
    }
    if policy_inputs is not None:
        report["policy_inputs"] = policy_inputs
    return report


def report_text(report: Mapping[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, indent=1, ensure_ascii=True, allow_nan=False) + "\n"


def write_report(
    path: Path, model: Dashboard, wrappers_expanded: int = 0,
    expanded_paths: Sequence[str] = (), policy_inputs: str | None = None,
) -> dict[str, Any]:
    """Write coverage.json atomically and return the report."""
    report = build_report(model, wrappers_expanded, expanded_paths, policy_inputs)
    text = report_text(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return report


def _totals(report: Mapping[str, Any]) -> Mapping[str, Any]:
    totals = report.get("totals") if isinstance(report, Mapping) else None
    return totals if isinstance(totals, Mapping) else {}


def ratchet(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """The failures of a current report against the baseline report; empty when it passes.

    A new unsupported type or a rise in the placeholder count fails (PLAN.md 5.5); equal or lower
    counts and a dropped type pass. Messages hold type names and numbers only."""
    failures: list[str] = []
    for label, report in (("baseline", baseline), ("current", current)):
        if report.get("version") != REPORT_VERSION:
            failures.append(f"{label} report has an unknown version")
    if failures:
        return failures
    base, now = _totals(baseline), _totals(current)
    known = set(base.get("unsupported_types") or ())
    for name in now.get("unsupported_types") or ():
        if name not in known:
            failures.append(f"new unsupported type: {name}")
    before, after = base.get("placeholders"), now.get("placeholders")
    if not isinstance(before, int) or not isinstance(after, int):
        failures.append("placeholder count missing")
    elif after > before:
        failures.append(f"placeholders rose from {before} to {after}")
    return failures


def read_report(path: Path) -> dict[str, Any]:
    """Read a coverage.json; raises ValueError on anything that is not a version 1 report."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"report unreadable ({type(error).__name__})") from None
    if not isinstance(data, dict) or data.get("version") != REPORT_VERSION:
        raise ValueError("report has an unknown version")
    return data


# --- the card-mod fingerprint -----------------------------------------------------------


class FingerprintError(ValueError):
    """The theme has no card-mod keys or cannot be read."""


def load_theme(root: str | Path, name: str, relpath: str = THEMES_FILE) -> Mapping[str, Any]:
    """One named theme from a themes file under `root`, read by the offline loader."""
    data = load_dashboard(root, relpath)
    theme = data.get(name) if isinstance(data, Mapping) else None
    if not isinstance(theme, Mapping):
        raise FingerprintError("theme not found in the themes file")
    return theme


def card_mod_fingerprint(theme: Mapping[str, Any]) -> str:
    """SHA-256 (hex) of the canonical JSON of the theme's keys that start with "card-mod"."""
    rule = {k: v for k, v in theme.items() if isinstance(k, str) and k.startswith(CARD_MOD_PREFIX)}
    if not rule:
        raise FingerprintError("theme has no card-mod keys")
    try:
        text = json.dumps(
            rule, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        )
    except (TypeError, ValueError):
        raise FingerprintError("card-mod keys cannot be encoded") from None
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def read_recorded_fingerprint(path: Path) -> str | None:
    """The first non-comment line of the recorded-fingerprint file, or None when absent."""
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, ValueError):
        return None
    for line in lines:
        text = line.strip()
        if text and not text.startswith("#"):
            return text
    return None


def compare_fingerprint(recorded: str | None, current: str) -> list[str]:
    """The failures of a theme fingerprint against the recorded one; empty when they match."""
    if not recorded or recorded == UNSET_FINGERPRINT:
        return ["no card-mod fingerprint is recorded; review the native rule and record it"]
    if recorded.strip().lower() != current:
        return ["the card-mod rule changed; review the native rule, then record the new value"]
    return []
