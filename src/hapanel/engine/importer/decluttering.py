"""Decluttering template expansion, a port of the decluttering-card fork's engine (PLAN.md 5.2).

`expand_template(template, variables)` ports `src/template-engine.ts` of the fork exactly, quirks
included: the template content is serialised to JSON text, `[[key]]` and `[[key|fallback]]` tokens
are replaced as text, and the result is parsed back. The quirks are deliberate and covered by
tests/test_decluttering.py:

- A number or boolean value replaces only the quoted form `"[[key]]"`; so does an object or array.
  `"[[size]]px"` is therefore left as it is. Numbers print as JavaScript's String() does (`true`,
  `2` for 2.0, `1e-7`).
- Any other value (a string, or null which becomes the text `null`) replaces every occurrence of
  the token text, unescaped. A value holding a quote gives invalid JSON, reported as an
  ExpansionError.
- A fallback is used verbatim, spaces included, only when no variable has the key.
- The caller's variables beat the template's defaults whatever their order.
- A hyphenated key is not a token and stays verbatim.
- The replacement text follows String.prototype.replace with a string: `$$`, `$&`, `` $` `` and
  `$'` are special.
- With no variables, no default and no `[[` in the content, the content is returned unchanged.
- A non-string map key is named as JavaScript names it (`true`, `1` for 1.0, `null`); a YAML date
  or timestamp is ISO text, as HA's JSON encoder sends it. A template too deeply nested for the
  recursion limit is an ExpansionError.

`find_template` and `expand_dashboard` port `src/templates-registry.ts` and the static part of the
card. A card that uses `repeat` is recorded as an ExpansionError; `for_each` cards are left for the
for-each slice. Nesting is guarded by a chain of template names that refuses cycles (a stricter
guard than the fork's, which threads the chain only through a template whose whole content is a
nested card). The input config is never changed; failed cards stay in the output as they were.
Anything nested too deeply for the recursion limit (a variable, an expansion, a template body in
`decluttering_templates`, or plain view content) is an ExpansionError record at the nearest map
that holds it, not an abort. Such a node cannot be copied, so the output holds the input object
itself there, not a copy; a caller that mutates the output must not mutate those nodes.

`expand_card(dashboard, card, path, chain)` expands the decluttering cards inside one card against
the whole dashboard (nested templates are found there), with `chain` naming the templates the card
is already in; the model uses it for each card a `for_each` produces.
"""

import copy
import datetime
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

CARD_TYPE = "custom:decluttering-card"
TEMPLATE_CARD_TYPE = "custom:decluttering-template"
_THING_KEYS = ("card", "row", "element")
_TOO_DEEP = "template is nested too deeply"

# JavaScript's \s, which differs from Python's (no \x1c-\x1f or \x85, but U+FEFF).
_WS = r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
_TOKEN = re.compile(rf"\[\[{_WS}*([a-zA-Z0-9_.]+){_WS}*(?:\|([^\[\]]*))?{_WS}*\]\]")


# Expansion reasons are fixed texts, some with a template name inside; the code is the first
# matching fragment's code, so no name or value from the config reaches an error.
_CODES: tuple[tuple[str, str], ...] = (
    ("nested too deeply", "too_deep"),
    ("repeat is not supported", "repeat_unsupported"),
    ("no template name", "template_name_missing"),
    ("was not found", "template_not_found"),
    ("references itself", "template_cycle"),
    ("variables must be", "variables_invalid"),
    ("each variable must be", "variables_invalid"),
    ("no card, row or element content", "template_empty"),
    ("not valid JSON", "expansion_invalid"),
    ("is not JSON", "expansion_invalid"),
    ("for_each", "for_each_invalid"),
)
CODE_OTHER = "expansion_failed"


def reason_code(reason: str) -> str:
    """The fixed code of an expansion reason; no name or value from the config reaches it."""
    for fragment, code in _CODES:
        if fragment in reason:
            return code
    return CODE_OTHER


