#!/usr/bin/env python3
"""Print a complete metrics file - every metric family the exporter can write -
for `promtool check metrics` (CI) and for a look at the format.

  python3 tests/sample_metrics.py | promtool check metrics

Built from the same real captures as the unit tests; no Bluetooth, no bleak.
"""

import importlib.util
import os
import pathlib
import sys

SCRIPT = pathlib.Path(os.environ.get("ATMOTUBE_SCRIPT")
                      or pathlib.Path(__file__).resolve().parent.parent / "atmotube.py")


def sample():
    spec = importlib.util.spec_from_file_location("atmotube_sample", SCRIPT)
    atmo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(atmo)
    atmo.log.disabled = True
    base = bytes.fromhex("00002DEB12FE0001418B4157")
    pm = bytes.fromhex("00010001000274051E")
    s = atmo.State(1_790_000_000.0)
    t = s.start + 60
    atmo.on_advertisement(s, "AA:BB:CC:DD:EE:FF", "ATMOTUBE", [], {0xFFFF: base + pm}, -61, t)
    s.gatt_reads = {"ok": 3, "error": 1}
    s.gatt_errors["timeout"] = 1
    s.gatt_seconds = {"ok": 5.2, "error": 45.0}
    s.gatt_seconds_total = {"ok": 15.6, "error": 45.0}
    s.scan_failures["timeout"] = 1
    alerts = atmo.build_alerts()
    for a in alerts:
        a.check(0, t, False)
    alerts[0].sent["ok"] = 2
    return atmo.metrics_text(s, t, alerts)


if __name__ == "__main__":
    sys.stdout.write(sample())
