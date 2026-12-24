"""ViewRoot: the CardProxy objects of the main view, kept by card path (GUI-DESIGN.md 1.4, 3.2).

A frame with a tree destroys every proxy and creates new ones from the tree and its views,
then applies the frame's subtrees and any deltas the same frame carries;
a frame with deltas sets the changed fields of the proxies they name; a frame whose layer is
not FULL destroys every proxy (C30). A `SubtreeUpdate` (M3.5 part 2, D42) destroys the proxies of
its `removed` paths and creates one per added view, with the parent from its tree, and emits
`subtreeChanged(root, removed, added)` once; the other proxies keep their identity. Proxies are
parented to the ViewRoot, which holds them, so the Python side owns their whole life; QML never
owns one. Destruction is `deleteLater`, so an
item still bound to a proxy is gone before the proxy is.
"""

import logging

from PySide6.QtCore import Property, QObject, Signal, Slot

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import UiFrame
from hapanel.ui.proxy import CardProxy

log = logging.getLogger(__name__)

STILL_TYPES = ("picture", "picture_glance", "radar", "tile", "media", "map")  # these show a still


class ViewRoot(QObject):
    rebuilt = Signal()
    cleared = Signal()
    subtreeChanged = Signal(str, list, list)  # noqa: N815  (root, removed paths, added paths)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._proxies: dict[str, CardProxy] = {}
        self._parents: dict[str, str] = {}
        self._hash: str | None = None
        self._ready: dict[int, int] = {}  # slot -> newest generation the provider was given

    @property
    def proxies(self) -> dict[str, CardProxy]:
        return dict(self._proxies)

    @property
    def model_hash(self) -> str | None:
        return self._hash

    def _get_paths(self) -> list[str]:
        return list(self._proxies)

    paths = Property(list, _get_paths, notify=rebuilt)

    @Slot(str, result=QObject)
    def proxy(self, path: str) -> CardProxy | None:
        return self._proxies.get(path)

    @Slot(str, result=str)
    def parentOf(self, path: str) -> str:  # noqa: N802
        return self._parents.get(path, "")

    @Slot(int, int)
    def set_still_ready(self, slot: int, generation: int) -> None:
        """The stills provider holds `image://stills/<slot>/<generation>`: tell the picture cards
        of that slot, and the other cards that show a still."""
        self._ready[slot] = max(generation, self._ready.get(slot, 0))
        for proxy in self._proxies.values():
            if proxy.cardType in STILL_TYPES and proxy.stillSlot == slot:
                proxy.set_still_generation(generation)

    def _show_photo(self, proxy: CardProxy) -> None:
        """A tile that comes (back) to a slot: its photo may be decoded already, and an uploaded
        image is not sent again for a long time. A tile's slot belongs to one photo, and a media
        player's card and a map card compare the generation; the slot of a camera card does
        neither, and its next picture is seconds away."""
        if proxy.cardType in ("tile", "media", "map"):
            proxy.set_still_generation(self._ready.get(proxy.stillSlot, 0))

    @Slot(object)
    def apply(self, frame: object) -> None:
        if not isinstance(frame, UiFrame):
            return
        if frame.layer.content is not Content.FULL:
            self.clear()
        elif frame.tree is not None:
            self._rebuild(frame)
        else:
            self._apply_subtrees(frame)
            self._apply_deltas(frame)

    def _apply_subtrees(self, frame: UiFrame, *, notify: bool = True) -> None:
        """Remove and add the proxies of each subtree, in order, and tell the view once each
        (not for a tree frame, which the view builds from scratch)."""
        for sub in frame.subtrees:
            gone = [path for path in sub.removed if path in self._proxies]
            for path in gone:
                self._proxies.pop(path).deleteLater()
                self._parents.pop(path, None)
            by_path = {view.path: view for view in sub.views}
            added: list[str] = []
            for path, parent in zip(sub.tree.paths, sub.tree.parents, strict=True):
                view = by_path.get(path)
                if view is None:
                    log.warning("subtree path has no view, no proxy created: %s", path)
                    continue
                self._proxies[path] = CardProxy(view, self, parent)
                self._parents[path] = parent
                self._show_photo(self._proxies[path])
                added.append(path)
            if notify:
                self.subtreeChanged.emit(sub.root, gone, added)

    def _apply_deltas(self, frame: UiFrame) -> None:
        for delta in frame.cards:
            proxy = self._proxies.get(delta.path)
            if proxy is not None and "stillSlot" in proxy.apply(delta.changes):
                self._show_photo(proxy)

    def clear(self) -> None:
        """Destroy every proxy. Does nothing, and emits nothing, when there are none."""
        if not self._proxies and self._hash is None:
            return
        self._destroy()
        self._hash = None
        self.cleared.emit()

    def _destroy(self) -> None:
        old = list(self._proxies.values())
        self._proxies = {}
        self._parents = {}
        self._ready = {}  # a tree numbers the slots again
        for proxy in old:
            proxy.deleteLater()

    def _rebuild(self, frame: UiFrame) -> None:
        tree = frame.tree
        if tree is None:
            return
        self._destroy()
        by_path = {view.path: view for view in frame.views}
        for path, parent in zip(tree.paths, tree.parents, strict=True):
            view = by_path.get(path)
            if view is None:
                log.warning("tree path has no view, no proxy created: %s", path)
                continue
            self._proxies[path] = CardProxy(view, self, parent)
            self._parents[path] = parent
        # A tree frame can carry subtrees and deltas newer than its views (held and merged frames).
        self._apply_subtrees(frame, notify=False)
        self._apply_deltas(frame)
        self._hash = frame.model_hash
        self.rebuilt.emit()
