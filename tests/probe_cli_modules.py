"""Run every non-panel command in a fresh interpreter and print the Qt modules it loaded."""

import io
import sys
from contextlib import redirect_stderr, redirect_stdout

from hapanel.cli import main

COMMANDS = (
    ["digest", "light.a", "on", "2026-01-01T00:00:00Z"],
    ["coverage", "--report", "no-such-report.json"],
    ["import", "--root", "no-such-root", "--dashboard", "d.yaml"],
    ["shadow", "--config", "no-such-config.toml", "--once"],
)

for argv in COMMANDS:
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        main(argv)
loaded = sorted(
    name
    for name in sys.modules
    if name.split(".")[0] in {"PySide6", "shiboken6", "gi"} or name == "hapanel.ui"
    or name.startswith("hapanel.ui.")
)
print("LOADED", loaded)
