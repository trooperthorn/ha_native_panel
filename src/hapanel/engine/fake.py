"""The fake source: a scenario directory read through the offline loader and replayed in memory.

`read_scenario(root)` reads these files, every one of which must resolve under `root` (a link
or `..` that leaves it is refused):

- `dashboard.txt`: the dashboard's path relative to `dashboard/`, for example `overview.yaml`;
- `dashboard/`: the YAML tree, read by `yaml_loader.load_dashboard`, so `!secret` is refused;
- `registries.json`: the shape `hapanel import --registries` takes;
- `states.json`: a `get_states` result, parsed by `states_from_get_states`;
- `themes/optimized.yaml` (optional) and `templates.json` (optional);
- `statistics.json` (optional): `{statistic id: [{"start": epoch ms, "mean": n, "min": n, "max": n},
  ...]}`, the entries `recorder/statistics_during_period` returns. At most `STATISTICS_MAX_BYTES`
  bytes, `MAX_STAT_IDS` ids and `MAX_POINTS_PER_SERIES` entries per id, each entry an object; a
  file that breaks that is refused with a fixed message. Values are checked later, by
  `parse_statistics`, which drops every non-finite or non-number one. Absent means no statistics.
- `energy.json` (optional): `{"prefs": <an energy/get_prefs result>, "statistics": {statistic id:
  [{"start": epoch ms, "change": n}, ...]}}`. At most `ENERGY_MAX_BYTES` bytes, `MAX_ENERGY_IDS`
  ids and `MAX_POINTS_PER_SERIES` entries per id; a file that breaks that is refused with a message
  that names the key, never a value. `parse_energy_prefs` and `parse_statistics` read it later, as
  they read live results. Absent means no energy data.
- `history.json` (optional): `{entity id: [{"s": state text, "lu": epoch seconds}, ...]}`, the
  compressed rows `history/history_during_period` returns for the windrose cards' entities.
  `FakeHistory` moves every time so the newest row falls at the injected now. At most
  `HISTORY_MAX_BYTES` bytes, `MAX_HISTORY_IDS` ids and `MAX_HISTORY_POINTS` entries per id, each
  entry an object; a file that breaks that is refused with a message that names the key, never a
  value. `parse_history` reads it later, as it reads live results. Absent means the windrose
  cards' data is unknown.
- `calendar.json` (optional): `{"anchor": "YYYY-MM-DD", "calendars": {entity id: [event, ...]}}`;
  each event is in the `calendar/event/subscribe` shape (`start`, `end`, `summary`, `location`,
  dates or datetimes as ISO text). `FakeCalendar` moves every date by whole local days so the
  anchor falls on today. At most `CALENDAR_MAX_BYTES` bytes,
  `MAX_CALENDARS` calendars and `MAX_EVENTS_PER_CALENDAR` events each; a file that breaks that is
  refused with a message that names the key, never a value. Absent means every calendar of the
  model is known empty.
- `forecast.json` (optional): `{"anchor": ISO datetime, "forecasts": {weather entity id: {type:
  [entry, ...]}}}`, each type one of `hourly`, `twice_daily` and `daily` and each entry in the
  `weather/subscribe_forecast` shape. `FakeForecast` picks the type from the entity's
  `supported_features` and moves every entry time so the anchor falls on the hour (hourly) or the
  local day (the others) of the injected now. At most `FORECAST_MAX_BYTES` bytes,
  `MAX_FORECAST_ENTITIES` entities and `MAX_FORECAST_ENTRIES` entries per type; a file that breaks
  that is refused with a message that names the key, never a value. Absent means the forecast is
  not known and the radar card shows its fixed note.
- `plan.json` (optional): the stored value of the frontend user-data key `homescape-plan`, what
  `frontend/get_user_data` returns as `value`. At most `PLAN_MAX_BYTES` bytes. `parse_plan` reads
  it later, as it reads a live one, and refuses what it does not know. Absent means no plan.
- `translations.json` (optional): `{"entity_component": {...}, "entity": {...}}`, the `resources`
  maps of the two `frontend/get_translations` categories (each key optional, each value an object);
  absent means no translations. Entries the table does not keep are dropped, as live ones are.

`script.jsonl` (optional) is the timeline. Each line is one JSON object of one of these forms:

- `{"at": 2.0, "event": {...}}`: a compressed `subscribe_entities` event, applied through
  `EntityStore.apply` exactly as live data is;
- `{"at": 5.0, "conn": "RECONNECTING"}`: a `ConnState` name for the connection callback;
- `{"loop": true}`: the last line only; the timeline then repeats, its period being the last `at`.

`at` is seconds from the start of the replay and never decreases. A bad line is refused with a
`script.jsonl:<line>` message that names the key or the type, never a value.

`FakeSource.run` replays the snapshot, then the timeline, with an injected clock and sleep. It
imports no socket, HTTP or WebSocket code and opens nothing.
"""

