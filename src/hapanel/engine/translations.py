"""Translated state names (GUI-DESIGN.md E9, E13).

Translations is built from the `resources` maps of the `entity` and `entity_component` categories
of a frontend/get_translations result. Only these key shapes are kept, and only with string values:

    component.<domain>.entity_component.<device class or _>.state.<state>   (entity_component)
    component.<platform>.entity.<domain>.<translation key>.state.<state>    (entity)

and the same two with `state_attributes.<attribute>.state.<value>` at the end, for the value of an
attribute such as `hvac_action`.

Everything else is ignored and counted, never logged by value: the payload is untrusted. The
table is capped in entry count and in text length. The lookup order is the frontend's
(src/common/entity/compute_state_display.ts): the entity's platform translation key, then the
device class, then "_", else None. Text is returned as stored; format.state_text cleans it.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from hapanel.engine.ha.registries import EntityEntry

MAX_ENTRIES = 20000
MAX_VALUE_LEN = 128
MAX_KEY_LEN = 255
_KEY_PARTS = {"entity_component": 6, "entity": 7}


def _kept(key: Any, value: Any, category: str) -> bool:
    if not isinstance(key, str) or not isinstance(value, str):
        return False
    if not value.strip() or len(value) > MAX_VALUE_LEN or len(key) > MAX_KEY_LEN:
        return False
    parts = key.split(".")
    if len(parts) == _KEY_PARTS[category] + 2 and parts[-4] == "state_attributes":
        del parts[-4:-2]
    if len(parts) != _KEY_PARTS[category] or parts[0] != "component":
        return False
    if parts[2] != category or parts[-2] != "state":
        return False
    return all(parts)


@dataclass(frozen=True, slots=True)
class Translations:
    table: Mapping[str, str] = field(default_factory=dict)
    # entries dropped as malformed, foreign or over the caps; not part of equality
    ignored: int = field(default=0, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.table, MappingProxyType):
            object.__setattr__(self, "table", MappingProxyType(dict(self.table)))

    @classmethod
    def from_resources(cls, entity: Any = None, entity_component: Any = None) -> "Translations":
        """Build from the two `resources` maps; a value that is not a map counts as empty."""
        table: dict[str, str] = {}
        ignored = 0
        for category, resources in (("entity_component", entity_component), ("entity", entity)):
            if not isinstance(resources, Mapping):
                continue
            for key, value in resources.items():
                if not _kept(key, value, category):
                    ignored += 1
                elif len(table) >= MAX_ENTRIES and key not in table:
                    ignored += 1
                else:
                    table[key] = value
        return cls(MappingProxyType(table), ignored)

    def state(
        self,
        entity_id: str,
        entry: EntityEntry | None,
        device_class: str | None,
        state: str,
        under: str = "",
    ) -> str | None:
        """The translated name of state, or None; `under` is what stands before `state`."""
        domain = entity_id.partition(".")[0]
        if entry is not None and entry.translation_key and entry.platform:
            found = self.table.get(
                f"component.{entry.platform}.entity.{domain}.{entry.translation_key}"
                f".{under}state.{state}"
            )
            if found is not None:
                return found
        if isinstance(device_class, str) and device_class:
            found = self.table.get(
                f"component.{domain}.entity_component.{device_class}.{under}state.{state}"
            )
            if found is not None:
                return found
        return self.table.get(f"component.{domain}.entity_component._.{under}state.{state}")

    def attribute(
        self, entity_id: str, entry: EntityEntry | None, device_class: str | None,
        attribute: str, value: str,
    ) -> str | None:
        """The translated text of an attribute's value, or None."""
        return self.state(
            entity_id, entry, device_class, value, f"state_attributes.{attribute}."
        )
