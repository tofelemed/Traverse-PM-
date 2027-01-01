"""demo.

Synthetic plant data for development and demonstrations (plan sub-phase 1.4): a
deterministic simulator of the demo plant with the wireframe fault story, history
loaded through the history import, and a live replay that plays the OT gateway.

SYNTHETIC DATA: proves the software, not detection on real equipment (AC-04).

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.demo.events import write_events
from pmp.demo.generator import DEFAULT_SEED, PlantSimulator, batches_for_minute, default_anchor
from pmp.demo.history import demo_tags, export_history, load_history, write_history_files
from pmp.demo.live import ReplayStats, post_json, replay
from pmp.demo.machines import FLEET, blind_fleet, monitored_fleet
from pmp.demo.model import DemoTag
from pmp.demo.testdata import (
    DataSetError,
    draft_machine_models,
    draft_valve_models,
    fetch_rig,
    load_loop_results,
    load_loops,
    load_machines,
    load_rig,
    load_valves,
    publish_loops,
    publish_machines,
    register_machines,
    register_valves,
    valve_messages,
)
from pmp.demo.testdata import register as register_test_equipment
from pmp.demo.valves import VALVES, blind_valves

__all__ = [
    "DEFAULT_SEED",
    "FLEET",
    "VALVES",
    "DataSetError",
    "DemoTag",
    "PlantSimulator",
    "ReplayStats",
    "batches_for_minute",
    "blind_fleet",
    "blind_valves",
    "default_anchor",
    "demo_tags",
    "draft_machine_models",
    "draft_valve_models",
    "export_history",
    "fetch_rig",
    "load_history",
    "load_loop_results",
    "load_loops",
    "load_machines",
    "load_rig",
    "load_valves",
    "monitored_fleet",
    "post_json",
    "publish_loops",
    "publish_machines",
    "register_machines",
    "register_test_equipment",
    "register_valves",
    "replay",
    "valve_messages",
    "write_events",
    "write_history_files",
]