import json
import logging
import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from hapanel.engine.ha.calendar import MAX_CALENDARS, MAX_EVENTS_PER_CALENDAR
from hapanel.engine.ha.forecast import (
    FORECAST_TYPES,
    MAX_FORECAST_ENTITIES,
    MAX_FORECAST_ENTRIES,
    MAX_TIME_LENGTH,
)
from hapanel.engine.ha.history import (
    MAX_ENERGY_IDS,
    MAX_HISTORY_POINTS,
    MAX_HISTORY_REQUESTS,
    MAX_ID_LENGTH,
    MAX_POINTS_PER_SERIES,
    MAX_STAT_IDS,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import (
    Change,
    EntityState,
    EntityStore,
    states_from_get_states,
)
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.ha.templates import TemplateResult, markdown_spec
from hapanel.engine.importer.model import CardNode
from hapanel.engine.importer.yaml_loader import YamlLoadError, load_dashboard
from hapanel.engine.translations import Translations

log = logging.getLogger(__name__)

DASHBOARD_TXT = "dashboard.txt"
DASHBOARD_DIR = "dashboard"
REGISTRIES_JSON = "registries.json"
STATES_JSON = "states.json"
THEME_DIR = "themes"
THEME_FILE = "optimized.yaml"
TEMPLATES_JSON = "templates.json"
TRANSLATIONS_JSON = "translations.json"
STATISTICS_JSON = "statistics.json"
STATISTICS_MAX_BYTES = 1_048_576  # default, open to change
ENERGY_JSON = "energy.json"
ENERGY_MAX_BYTES = 1_048_576  # default, open to change
HISTORY_JSON = "history.json"
HISTORY_MAX_BYTES = 1_048_576  # default, open to change
MAX_HISTORY_IDS = MAX_HISTORY_REQUESTS * 2  # default, open to change
CALENDAR_JSON = "calendar.json"
CALENDAR_MAX_BYTES = 262_144  # 256 KiB; default, open to change
FORECAST_JSON = "forecast.json"
FORECAST_MAX_BYTES = 262_144  # 256 KiB; default, open to change
PLAN_FILE = "plan.json"
PLAN_MAX_BYTES = 1_048_576  # default, open to change
SCRIPT_JSONL = "script.jsonl"
_REGISTRY_KEYS = ("entities", "devices", "areas", "floors", "labels")

Sleep = Callable[[float], Awaitable[None]]
Clock = Callable[[], float]


class ScenarioError(Exception):
    """A scenario file is missing, unreadable, malformed or leaves the scenario directory."""


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    at: float
    event: Mapping[str, Any] | None = field(default=None, repr=False)
    conn: ConnState | None = None


@dataclass(frozen=True, slots=True)
class ScriptTimeline:
    entries: tuple[TimelineEntry, ...] = ()
    loop: bool = False

    @property
    def period(self) -> float:
        """Seconds one pass takes: the last entry's `at`."""
        return self.entries[-1].at if self.entries else 0.0


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _bad(line: int, why: str) -> ScenarioError:
    return ScenarioError(f"{SCRIPT_JSONL}:{line}: {why}")


def _entry(line: int, obj: Mapping[str, Any]) -> TimelineEntry:
    keys = set(obj)
    if keys not in ({"at", "event"}, {"at", "conn"}):
        unknown = sorted(str(k) for k in keys - {"at", "event", "conn", "loop"})
        if unknown:
            raise _bad(line, f"unknown keys: {', '.join(unknown)}")
        raise _bad(line, 'a line is {"at", "event"}, {"at", "conn"} or {"loop": true}')
    at = obj["at"]
    if not _is_number(at) or not math.isfinite(at) or at < 0:
        raise _bad(line, "at must be a finite number of seconds, zero or more")
    if "event" in obj:
        if not isinstance(obj["event"], Mapping):
            raise _bad(line, "event must be an object")
        return TimelineEntry(float(at), event=obj["event"])
    name = obj["conn"]
    if not isinstance(name, str) or name not in ConnState.__members__:
        raise _bad(line, "conn must be a ConnState name")
    return TimelineEntry(float(at), conn=ConnState[name])


def parse_script(text: str) -> ScriptTimeline:
    """Parse the text of a script.jsonl; raise ScenarioError naming the first bad line."""
    entries: list[TimelineEntry] = []
    loop = False
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        if loop:
            raise _bad(number, "nothing may follow the loop line")
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            raise _bad(number, "not valid JSON") from None
        if not isinstance(obj, dict):
            raise _bad(number, "a line must be a JSON object")
        if set(obj) == {"loop"}:
            if obj["loop"] is not True:
                raise _bad(number, "loop must be true")
            loop = True
            continue
        entry = _entry(number, obj)
        if entries and entry.at < entries[-1].at:
            raise _bad(number, "at must not decrease")
        entries.append(entry)
    if loop and (not entries or entries[-1].at <= 0):
        raise ScenarioError(f"{SCRIPT_JSONL}: loop needs entries that end after time zero")
    return ScriptTimeline(tuple(entries), loop)


@dataclass(frozen=True, slots=True)
class Scenario:
    root: Path
    dashboard: Any = field(repr=False)
    registries: Registries = field(repr=False)
    states: Mapping[str, EntityState] = field(repr=False)
    timeline: ScriptTimeline = field(default_factory=ScriptTimeline, repr=False)
    theme: Any = field(default=None, repr=False)
    templates: Mapping[str, str] | None = field(default=None, repr=False)
    translations: Translations = field(default_factory=Translations, repr=False)
    statistics: Mapping[str, tuple[Mapping[str, Any], ...]] | None = field(
        default=None, repr=False
    )
    energy: Mapping[str, Any] | None = field(default=None, repr=False)  # prefs, statistics
    calendar: Mapping[str, Any] | None = field(default=None, repr=False)  # anchor, calendars
    history: Mapping[str, tuple[Mapping[str, Any], ...]] | None = field(
        default=None, repr=False
    )
    forecast: Mapping[str, Any] | None = field(default=None, repr=False)  # anchor, forecasts
    plan: Any = field(default=None, repr=False)  # the stored value of `homescape-plan`

    def template_result(self, node: CardNode) -> TemplateResult | None:
        """The fixed text of a markdown card from `templates.json`; None when absent.

        The card path is tried first, then the spec key of the card with no user name.
        """
        if self.templates is None:
            return None
        text = self.templates.get(node.path)
        if text is None:
            spec = markdown_spec(node, None)
            text = self.templates.get(spec.key) if spec is not None else None
        if text is None:
            return None
        return TemplateResult(text, None, 0, False)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """The states in the `a` shape of the first subscribe_entities event."""
        return {
            eid: {
                "s": st.state,
                "a": _thaw(st.attributes),
                "lc": st.last_changed,
                "lu": st.last_updated,
                "c": st.context_id,
            }
            for eid, st in self.states.items()
        }


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    if isinstance(value, tuple | list):
        return [_thaw(v) for v in value]
    return value


def _resolve(root: Path, relative: str | Path, base: Path | None = None) -> Path:
    """`relative` under `base` (default root), resolved; refuse anything outside root."""
    path = ((base or root) / relative).resolve()
    if not path.is_relative_to(root):
        raise ScenarioError(f"{relative}: path leaves the scenario directory")
    return path


def _read_text(root: Path, relative: str, *, required: bool) -> str | None:
    path = _resolve(root, relative)
    if not path.is_file():
        if required:
            raise ScenarioError(f"{relative}: missing")
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise ScenarioError(f"{relative}: cannot be read ({type(error).__name__})") from None


def _read_json(root: Path, relative: str, *, required: bool) -> Any:
    text = _read_text(root, relative, required=required)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise ScenarioError(f"{relative}: not valid JSON") from None


def _registries(root: Path) -> Registries:
    data = _read_json(root, REGISTRIES_JSON, required=True)
    if not isinstance(data, Mapping):
        raise ScenarioError(f"{REGISTRIES_JSON}: not a JSON object")
    unknown = sorted(str(k) for k in data if k not in _REGISTRY_KEYS)
    if unknown:
        raise ScenarioError(f"{REGISTRIES_JSON}: unknown keys: {', '.join(unknown)}")
    try:
        return Registries.from_payloads(**{k: data.get(k) for k in _REGISTRY_KEYS})
    except Exception as error:
        raise ScenarioError(f"{REGISTRIES_JSON}: invalid ({type(error).__name__})") from None


def _states(root: Path) -> Mapping[str, EntityState]:
    payload = _read_json(root, STATES_JSON, required=True)
    if not isinstance(payload, list):
        raise ScenarioError(f"{STATES_JSON}: not a JSON list")
    states = states_from_get_states(payload)
    # states_from_get_states skips a malformed entry with a warning; a fixture must not shrink
    # silently, so a skipped or repeated entry refuses the scenario.
    if len(states) != len(payload):
        raise ScenarioError(f"{STATES_JSON}: a malformed or repeated entry")
    return states


def _templates(root: Path) -> Mapping[str, str] | None:
    data = _read_json(root, TEMPLATES_JSON, required=False)
    if data is None:
        return None
    if not isinstance(data, Mapping) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise ScenarioError(f"{TEMPLATES_JSON}: not an object of strings")
    return dict(data)


def _translations(root: Path) -> Translations:
    data = _read_json(root, TRANSLATIONS_JSON, required=False)
    if data is None:
        return Translations()
    if not isinstance(data, Mapping) or not set(data) <= {"entity_component", "entity"}:
        raise ScenarioError(f"{TRANSLATIONS_JSON}: not an object of the two resource maps")
    if not all(isinstance(v, Mapping) for v in data.values()):
        raise ScenarioError(f"{TRANSLATIONS_JSON}: each resource map must be an object")
    return Translations.from_resources(
        entity=data.get("entity"), entity_component=data.get("entity_component")
    )


def _statistics(root: Path) -> Mapping[str, tuple[Mapping[str, Any], ...]] | None:
    path = _resolve(root, STATISTICS_JSON)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{STATISTICS_JSON}: cannot be read") from None
    if size > STATISTICS_MAX_BYTES:
        raise ScenarioError(f"{STATISTICS_JSON}: too large")
    data = _read_json(root, STATISTICS_JSON, required=False)
    shape = ScenarioError(f"{STATISTICS_JSON}: not an object of lists of objects")
    if not isinstance(data, Mapping) or len(data) > MAX_STAT_IDS:
        raise shape
    out: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for key, entries in data.items():
        if not isinstance(key, str) or not key or len(key) > MAX_ID_LENGTH:
            raise shape
        if not isinstance(entries, list) or len(entries) > MAX_POINTS_PER_SERIES:
            raise shape
        if not all(isinstance(entry, Mapping) for entry in entries):
            raise shape
        out[key] = tuple(entries)
    return out


def _energy(root: Path) -> Mapping[str, Any] | None:
    path = _resolve(root, ENERGY_JSON)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{ENERGY_JSON}: cannot be read") from None
    if size > ENERGY_MAX_BYTES:
        raise ScenarioError(f"{ENERGY_JSON}: too large")
    data = _read_json(root, ENERGY_JSON, required=False)
    if not isinstance(data, Mapping) or not set(data) <= {"prefs", "statistics"}:
        raise ScenarioError(f"{ENERGY_JSON}: not an object with only the keys prefs and statistics")
    if not isinstance(data.get("prefs"), Mapping):
        raise ScenarioError(f"{ENERGY_JSON}: prefs is not an object")
    stats = data.get("statistics", {})
    shape = ScenarioError(f"{ENERGY_JSON}: statistics is not an object of lists of objects")
    if not isinstance(stats, Mapping) or len(stats) > MAX_ENERGY_IDS:
        raise shape
    kept: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for key, entries in stats.items():
        if not isinstance(key, str) or not key or len(key) > MAX_ID_LENGTH:
            raise shape
        if not isinstance(entries, list) or len(entries) > MAX_POINTS_PER_SERIES:
            raise shape
        if not all(isinstance(entry, Mapping) for entry in entries):
            raise shape
        kept[key] = tuple(entries)
    return {"prefs": data["prefs"], "statistics": kept}


def _history(root: Path) -> Mapping[str, tuple[Mapping[str, Any], ...]] | None:
    path = _resolve(root, HISTORY_JSON)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{HISTORY_JSON}: cannot be read") from None
    if size > HISTORY_MAX_BYTES:
        raise ScenarioError(f"{HISTORY_JSON}: too large")
    data = _read_json(root, HISTORY_JSON, required=False)
    shape = ScenarioError(f"{HISTORY_JSON}: not an object of lists of objects")
    if not isinstance(data, Mapping):
        raise shape
    if len(data) > MAX_HISTORY_IDS:
        raise ScenarioError(f"{HISTORY_JSON}: too many entity ids")
    out: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for key, entries in data.items():
        if not isinstance(key, str) or not key or len(key) > MAX_ID_LENGTH:
            raise shape
        if not isinstance(entries, list):
            raise shape
        if len(entries) > MAX_HISTORY_POINTS:
            raise ScenarioError(f"{HISTORY_JSON}: too many entries")
        if not all(isinstance(entry, Mapping) for entry in entries):
            raise shape
        out[key] = tuple(entries)
    return out


def _calendar(root: Path) -> Mapping[str, Any] | None:
    path = _resolve(root, CALENDAR_JSON)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{CALENDAR_JSON}: cannot be read") from None
    if size > CALENDAR_MAX_BYTES:
        raise ScenarioError(f"{CALENDAR_JSON}: too large")
    data = _read_json(root, CALENDAR_JSON, required=False)
    if not isinstance(data, Mapping) or set(data) != {"anchor", "calendars"}:
        raise ScenarioError(
            f"{CALENDAR_JSON}: not an object with exactly the keys anchor and calendars"
        )
    anchor = data["anchor"]
    try:
        valid = isinstance(anchor, str) and len(anchor) == 10 and bool(date.fromisoformat(anchor))
    except ValueError:
        valid = False
    if not valid:
        raise ScenarioError(f"{CALENDAR_JSON}: anchor is not a YYYY-MM-DD date")
    calendars = data["calendars"]
    shape = ScenarioError(f"{CALENDAR_JSON}: calendars is not an object of lists of objects")
    if not isinstance(calendars, Mapping) or len(calendars) > MAX_CALENDARS:
        raise shape
    kept: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for key, events in calendars.items():
        if not isinstance(key, str) or not key or len(key) > MAX_ID_LENGTH:
            raise shape
        if not isinstance(events, list) or len(events) > MAX_EVENTS_PER_CALENDAR:
            raise shape
        if not all(isinstance(event, Mapping) for event in events):
            raise shape
        kept[key] = tuple(events)
    return {"anchor": anchor, "calendars": kept}


def _forecast(root: Path) -> Mapping[str, Any] | None:
    path = _resolve(root, FORECAST_JSON)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{FORECAST_JSON}: cannot be read") from None
    if size > FORECAST_MAX_BYTES:
        raise ScenarioError(f"{FORECAST_JSON}: too large")
    data = _read_json(root, FORECAST_JSON, required=False)
    if not isinstance(data, Mapping) or set(data) != {"anchor", "forecasts"}:
        raise ScenarioError(
            f"{FORECAST_JSON}: not an object with exactly the keys anchor and forecasts"
        )
    anchor = data["anchor"]
    try:
        valid = (
            isinstance(anchor, str)
            and 0 < len(anchor) <= MAX_TIME_LENGTH
            and 1970 <= datetime.fromisoformat(anchor).year <= 9000  # room for any zone shift
        )
    except ValueError:
        valid = False
    if not valid:
        raise ScenarioError(f"{FORECAST_JSON}: anchor is not an ISO date and time")
    forecasts = data["forecasts"]
    shape = ScenarioError(
        f"{FORECAST_JSON}: forecasts is not an object of objects of lists of objects"
    )
    if not isinstance(forecasts, Mapping) or len(forecasts) > MAX_FORECAST_ENTITIES:
        raise shape
    kept: dict[str, dict[str, tuple[Mapping[str, Any], ...]]] = {}
    for key, types in forecasts.items():
        if not isinstance(key, str) or not key or len(key) > MAX_ID_LENGTH:
            raise shape
        if not isinstance(types, Mapping):
            raise shape
        if not set(types) <= set(FORECAST_TYPES):
            raise ScenarioError(f"{FORECAST_JSON}: forecasts holds an unknown type name")
        out: dict[str, tuple[Mapping[str, Any], ...]] = {}
        for kind, entries in types.items():
            if not isinstance(entries, list) or len(entries) > MAX_FORECAST_ENTRIES:
                raise shape
            if not all(isinstance(entry, Mapping) for entry in entries):
                raise shape
            out[kind] = tuple(entries)
        kept[key] = out
    return {"anchor": anchor, "forecasts": kept}


def _load_yaml(tree: Path, relative: str | Path) -> Any:
    try:
        return load_dashboard(tree, relative)
    except YamlLoadError as error:
        raise ScenarioError(str(error)) from None
    except OSError as error:
        raise ScenarioError(f"{relative}: cannot be read ({type(error).__name__})") from None


def _plan(root: Path) -> Any:
    path = _resolve(root, PLAN_FILE)
    if not path.is_file():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        raise ScenarioError(f"{PLAN_FILE}: cannot be read") from None
    if size > PLAN_MAX_BYTES:
        raise ScenarioError(f"{PLAN_FILE}: too large")
    return _read_json(root, PLAN_FILE, required=False)


def read_scenario(root: str | Path) -> Scenario:
    """Read a scenario directory; raise ScenarioError for anything wrong with it."""
    base = Path(root).resolve()
    if not base.is_dir():
        raise ScenarioError("scenario directory does not exist")
    named = _read_text(base, DASHBOARD_TXT, required=True)
    relative = (named or "").strip()
    if not relative:
        raise ScenarioError(f"{DASHBOARD_TXT}: empty")
    tree = _resolve(base, DASHBOARD_DIR)
    _resolve(base, relative, tree)
    dashboard = _load_yaml(tree, relative)
    theme = None
    if _resolve(base, Path(THEME_DIR) / THEME_FILE).is_file():
        theme = _load_yaml(_resolve(base, THEME_DIR), THEME_FILE)
    script = _read_text(base, SCRIPT_JSONL, required=False)
    return Scenario(
        root=base,
        dashboard=dashboard,
        registries=_registries(base),
        states=_states(base),
        timeline=parse_script(script) if script is not None else ScriptTimeline(),
        theme=theme,
        templates=_templates(base),
        translations=_translations(base),
        statistics=_statistics(base),
        energy=_energy(base),
        calendar=_calendar(base),
        history=_history(base),
        forecast=_forecast(base),
        plan=_plan(base),
    )


class FakeSource:
    """Replays a scenario into an EntityStore with an injected clock; opens nothing."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario

    async def run(
        self,
        store: EntityStore,
        on_conn_state: Callable[[ConnState], None],
        on_changes: Callable[[list[Change]], None],
        sleep: Sleep,
        clock: Clock,
    ) -> None:
        """Replay the snapshot, then the timeline; a looping timeline never returns.

        The snapshot goes through `EntityStore.replace`, then `on_conn_state(CONNECTED)`.
        Each entry waits until `start + offset + at` on `clock` (awaiting `sleep` for the
        remainder), then applies the event through `EntityStore.apply` or reports the
        ConnState. `on_changes` is called only with a non-empty list.
        """
        start = clock()
        changes = store.replace(self.scenario.snapshot())
        if changes:
            on_changes(changes)
        on_conn_state(ConnState.CONNECTED)
        timeline = self.scenario.timeline
        offset = 0.0
        while True:
            for entry in timeline.entries:
                delay = start + offset + entry.at - clock()
                if delay > 0:
                    await sleep(delay)
                if entry.conn is not None:
                    on_conn_state(entry.conn)
                else:
                    changes = store.apply(entry.event)
                    if changes:
                        on_changes(changes)
            if not timeline.loop:
                return
            offset += timeline.period
