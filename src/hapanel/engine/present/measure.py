"""The send gate for measured card heights (GUI-DESIGN.md 6.3, E21; pure, no Qt).

The GUI measures a card's `implicitHeight` for a width and may report it. `HeightGate` decides
whether a measurement is worth sending: a path goes out only when its width changed by more than
`WIDTH_EPSILON` or its height by `MEASURE_EPSILON` or more since the last one sent for that path.
The same two constants decide in the presenter whether a report is news, so a loop that has
settled sends nothing. The gate holds at most `max_paths` entries and clears itself when full
(a cleared path is sent again once, which the presenter ignores when nothing changed).
"""

MEASURE_EPSILON = 1.0  # a height closer than this to the last one is not a change
WIDTH_EPSILON = 0.5  # a measurement counts for a card at this width or within this much of it


class HeightGate:
    def __init__(self, max_paths: int) -> None:
        if max_paths < 1:
            raise ValueError("max_paths must be at least 1")
        self._max = max_paths
        self._sent: dict[str, tuple[float, float]] = {}  # path -> (width, height) last sent

    def __len__(self) -> int:
        return len(self._sent)

    def should_send(self, path: str, width: float, height: float) -> bool:
        """True, and remember it, when this measurement differs from the last one sent."""
        last = self._sent.get(path)
        if (
            last is not None
            and abs(last[0] - width) <= WIDTH_EPSILON
            and abs(last[1] - height) < MEASURE_EPSILON
        ):
            return False
        if last is None and len(self._sent) >= self._max:
            self._sent.clear()
        self._sent[path] = (width, height)
        return True

    def reset(self) -> None:
        """Forget everything sent (after a rebuild of the tree)."""
        self._sent.clear()
