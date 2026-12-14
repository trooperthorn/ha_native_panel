"""The engine: Home Assistant connection, entity store, importer and action gate.

This package owns every network connection and the Home Assistant token. It must
import no Qt and no GObject code, so that it runs headless in CI and can later be
split into its own process. A test enforces this (PLAN.md 3.1, 3.4).
"""
