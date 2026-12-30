"""Settings need an IoTDB address; no unit test connects to it."""

from __future__ import annotations

import os

os.environ.setdefault("PMP_IOTDB_URL", "http://iotdb.invalid:18080")
