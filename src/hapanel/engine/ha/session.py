"""Entity session: subscribe_entities wired into the store across reconnects (PLAN.md 4.3, 4.4).

`EntitySession.on_connected` is the supervisor's `on_connected` coroutine and `on_state` its state
callback. On each CONNECTED it sends `subscribe_entities`, with `entity_ids` when a non-empty set is
configured. The ids are lowercased and validated when the session is built, because one bad id
makes Home Assistant fail the whole subscribe; a bad id raises ValueError there and nothing is
sent. An empty or absent set subscribes to everything and logs that it did.

`set_entity_ids` refuses an empty or None set with SubscriptionError (the constructor's default
still means all). It swaps the set: while connected it subscribes with the new ids first (its first
event goes to `store.replace`), then unsubscribes the old id; events of the old stream are ignored.

The first event after each subscribe is the snapshot and goes to `EntityStore.replace()`, so a
reconnect emits only the diff; later events go to `apply()`. The subscription id is dropped when the
connection drops. `on_connected` stays pending until the connection closes, so staleness is known
at the moment of the drop, not when the next attempt starts. `is_stale` is true while not CONNECTED
and until the new snapshot is applied.

Changes reach a ChangeSink in batches, at most once per BATCH_SECONDS (16 ms), through
ChangeBatcher. The batcher keeps no values: a Change names the entity, and the consumer reads the
latest state from the store. Within one window an entity's changes collapse to one: changed keys
are unioned, add then remove is a remove, remove then add is an add. The clock and sleep are
injected; nothing here knows Qt.
"""

import asyncio
import logging
import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol

from hapanel.engine.ha.conn import HAConnection, HAConnectionError
from hapanel.engine.ha.store import Change, ChangeKind, EntityStore
from hapanel.engine.ha.supervisor import ConnState, Sleep

log = logging.getLogger(__name__)

BATCH_SECONDS = 0.016
_MAX_ID_LEN = 255
# Home Assistant's valid_entity_id: no leading, trailing or doubled underscore in a part.
_VALID_ENTITY_ID = re.compile(r"(?!.+__)(?!_)[a-z0-9_]+(?<!_)\.(?!_)[a-z0-9_]+(?<!_)")


class SubscriptionError(Exception):
    """The subscription set could not be built or applied (for example, it is empty)."""


class ChangeSink(Protocol):
    """Receives one list of Changes per batch window."""

    def on_changes(self, changes: list[Change]) -> None: ...


def validate_entity_ids(entity_ids: Iterable[str] | None) -> list[str]:
    """Lowercase, de-duplicate and validate ids; raise ValueError naming the first bad one."""
    out: list[str] = []
    for raw in entity_ids or ():
        if not isinstance(raw, str):
            raise ValueError("entity id is not a string")
        entity_id = raw.lower()
        if len(entity_id) > _MAX_ID_LEN or not _VALID_ENTITY_ID.fullmatch(entity_id):
            raise ValueError(f"invalid entity id: {raw[:64]!r}")
        if entity_id not in out:
            out.append(entity_id)
    return out


def _merge(prev: Change | None, new: Change) -> Change:
    if prev is None:
        return new
    if new.kind is ChangeKind.REMOVED:
        return Change(new.entity_id, ChangeKind.REMOVED)
    if prev.kind is ChangeKind.REMOVED:
        # Remove then add is an add; the entity was replaced, so only the new keys count.
        return Change(new.entity_id, ChangeKind.ADDED, new.changed_attribute_keys)
    keys = prev.changed_attribute_keys | new.changed_attribute_keys
    kind = ChangeKind.ADDED if ChangeKind.ADDED in (prev.kind, new.kind) else ChangeKind.CHANGED
    return Change(new.entity_id, kind, keys)


