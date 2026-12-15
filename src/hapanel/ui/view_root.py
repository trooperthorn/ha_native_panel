"""ViewRoot: the CardProxy objects of the main view, kept by card path (GUI-DESIGN.md 1.4, 3.2).

A frame with a tree destroys every proxy and creates new ones from the tree and its views,
then applies any deltas the same frame carries;
a frame with deltas sets the changed fields of the proxies they name; a frame whose layer is
not FULL destroys every proxy (C30). Proxies are parented to the ViewRoot, which holds them, so
the Python side owns their whole life; QML never owns one. Destruction is `deleteLater`, so an
item still bound to a proxy is gone before the proxy is.
"""

import logging

from PySide6.QtCore import Property, QObject, Signal, Slot

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import UiFrame
from hapanel.ui.proxy import CardProxy

log = logging.getLogger(__name__)


class ViewRoot(QObject):
    rebuilt = Signal()
    cleared = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._proxies: dict[str, CardProxy] = {}
        self._parents: dict[str, str] = {}
        self._hash: str | None = None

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

    @Slot(object)
    def apply(self, frame: object) -> None:
        if not isinstance(frame, UiFrame):
            return
        if frame.layer.content is not Content.FULL:
            self.clear()
        elif frame.tree is not None:
            self._rebuild(frame)
        else:
            self._apply_deltas(frame)

    def _apply_deltas(self, frame: UiFrame) -> None:
        for delta in frame.cards:
            proxy = self._proxies.get(delta.path)
            if proxy is not None:
                proxy.apply(delta.changes)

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
            self._proxies[path] = CardProxy(view, self)
            self._parents[path] = parent
        # A tree frame can carry deltas newer than its views (held and merged frames).
        self._apply_deltas(frame)
        self._hash = frame.model_hash
        self.rebuilt.emit()
