#!/usr/bin/env python3
"""The exporter against the REAL bleak - its API and its exceptions, no radio.

The other tests replace bleak with stubs that copy what bleak does. A stub
can drift from bleak; this file checks the copy against the original. Skipped
when bleak is not installed (CI installs it in one job). It never starts a
scan or a connection: on a machine with a working adapter that would touch the
radio, and on one without it would only test the machine.
"""

import importlib.util
import inspect
import os
import pathlib
import unittest

try:
    import bleak
    from bleak import exc as bleak_exc
except ImportError:                                  # pragma: no cover
    bleak = None

SCRIPT = pathlib.Path(os.environ.get("ATMOTUBE_SCRIPT")
                      or pathlib.Path(__file__).resolve().parent.parent / "atmotube.py")
spec = importlib.util.spec_from_file_location("atmotube_real_bleak", SCRIPT)
atmo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atmo)
atmo.log.disabled = True


@unittest.skipIf(bleak is None, "bleak not installed")
class RealBleak(unittest.TestCase):
    def test_scanner_takes_what_the_exporter_passes(self):
        params = inspect.signature(bleak.BleakScanner.__init__).parameters
        self.assertIn("detection_callback", params)
        self.assertIn("bluez", params)               # _SCAN_FILTER goes in here

    def test_client_takes_a_timeout(self):
        self.assertIn("timeout", inspect.signature(bleak.BleakClient.__init__).parameters)

    def test_in_progress_as_bleak_raises_it(self):
        e = bleak_exc.BleakDBusError("org.bluez.Error.InProgress", ["Operation already in progress"])
        # The exact text from the journal of 30.11.2026:
        self.assertEqual(str(e), "[org.bluez.Error.InProgress] Operation already in progress")
        self.assertTrue(atmo.is_in_progress(e))
        self.assertEqual(atmo.scan_failure_reason(e), "in_progress")
        self.assertEqual(atmo.gatt_error_reason(e), "bluez")

    def test_other_dbus_errors_are_not_in_progress(self):
        e = bleak_exc.BleakDBusError("org.bluez.Error.NotReady", ["Resource Not Ready"])
        self.assertFalse(atmo.is_in_progress(e))
        self.assertEqual(atmo.scan_failure_reason(e), "other")

    def test_device_not_found_both_flavours(self):
        self.assertEqual(atmo.gatt_error_reason(bleak_exc.BleakDeviceNotFoundError("AA:BB")),
                         "device_not_found")
        self.assertEqual(atmo.gatt_error_reason(
            bleak_exc.BleakError("device 'dev_AA_BB_CC_DD_EE_FF' not found")), "device_not_found")

    def test_advertisement_data_has_the_fields_the_exporter_reads(self):
        from bleak.backends.scanner import AdvertisementData
        fields = set(getattr(AdvertisementData, "_fields", ()))
        self.assertTrue({"local_name", "service_uuids", "manufacturer_data", "rssi"} <= fields, fields)


if __name__ == "__main__":
    unittest.main(verbosity=2)