class ChangeBatcher:
    """Collapses changes per entity and delivers them to a sink at most once per interval."""

    def __init__(
        self,
        sink: ChangeSink,
        clock: Callable[[], float] = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        interval: float = BATCH_SECONDS,
    ) -> None:
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._interval = interval
        self._pending: dict[str, Change] = {}
        self._last: float | None = None
        self._task: asyncio.Task[None] | None = None

    def add(self, changes: Iterable[Change]) -> None:
        """Queue changes; the first one after an idle period schedules the delivery."""
        added = False
        for change in changes:
            self._pending[change.entity_id] = _merge(self._pending.get(change.entity_id), change)
            added = True
        if added and self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        wait = 0.0
        if self._last is not None:
            wait = max(0.0, self._last + self._interval - self._clock())
        await self._sleep(wait)
        self._task = None
        self._deliver()

    def _deliver(self) -> None:
        if not self._pending:
            return
        batch = list(self._pending.values())
        self._pending = {}
        self._last = self._clock()
        try:
            self._sink.on_changes(batch)
        except Exception:
            log.exception("change sink raised")

    async def aclose(self) -> None:
        """Cancel the timer and deliver whatever is pending."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._deliver()


class _Subscription:
    """State of one subscribe_entities call; a new one per connection."""

    def __init__(self) -> None:
        self.snapshot_applied = False
        self.sub_id: int | None = None
        self.warned = False


class EntitySession:
    """Feeds one EntityStore from subscribe_entities for as long as the supervisor reconnects."""

    def __init__(
        self,
        store: EntityStore,
        sink: ChangeSink,
        entity_ids: Iterable[str] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._store = store
        self._entity_ids = validate_entity_ids(entity_ids)
        self._batcher = ChangeBatcher(sink, clock, sleep)
        self._connected = False
        self._active: _Subscription | None = None
        self._conn: HAConnection | None = None

    @property
    def is_stale(self) -> bool:
        """True while not CONNECTED, and until the snapshot of the current connection is applied."""
        active = self._active
        return not (self._connected and active is not None and active.snapshot_applied)

    def on_state(self, state: ConnState) -> None:
        """Supervisor state callback."""
        self._connected = state is ConnState.CONNECTED

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor on_connected: subscribe, then hold until the connection closes."""
        self._conn = conn
        try:
            sub = await self._subscribe(conn)
            if self._active is not sub:
                # set_entity_ids replaced this subscription while the command was in flight.
                await self._drop(conn, sub)
            await conn.wait_closed()
        finally:
            # Subscription ids belong to the socket; the next connection starts afresh.
            if self._active is not None:
                self._active.sub_id = None
            self._active = None
            self._conn = None
            self._connected = False

    async def _subscribe(self, conn: HAConnection) -> _Subscription:
        sub = _Subscription()
        self._active = sub
        fields: dict[str, Any] = {}
        if self._entity_ids:
            fields["entity_ids"] = list(self._entity_ids)
        else:
            log.info("subscribing to every entity: no entity_ids filter is configured")

        def on_event(event: Any) -> None:
            if self._active is sub:
                self._handle(sub, event)

        sub.sub_id = await conn.subscribe("subscribe_entities", on_event, **fields)
        return sub

    @staticmethod
    async def _drop(conn: HAConnection, sub: _Subscription) -> None:
        sub_id, sub.sub_id = sub.sub_id, None
        if sub_id is None:
            return
        try:
            await conn.unsubscribe(sub_id)
        except HAConnectionError as exc:
            log.warning("unsubscribe failed: %s", type(exc).__name__)

    async def set_entity_ids(self, entity_ids: Iterable[str] | None) -> None:
        """Replace the subscribed ids. Raises ValueError for a bad id before changing anything.

        An empty or None set raises SubscriptionError before anything changes or is sent: an empty
        filter would subscribe to every entity. Only the constructor means "all" by None.

        While connected: subscribe with the new ids first, so its snapshot goes to
        `EntityStore.replace()`, then unsubscribe the old id. Events of the old stream are
        ignored from the moment the new subscription is registered.
        """
        ids = validate_entity_ids(entity_ids)
        if not ids:
            raise SubscriptionError("the entity set is empty; refusing to subscribe to all")
        self._entity_ids = ids
        conn, old = self._conn, self._active
        if conn is None or old is None or not self._connected:
            return
        try:
            await self._subscribe(conn)
        except HAConnectionError:
            # The new subscribe failed; the old one is still live and keeps feeding the store.
            self._active = old
            raise
        await self._drop(conn, old)

    def _handle(self, sub: _Subscription, event: Any) -> None:
        if not sub.snapshot_applied:
            snapshot = event.get("a") if isinstance(event, Mapping) else None
            if not isinstance(snapshot, Mapping):
                # Warn once per connection so a misbehaving server cannot flood the log.
                level = logging.DEBUG if sub.warned else logging.WARNING
                log.log(level, "first subscribe_entities event has no snapshot; ignored")
                sub.warned = True
                return
            sub.snapshot_applied = True
            self._batcher.add(self._store.replace(snapshot))
        else:
            self._batcher.add(self._store.apply(event))

    async def close(self) -> None:
        """Deliver pending changes and stop the batch timer."""
        await self._batcher.aclose()
