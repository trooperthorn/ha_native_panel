"""The one surface above the main view: a hash pop-up, another view, or a pushed pop-up (M5).

A pop-up is shown by a second `Presenter` over a small dashboard of one view with one section, so
every card type, control and action works in it as it does on the main view. `popup_model` and
`view_model` make that dashboard. `PopupSurface` owns the presenter, hands its updates to the GUI
as `UiFrame`s of their own (at most one per `FRAME_INTERVAL`), and tells the GUI with `show` what
is open. A frame names no pop-up, so the GUI is told `None` before another one opens.

One surface is open at a time: opening another replaces it. While one is open the cards below it
take no gesture and their camera stills stop (PLAN.md 8.2). The runtime closes the surface when the
main view goes away (locked, limited, dark) and when the model changes. A surface with `seconds`
closes itself.

The slots of its picture cards start at `FIRST_SLOT`, apart from those of the main view, and move
up by `SLOT_STEP` with each surface so that a late image cannot land in the next one.
"""

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from hapanel.engine.importer.model import CardNode, Dashboard, PopupDef, Section, View
from hapanel.engine.layer import Content
from hapanel.engine.present.controls import is_climate_card, is_media_card
from hapanel.engine.present.frame import (
    FRAME_INTERVAL,
    ConnView,
    LayerView,
    StillDelta,
    UiFrame,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import content_keys, merge_structure, sub_button_configs

log = logging.getLogger(__name__)

FIRST_SLOT = 1000
SLOT_STEP = 100
LAST_SLOT = 100_000

POPUP, VIEW = "popup", "view"

_LAYER = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
_CONN = ConnView("connected", False, None)


@dataclass(frozen=True, slots=True)
class PopupView:
    """What the GUI draws around the cards. `kind` "view" fills the screen."""

    id: int
    title: str
    kind: str = POPUP
    dismissable: bool = True


@dataclass(frozen=True, slots=True)
class ClosePopup:
    """GUI to engine: the close key of surface `id`."""

    id: int


def _dashboard(view: View, model: Dashboard) -> Dashboard:
    return Dashboard(views=(view,), side_table=model.side_table)


def _one_section(
    name: str, path: str, cards: tuple[CardNode, ...], model: Dashboard
) -> Dashboard:
    section = Section(
        path=f"{path}.section", type="grid", column_span=1, row_span=1, visibility=(),
        disabled=False, cards=cards,
    )
    return _dashboard(View(
        path=name, node_path=path, type="sections", max_columns=1,
        dense_section_placement=False, theme=None, badges=(), header=None, sections=(section,),
    ), model)


def _full_width(card: CardNode) -> CardNode:
    """A pop-up stacks its cards, whatever columns a sections grid would give them. A thermostat,
    humidifier or media player is as tall as its face and controls need, not its grid rows."""
    options = dataclasses.replace(
        card.grid_options, columns="full", min_columns=None, max_columns=None
    )
    if is_climate_card(card) or is_media_card(card):
        options = dataclasses.replace(options, rows="auto")
    return dataclasses.replace(card, grid_options=options)


def camera_model(card: CardNode, model: Dashboard) -> Dashboard:
    """One camera card alone, at the full width of the pop-up and as tall as its picture. What
    hides the card on its own view does not hide it here."""
    card = _full_width(card)
    options = dataclasses.replace(card.grid_options, rows="auto")
    card = dataclasses.replace(card, grid_options=options, visibility=())
    return _one_section(card.path, card.path, (card,), model)


def popup_model(popup: PopupDef, model: Dashboard) -> Dashboard:
    """The pop-up's header, when it names an entity and has a state or sub-buttons to show, and
    its cards, one below the other. The title bar has the name, so the header has none."""
    cards = [_full_width(card) for card in popup.cards]
    header = popup.header.fields
    if header.get("entity") is not None and (
        content_keys(header, str(header["entity"]), card=True)
        or sub_button_configs(header.get("sub_button"))
        or header.get("button_type") == "slider"
    ):
        fields = {**header, "card_type": "button", "show_name": False}
        cards.insert(0, _full_width(dataclasses.replace(popup.header, fields=fields)))
    return _one_section(popup.hash, popup.path, tuple(cards), model)


def view_model(view: View, model: Dashboard) -> Dashboard:
    return _dashboard(view, model)


NewPresenter = Callable[[Callable[[PresenterUpdate], None], int], Presenter]


class PopupSurface:
    """Loop-thread only."""

    def __init__(
        self,
        *,
        show: Callable[[PopupView | None], None],
        on_frame: Callable[[UiFrame], None],
        new_presenter: NewPresenter,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self._show = show
        self._on_frame = on_frame
        self._new_presenter = new_presenter
        self._clock = clock
        self._sleep = sleep
        self._last_id = 0
        self._seq = 0
        self._view: PopupView | None = None
        self._presenter: Presenter | None = None
        self._model: Dashboard | None = None
        self._outbox: PresenterUpdate | None = None
        self._stills: dict[int, StillDelta] = {}
        self._pump: asyncio.Future[None] | None = None
        self._expiry: asyncio.Future[None] | None = None
        self.window: tuple[float, float] | None = None  # the logical scroll window
        self.then: Callable[[], object] | None = None  # runs after `leave`, not after `close`
        self.tag = ""
        self.key = ""  # what is open: a hash, a view path or a pushed pop-up's own key

    @property
    def view(self) -> PopupView | None:
        return self._view

    @property
    def model(self) -> Dashboard | None:
        return self._model

    @property
    def presenter(self) -> Presenter | None:
        return self._presenter

    def open(
        self,
        model: Dashboard,
        key: str,
        title: str,
        *,
        kind: str = POPUP,
        dismissable: bool = True,
        seconds: float | None = None,
        tag: str = "",
        then: Callable[[], object] | None = None,
    ) -> bool:
        """Show `model`; False, with nothing open, when it cannot be presented. `then` runs after
        `leave`: the close key, the time limit or a pushed close."""
        self.close()
        self._last_id += 1
        slot = FIRST_SLOT + (self._last_id * SLOT_STEP) % (LAST_SLOT - FIRST_SLOT)
        try:
            presenter = self._new_presenter(self._on_present, slot)
            presenter.on_model(model, f"popup-{self._last_id}")
        except Exception as error:
            self._outbox = None
            log.error("a pop-up was not shown: the presenter raised %s", type(error).__name__)
            return False
        self._presenter, self._model = presenter, model
        self.key, self.tag, self.then = key, tag, then
        self._view = PopupView(self._last_id, title, kind, dismissable)
        self._show(self._view)
        self._send()
        if seconds is not None:
            self._expiry = asyncio.ensure_future(self._expire(self._last_id, seconds))
        return True

    def close(self) -> None:
        for task in (self._pump, self._expiry):
            if task is not None:
                task.cancel()
        self._pump = self._expiry = None
        self._presenter = self._model = self._outbox = self.window = None
        self._stills = {}
        self.key = self.tag = ""
        self.then = None
        if self._view is not None:
            self._view = None
            self._show(None)

    def leave(self) -> None:
        then = self.then
        self.close()
        if then is not None:
            then()

    def on_close(self, message: ClosePopup) -> None:
        """The close key: nothing for another surface, or for one that may not be dismissed."""
        view = self._view
        if view is not None and view.id == message.id and view.dismissable:
            self.leave()

    def feed(self, change: Callable[[Presenter], object]) -> None:
        """Give the presenter new data. A presenter that raises closes the surface."""
        if self._presenter is None:
            return
        try:
            change(self._presenter)
        except Exception as error:
            log.error("a pop-up was closed: the presenter raised %s", type(error).__name__)
            self.close()

    def refresh(self) -> None:
        """Present the same model again, after a reconnect: only what differs is sent."""
        model = self._model
        if model is not None:
            self.feed(lambda presenter: presenter.on_model(model, f"popup-{self._last_id}"))

    def relayout(self) -> None:
        """Place the cards again with the next frame, once for all sizes until then."""
        self._schedule()

    def on_still(
        self, slot: int, generation: int, data: bytes | None, age: float, upload: bool = False
    ) -> None:
        self.feed(lambda presenter: presenter.set_still(slot, generation, age))
        if self._presenter is not None and data is not None:
            self._stills[slot] = StillDelta(slot, generation, data, age, upload)
            self._schedule()

    async def _expire(self, surface_id: int, seconds: float) -> None:
        await self._sleep(seconds)
        if self._view is not None and self._view.id == surface_id:
            self._expiry = None  # this task: closing must not cancel it
            self.leave()

    def _on_present(self, update: PresenterUpdate) -> None:
        held = self._outbox
        if update.tree is not None or held is None:
            self._outbox = update
        else:
            deltas, subtrees = merge_structure(
                held.deltas, held.subtrees, update.deltas, update.subtrees
            )
            self._outbox = PresenterUpdate(
                update.model_hash, held.tree, held.views, deltas, subtrees
            )
        if self._view is not None:
            self._schedule()

    def _schedule(self) -> None:
        if self._pump is None:
            self._pump = asyncio.ensure_future(self._flush())

    async def _flush(self) -> None:
        await self._sleep(FRAME_INTERVAL)
        self.feed(lambda presenter: presenter.relayout())
        self._pump = None
        self._send()

    def _send(self) -> None:
        update, self._outbox = self._outbox, None
        stills, self._stills = tuple(s for _, s in sorted(self._stills.items())), {}
        if self._presenter is None or (update is None and not stills):
            return
        self._seq += 1
        self._on_frame(UiFrame(
            seq=self._seq, received_at=self._clock(), layer=_LAYER, conn=_CONN,
            model_hash=None if update is None else update.model_hash,
            tree=None if update is None else update.tree,
            cards=() if update is None else update.deltas,
            stills=stills,
            views=() if update is None else update.views,
            subtrees=() if update is None else update.subtrees,
        ))
