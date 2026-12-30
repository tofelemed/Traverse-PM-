"""demo.

Synthetic plant data for development and demonstrations (plan sub-phase 1.4): a
deterministic simulator of the demo plant with the wireframe fault story, history
loaded through the history import, and a live replay that plays the OT gateway.

SYNTHETIC DATA: proves the software, not detection on real equipment (AC-04).

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.demo.generator import DEFAULT_SEED, PlantSimulator, batches_for_minute, default_anchor
from pmp.demo.history import demo_tags, export_history, load_history, write_history_files
from pmp.demo.live import ReplayStats, post_json, replay
from pmp.demo.model import DemoTag
from pmp.demo.testdata import (
    DataSetError,
    fetch_rig,
    load_loops,
    load_rig,
    publish_loops,
    write_events,
)
from pmp.demo.testdata import register as register_test_equipment

__all__ = [
    "DEFAULT_SEED",
    "DataSetError",
    "DemoTag",
    "PlantSimulator",
    "ReplayStats",
    "batches_for_minute",
    "default_anchor",
    "demo_tags",
    "export_history",
    "fetch_rig",
    "load_history",
    "load_loops",
    "load_rig",
    "post_json",
    "publish_loops",
    "register_test_equipment",
    "replay",
    "write_events",
    "write_history_files",
]