class ExpansionError(Exception):
    """A decluttering card could not be expanded; kept as a coverage record."""

    def __init__(self, reason: str, path: str = "", template: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.path = path
        self.template = template

    def __str__(self) -> str:
        where = f"{self.path}: " if self.path else ""
        return f"{where}{self.reason}"

    def at(self, path: str, template: str | None) -> "ExpansionError":
        return ExpansionError(self.reason, path, template)


@dataclass
class ExpansionResult:
    config: Any
    errors: list[ExpansionError] = field(default_factory=list)
    expanded: int = 0  # decluttering cards replaced by their template (nested ones included)
    expanded_paths: list[str] = field(default_factory=list)  # their paths, one per card


# --- JavaScript value semantics -------------------------------------------------------------


def _truthy(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value != 0 and value == value
    if isinstance(value, str):
        return value != ""
    return True


def _js_number(value: float) -> str:
    """Number::toString for a double."""
    if value != value:
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).as_tuple()
    digits = "".join(map(str, digit_tuple)).rstrip("0")
    n = int(exponent) + len(digit_tuple)
    k = len(digits)
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * -n + digits
    e = n - 1
    mark = "+" if e >= 0 else "-"
    body = digits if k == 1 else digits[0] + "." + digits[1:]
    return f"{sign}{body}e{mark}{abs(e)}"


def number_text(value: int | float) -> str:
    if isinstance(value, int) and abs(value) <= 2**53:
        return str(value)
    try:
        number = float(value)
    except OverflowError:  # an int too large for a double is Infinity in JavaScript
        return "Infinity" if value > 0 else "-Infinity"
    return _js_number(number)


def _js_string(value: Any) -> str:
    """String(value) for the values a dashboard can hold."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return number_text(value)
    if isinstance(value, str):
        return value
    if isinstance(value, datetime.date):
        return value.isoformat()
    return _stringify(value)


def _key_text(key: Any) -> str:
    """A map key as JavaScript names a property: True is 'true', 1.0 is '1', None is 'null'."""
    return key if isinstance(key, str) else _js_string(key)


def _key_order(keys: list[str]) -> list[str]:
    """Own-property order of a JS object: array-index keys ascending, then the rest as inserted."""
    index = [k for k in keys if k.isascii() and k.isdigit() and (k == "0" or k[0] != "0")]
    index = [k for k in index if int(k) < 2**32 - 1]
    rest = [k for k in keys if k not in set(index)]
    return sorted(index, key=int) + rest


def _stringify(value: Any) -> str:
    """JSON.stringify for a value parsed from JSON or YAML."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return "null"
        return number_text(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        return "[" + ",".join(_stringify(item) for item in value) + "]"
    if isinstance(value, datetime.date):
        # A YAML timestamp from the offline loader; HA's JSON encoder sends it as ISO text.
        return json.dumps(value.isoformat())
    if isinstance(value, Mapping):
        by_name = {_key_text(k): v for k, v in value.items()}
        parts = [
            json.dumps(k, ensure_ascii=False) + ":" + _stringify(by_name[k])
            for k in _key_order(list(by_name))
        ]
        return "{" + ",".join(parts) + "}"
    raise ExpansionError(f"value of type {type(value).__name__} is not JSON")


def _expand_replacement(repl: str, matched: str, before: str, after: str) -> str:
    if "$" not in repl:
        return repl
    out: list[str] = []
    i = 0
    while i < len(repl):
        ch = repl[i]
        nxt = repl[i + 1] if i + 1 < len(repl) else ""
        if ch == "$" and nxt == "$":
            out.append("$")
        elif ch == "$" and nxt == "&":
            out.append(matched)
        elif ch == "$" and nxt == "`":
            out.append(before)
        elif ch == "$" and nxt == "'":
            out.append(after)
        else:
            out.append(ch)
            i += 1
            continue
        i += 2
    return "".join(out)


def _replace_all(text: str, needle: str, repl: str) -> str:
    """text.replace(new RegExp(escaped needle, 'gm'), repl) with a string repl."""
    out: list[str] = []
    pos = 0
    while True:
        at = text.find(needle, pos)
        if at < 0:
            break
        out.append(text[pos:at])
        out.append(_expand_replacement(repl, needle, text[:at], text[at + len(needle) :]))
        pos = at + len(needle)
    out.append(text[pos:])
    return "".join(out)


def _parse_float(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() and abs(value) < 2**53 else value


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _js_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """JSON.parse's object: a duplicate key keeps its first place, integer keys come first."""
    by_name = dict(pairs)
    return {key: by_name[key] for key in _key_order(list(by_name))}


# --- expand_template ------------------------------------------------------------------------


def _entries(variables: Any) -> list[tuple[str, Any]]:
    if not isinstance(variables, list):
        raise ExpansionError("variables must be a list of single-key maps")
    entries: list[tuple[str, Any]] = []
    for variable in variables:
        if not isinstance(variable, Mapping):
            raise ExpansionError("each variable must be a single-key map")
        if not variable:
            continue
        by_name = {_key_text(k): v for k, v in variable.items()}
        first = _key_order(list(by_name))[0]
        entries.append((first, by_name[first]))
    return entries


def _content(template: Mapping[str, Any]) -> Any:
    for key in ("card", "element", "row"):
        if template.get(key) is not None:
            return template[key]
    return None


def expand_template(
    template: Mapping[str, Any], variables: list[Any] | None, *, keep: Collection[str] = ()
) -> Any:
    """Expand one template with the caller's variables, as template-engine.ts does.

    Tokens whose key is in `keep` are left as they are (no value, no fallback), for a later pass.
    """
    content = _content(template)
    if content is None:
        raise ExpansionError("template has no card, row or element content")
    try:
        return _expand(template, content, variables, keep)
    except RecursionError:
        raise ExpansionError(_TOO_DEEP) from None


def _expand(
    template: Mapping[str, Any], content: Any, variables: list[Any] | None, keep: Collection[str]
) -> Any:
    raw_json = _stringify(content)
    if variables is None and not _truthy(template.get("default")) and "[[" not in raw_json:
        return content

    merged: dict[str, Any] = {}
    if _truthy(template.get("default")):
        merged.update(_entries(template["default"]))
    if variables is not None:
        merged.update(_entries(variables))

    seen: set[str] = set()
    tokens: list[tuple[str, str, str | None]] = []
    for match in _TOKEN.finditer(raw_json):
        full = match.group(0)
        if full not in seen:
            seen.add(full)
            tokens.append((full, match.group(1), match.group(2)))

    text = raw_json
    for full, key, fallback in tokens:
        if key in keep:
            continue
        if key in merged:
            value = merged[key]
            if isinstance(value, bool | int | float):
                text = _replace_all(text, f'"{full}"', _js_string(value))
            elif isinstance(value, list | tuple | Mapping):
                text = _replace_all(text, f'"{full}"', _stringify(value))
            else:
                text = _replace_all(text, full, _js_string(value))
        elif fallback is not None:
            text = _replace_all(text, full, fallback)

    try:
        return json.loads(
            text,
            parse_float=_parse_float,
            parse_constant=_reject_constant,
            object_pairs_hook=_js_object,
        )
    except (ValueError, RecursionError) as exc:
        position = getattr(exc, "pos", None)
        where = f" at character {position}" if position is not None else ""
        raise ExpansionError(f"expansion is not valid JSON{where}") from None


# --- lookup ---------------------------------------------------------------------------------


def _is_template_card(card: Any, name: str) -> bool:
    return (
        isinstance(card, Mapping)
        and card.get("type") == TEMPLATE_CARD_TYPE
        and card.get("template") == name
    )


def _card_lists(view: Any) -> list[Any]:
    """A view's top-level cards, then each section's top-level cards, in order."""
    lists: list[Any] = []
    if not isinstance(view, Mapping):
        return lists
    if _truthy(view.get("cards")):
        lists.append(view["cards"])
    sections = view.get("sections")
    if _truthy(sections) and isinstance(sections, list):
        for section in sections:
            if isinstance(section, Mapping) and _truthy(section.get("cards")):
                lists.append(section["cards"])
    return lists


def find_template(name: str, dashboard: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Port of getTemplateConfig: dashboard-level templates first, then template cards."""
    templates = dashboard.get("decluttering_templates")
    if isinstance(templates, Mapping) and name in templates:
        found = templates[name]
        if _truthy(found) and isinstance(found, Mapping):
            return found
    views = dashboard.get("views")
    if isinstance(views, list):
        for view in views:
            for cards in _card_lists(view):
                if not isinstance(cards, list):
                    continue
                for card in cards:
                    if _is_template_card(card, name):
                        return card  # type: ignore[no-any-return]
    return None


def thing_type(template: Mapping[str, Any]) -> str | None:
    """Port of getThingType: the one of card, row, element the template defines, else None."""
    present = [key for key in template if key in _THING_KEYS]
    return present[0] if len(present) == 1 else None


# --- expand_dashboard -----------------------------------------------------------------------


class _Expander:
    def __init__(self, dashboard: Mapping[str, Any]) -> None:
        self.dashboard = dashboard
        self.errors: list[ExpansionError] = []
        self.expanded = 0
        self.expanded_paths: list[str] = []

    def too_deep(self, node: Any, path: str, template: str | None) -> Any:
        """Record a node too deeply nested to walk or copy; it stays in the output as is."""
        self.errors.append(ExpansionError(_TOO_DEEP).at(path, template))
        return node

    def walk(self, node: Any, path: str, chain: list[str]) -> Any:
        if isinstance(node, list):
            return [self.walk(item, f"{path}[{i}]", chain) for i, item in enumerate(node)]
        if not isinstance(node, Mapping):
            return copy.deepcopy(node)
        try:
            return self.mapping(node, path, chain)
        except RecursionError:
            name = node.get("template") if node.get("type") == TEMPLATE_CARD_TYPE else None
            return self.too_deep(node, path, name if isinstance(name, str) else None)

    def mapping(self, node: Mapping[str, Any], path: str, chain: list[str]) -> Any:
        card_type = node.get("type")
        if card_type == CARD_TYPE:
            return self.card(node, path, chain)
        if card_type == TEMPLATE_CARD_TYPE:
            return copy.deepcopy(dict(node))
        return {
            key: self.walk(value, f"{path}.{key}" if path else str(key), chain)
            for key, value in node.items()
        }

    def card(self, card: Mapping[str, Any], path: str, chain: list[str]) -> Any:
        name = card.get("template")
        has_repeat = _truthy(card.get("repeat"))
        if _truthy(card.get("for_each")) and not has_repeat:
            return copy.deepcopy(dict(card))  # the for-each slice expands these
        shown = name if isinstance(name, str) else None
        try:
            if has_repeat:
                raise ExpansionError("repeat is not supported by the static expander")
            if not isinstance(name, str) or not name:
                raise ExpansionError("decluttering card has no template name")
            if name in chain:
                raise ExpansionError(
                    f'template "{name}" references itself ({" -> ".join([*chain, name])})'
                )
            template = find_template(name, self.dashboard)
            if template is None:
                raise ExpansionError(f'template "{name}" was not found')
            if thing_type(template) is None:
                raise ExpansionError(
                    f'template "{name}" must define exactly one of card, row, element'
                )
            variables = card.get("variables")
            expanded = expand_template(template, variables if _truthy(variables) else None)
        except ExpansionError as exc:
            self.errors.append(exc.at(path, shown))
            return _unchanged(card)
        self.expanded += 1
        self.expanded_paths.append(path)
        try:
            return self.walk(expanded, path, [*chain, name])
        except RecursionError:
            self.errors.append(ExpansionError(_TOO_DEEP).at(path, shown))
            return _unchanged(card)


def _unchanged(card: Mapping[str, Any]) -> Any:
    """A copy of a card that failed; the input card itself when it is too deep to copy."""
    try:
        return copy.deepcopy(dict(card))
    except RecursionError:
        return card


def expand_dashboard(config: Mapping[str, Any]) -> ExpansionResult:
    """Expand every decluttering card that uses neither for_each nor repeat.

    The `decluttering_templates` key is left as it is. Returns a new config and the records of
    the cards that could not be expanded; those cards stay in place unchanged.
    """
    expander = _Expander(config)
    out: dict[str, Any] = {}
    for key, value in config.items():
        if key == "decluttering_templates" and isinstance(value, Mapping):
            out[key] = {
                name: _copy_or_record(expander, entry, f"{key}.{name}", str(name))
                for name, entry in value.items()
            }
        elif key == "decluttering_templates":
            out[key] = _copy_or_record(expander, value, str(key), None)
        else:
            try:
                out[key] = expander.walk(value, str(key), [])
            except RecursionError:
                out[key] = expander.too_deep(value, str(key), None)
    return ExpansionResult(
        out, expander.errors, expander.expanded, expander.expanded_paths
    )


def expand_card(
    dashboard: Mapping[str, Any], card: Any, path: str, chain: Sequence[str] = ()
) -> ExpansionResult:
    """Expand the decluttering cards inside one card against the full `dashboard`.

    `chain` holds the names of the templates this card already sits in, so a nested template
    that names one of them is a cycle. Templates are looked up in `dashboard`, never in `card`.
    Failed cards stay in place and are recorded with their path under `path`.
    """
    expander = _Expander(dashboard)
    try:
        out = expander.walk(card, path, list(chain))
    except RecursionError:
        out = expander.too_deep(card, path, None)
    return ExpansionResult(
        out, expander.errors, expander.expanded, expander.expanded_paths
    )


def _copy_or_record(expander: _Expander, value: Any, path: str, template: str | None) -> Any:
    try:
        return copy.deepcopy(value)
    except RecursionError:
        return expander.too_deep(value, path, template)
