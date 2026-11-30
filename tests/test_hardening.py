#!/usr/bin/env python3
"""Regression tests for the 0.1.6 audit (docs/audit-v0.1.6.md) - no Bluetooth,
no bleak. Every test here failed against 0.1.5 before the fix it guards; the
audit report lists which finding each one belongs to.

Run:  python3 -m unittest discover -s tests -v
"""

import asyncio
import importlib.util
import math
import os
import pathlib
import re
import tempfile
import time as real_time
import types
import unittest
from unittest import mock

SCRIPT = pathlib.Path(os.environ.get("ATMOTUBE_SCRIPT")
                      or pathlib.Path(__file__).resolve().parent.parent / "atmotube.py")
spec = importlib.util.spec_from_file_location("atmotube_hardening", SCRIPT)
atmo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atmo)
atmo.log.disabled = True
atmo.METRICS_FILE = "/nonexistent/atmotube.prom"
atmo.NOTIFY_CMD = "/nonexistent/notify-stub"

# Real captures, the same as in test_atmotube.py (ha-atmo, MIT).
BASE_1 = bytes.fromhex("00002DEB12FE0001418B4157")      # VOC 0, 18 %, status 0x41 (voc_ready)
PM_1 = bytes.fromhex("00010001000274051E")              # PM1 1, PM2.5 1, PM10 2
ADDR = "AA:BB:CC:DD:EE:FF"


class BleakError(Exception):
    pass


class BleakDBusError(BleakError):
    """Same shape as bleak.exc.BleakDBusError: dbus_error plus the body."""

    def __init__(self, dbus_error, error_body=()):
        self.dbus_error = dbus_error
        super().__init__(f"[{dbus_error}] {' '.join(error_body)}".strip())


IN_PROGRESS = ("org.bluez.Error.InProgress", ["Operation already in progress"])


class Exited(BaseException):
    pass


def scanner_from(outcomes, counter=None):
    """A scanner whose n-th start raises outcomes[n], or delivers PM_1 if None."""
    it = iter(outcomes)

    class Scanner:
        def __init__(self, detection_callback, bluez=None):
            self.cb = detection_callback

        async def __aenter__(self):
            if counter is not None:
                counter.append(1)
            outcome = next(it, None)
            if outcome is not None:
                raise outcome
            self.cb(types.SimpleNamespace(address=ADDR, name="ATMOTUBE"),
                    types.SimpleNamespace(local_name="ATMOTUBE", service_uuids=[],
                                          manufacturer_data={0xFFFF: PM_1}, rssi=-58))
            return self

        async def __aexit__(self, *a):
            return False
    return Scanner


class NoClient:
    def __init__(self, target, timeout=None):
        pass

    async def __aenter__(self):
        raise OSError("no GATT in this test")

    async def __aexit__(self, *a):
        return False


class Saved(unittest.TestCase):
    NAMES = ("METRICS_FILE", "LISTEN", "PAUSE", "GATT_AFTER", "GATT_INTERVAL", "NOTIFY_CMD",
             "_EXIT", "INPROGRESS_EXIT_AFTER", "time", "HANG_GRACE", "QUIET_HOURS", "_wait")

    def setUp(self):
        self._saved = {n: getattr(atmo, n) for n in self.NAMES if hasattr(atmo, n)}
        self.tmp = tempfile.TemporaryDirectory()
        atmo.METRICS_FILE = os.path.join(self.tmp.name, "atmotube.prom")
        atmo.LISTEN, atmo.GATT_AFTER, atmo.GATT_INTERVAL, atmo.NOTIFY_CMD = 0, 10 ** 6, 0, ""
        atmo.QUIET_HOURS = ""
        self.exit_codes = []

        def fake_exit(code):
            self.exit_codes.append(code)
            raise Exited(code)
        atmo._EXIT = fake_exit

    def tearDown(self):
        for n, v in self._saved.items():
            setattr(atmo, n, v)
        self.tmp.cleanup()

    def file(self):
        with open(atmo.METRICS_FILE, encoding="utf-8") as f:
            return f.read()


# ── Operations finding 30.11.2026: InProgress after an aborted scan ──────────
async def no_wait(stop, seconds):
    await asyncio.sleep(0)


class InProgress(Saved):
    def setUp(self):
        super().setUp()
        atmo._wait = no_wait            # the minute between attempts, skipped
    def test_repeated_in_progress_ends_the_process(self):
        # As in the journal: the scan times out once, then every start is refused.
        atmo.PAUSE, atmo.INPROGRESS_EXIT_AFTER = 0, 3
        outcomes = [TimeoutError("Bluetooth scan timed out after 65 s")] + \
                   [BleakDBusError(*IN_PROGRESS) for _ in range(20)]
        with self.assertRaises(Exited):
            asyncio.run(atmo.run(scanner_from(outcomes), NoClient, rounds=20))
        self.assertEqual(self.exit_codes, [1])
        # It wrote its metrics before going: the failures are counted.
        self.assertIn('atmotube_scan_failures_total{reason="in_progress"} 3\n', self.file())
        self.assertIn('atmotube_scan_failures_total{reason="timeout"} 1\n', self.file())

    def test_a_good_scan_resets_the_count(self):
        atmo.PAUSE, atmo.INPROGRESS_EXIT_AFTER = 0, 3
        e = lambda: BleakDBusError(*IN_PROGRESS)  # noqa: E731
        outcomes = [e(), e(), None, e(), e(), None, e(), e()]
        asyncio.run(atmo.run(scanner_from(outcomes), NoClient, rounds=8))
        self.assertEqual(self.exit_codes, [])

    def test_other_bluetooth_errors_never_end_the_process(self):
        # "No Bluetooth, no crash" stays: only InProgress means this process blocks itself.
        atmo.PAUSE, atmo.INPROGRESS_EXIT_AFTER = 0, 3
        outcomes = [BleakDBusError("org.bluez.Error.NotReady", ["Resource Not Ready"])
                    for _ in range(6)]
        asyncio.run(atmo.run(scanner_from(outcomes), NoClient, rounds=6))
        self.assertEqual(self.exit_codes, [])
        self.assertIn("atmotube_bluetooth_up 0\n", self.file())

    def test_recognised_like_bleak_raises_it(self):
        self.assertTrue(atmo.is_in_progress(BleakDBusError(*IN_PROGRESS)))
        self.assertFalse(atmo.is_in_progress(BleakDBusError("org.bluez.Error.Failed", ["x"])))
        self.assertFalse(atmo.is_in_progress(OSError("org.bluez.Error.InProgress")))  # not bleak's


# ── P1: freshness and missing series ─────────────────────────────────────────
class Freshness(unittest.TestCase):
    def test_start_and_max_ages_are_exported(self):
        # What the rules need to tell "no PM yet since start" and "PM too old"
        # apart, with the PM cycle the user configured.
        text = atmo.metrics_text(atmo.State(1000.0), 1500.0)
        self.assertIn("atmotube_start_time_seconds 1000\n", text)
        self.assertIn('atmotube_max_age_seconds{kind="pm"} %d\n' % atmo.MAX_AGE_PM, text)
        self.assertIn('atmotube_max_age_seconds{kind="base"} %d\n' % atmo.MAX_AGE_BASE, text)

    def test_pm_timestamp_stays_when_only_base_values_arrive(self):
        s = atmo.State(1000.0)
        atmo.on_advertisement(s, ADDR, "ATMOTUBE", [], {0xFFFF: BASE_1 + PM_1}, -60, 1000.0)
        atmo.on_advertisement(s, ADDR, "ATMOTUBE", [], {0xFFFF: BASE_1}, -60, 4000.0)
        text = atmo.metrics_text(s, 4000.0)
        self.assertIn("atmotube_last_reading_timestamp_seconds 4000\n", text)
        self.assertIn("atmotube_last_pm_reading_timestamp_seconds 1000\n", text)
        self.assertNotIn("atmotube_pm_ugm3", text)


# ── P1: threshold, alarm and delivery kept apart ─────────────────────────────
def pm25_alert():
    return next(a for a in atmo.build_alerts() if a.kind == "pm25")


def feed(s, alerts, value, times, send):
    for t in times:
        s.set("pm25", value, t, "advertisement")
        atmo.process_alerts(s, alerts, t, hour=12, send=send)


class Delivery(unittest.TestCase):
    def test_failed_delivery_does_not_change_the_alarm_state(self):
        s, alerts = atmo.State(0.0), [pm25_alert()]
        feed(s, alerts, 40.0, range(0, 901, 30), send=lambda t, x: False)
        text = atmo.metrics_text(s, 900.0, alerts)
        self.assertIn('atmotube_alert_active{kind="pm25"} 1\n', text)        # the air is bad
        self.assertIn('atmotube_alert_announced{kind="pm25"} 0\n', text)     # nobody was told
        self.assertIn('atmotube_alert_notification_pending{kind="pm25"} 1\n', text)
        self.assertIn('atmotube_threshold_exceeded{kind="pm25"} 1\n', text)
        self.assertIn('atmotube_notifications_total{kind="pm25",result="error"} 1\n', text)
        self.assertIn('atmotube_notifications_total{kind="pm25",result="ok"} 0\n', text)

    def test_successful_delivery_is_counted(self):
        s, alerts = atmo.State(0.0), [pm25_alert()]
        feed(s, alerts, 40.0, range(0, 601, 30), send=lambda t, x: True)
        text = atmo.metrics_text(s, 600.0, alerts)
        self.assertIn('atmotube_notifications_total{kind="pm25",result="ok"} 1\n', text)
        self.assertIn('atmotube_alert_notification_pending{kind="pm25"} 0\n', text)

    def test_quiet_hours_switch_the_state_but_not_the_message(self):
        s, alerts = atmo.State(0.0), [pm25_alert()]
        sent = []
        for t in range(0, 901, 30):
            s.set("pm25", 40.0, t, "advertisement")
            atmo.process_alerts(s, alerts, t, hour=3, send=lambda a, b: sent.append(a) or True)
        self.assertEqual(sent, [])
        self.assertTrue(alerts[0].state)
        self.assertIn('atmotube_alert_active{kind="pm25"} 1\n', atmo.metrics_text(s, 900.0, alerts))

    def test_an_alarm_that_ended_at_night_sends_nothing_in_the_morning(self):
        s, alerts = atmo.State(0.0), [pm25_alert()]
        sent = []
        send = lambda a, b: sent.append(a) or True  # noqa: E731
        for t in range(0, 901, 30):
            s.set("pm25", 40.0, t, "advertisement")
            atmo.process_alerts(s, alerts, t, hour=3, send=send)
        for t in range(930, 1800, 30):
            s.set("pm25", 5.0, t, "advertisement")
            atmo.process_alerts(s, alerts, t, hour=3, send=send)
        atmo.process_alerts(s, alerts, 1800, hour=8, send=send)
        self.assertEqual(sent, [])
        self.assertFalse(alerts[0].state)


# ── P2: a single reading that then goes stale ────────────────────────────────
class SingleReading(unittest.TestCase):
    def test_one_reading_held_for_its_maximum_age_does_not_fire(self):
        # PM may stay "fresh" for 30 minutes. 0.1.5 counted those 30 minutes
        # as 10 minutes of bad air and alerted on ONE measurement.
        s, alerts = atmo.State(0.0), [pm25_alert()]
        s.set("pm25", 40.0, 0.0, "advertisement")
        for t in range(0, 1201, 30):
            atmo.process_alerts(s, alerts, float(t), hour=12, send=lambda a, b: True)
        self.assertFalse(alerts[0].active)          # 0.1.5: True after 600 s
        self.assertFalse(alerts[0].state)

    def test_two_readings_ten_minutes_apart_do_fire(self):
        # The periodic PM sensor: one reading, the next one 15 minutes later.
        s, alerts = atmo.State(0.0), [pm25_alert()]
        s.set("pm25", 40.0, 0.0, "advertisement")
        for t in range(0, 900, 30):
            atmo.process_alerts(s, alerts, float(t), hour=12, send=lambda a, b: True)
        self.assertFalse(alerts[0].state)
        s.set("pm25", 40.0, 900.0, "advertisement")
        atmo.process_alerts(s, alerts, 900.0, hour=12, send=lambda a, b: True)
        self.assertTrue(alerts[0].state)

    def test_one_low_battery_reading_does_not_fire(self):
        s = atmo.State(0.0)
        alerts = [a for a in atmo.build_alerts() if a.kind == "battery"]
        s.set("battery", 10, 0.0, "advertisement")
        s.set("status", 0x41, 0.0, "advertisement")
        for t in range(0, 601, 30):
            atmo.process_alerts(s, alerts, float(t), hour=12, send=lambda a, b: True)
        self.assertFalse(alerts[0].active)          # 0.1.5: True after 300 s


# ── P2: VOC warm-up and the unvalidated VOC GATT format ──────────────────────
class Voc(Saved):
    def test_no_air_quality_score_while_voc_warms_up(self):
        s = atmo.State(1000.0)
        s.set("voc_ppb", 5000, 1000.0, "advertisement")
        s.set("status", 0x01, 1000.0, "advertisement")       # bit 6 missing: warming up
        for f in ("pm1", "pm25", "pm10"):
            s.set(f, 1.0, 1000.0, "advertisement")
        self.assertNotIn("atmotube_air_quality_score", atmo.metrics_text(s, 1000.0))
        s.set("status", 0x41, 1000.0, "advertisement")
        self.assertIn("atmotube_air_quality_score ", atmo.metrics_text(s, 1000.0))

    def test_voc_from_gatt_is_marked_unvalidated(self):
        atmo.PAUSE, atmo.GATT_AFTER = 0, -1
        answers = {atmo.CHAR_VOC: (350).to_bytes(2, "little") + b"\0\0",
                   atmo.CHAR_STATUS: bytes([0x41, 90])}

        class Client:
            def __init__(self, target, timeout=None):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def read_gatt_char(self, ch):
                if ch not in answers:
                    raise OSError("not readable")
                return bytearray(answers[ch])
        asyncio.run(atmo.run(scanner_from([None]), Client, rounds=1))
        self.assertIn("atmotube_voc_ppb 350\n", self.file())
        self.assertIn("atmotube_voc_gatt_unvalidated 1\n", self.file())

    def test_voc_from_advertisement_is_not_marked(self):
        s = atmo.State(1000.0)
        atmo.on_advertisement(s, ADDR, "ATMOTUBE", [], {0xFFFF: BASE_1}, -60, 1000.0)
        self.assertIn("atmotube_voc_gatt_unvalidated 0\n", atmo.metrics_text(s, 1000.0))


# ── P2: configuration values ─────────────────────────────────────────────────
class Config(unittest.TestCase):
    def number(self, raw, default=20):
        with mock.patch.dict(os.environ, {"ATMOTUBE_TEST": raw}):
            return atmo._number("ATMOTUBE_TEST", default)

    def test_nan_infinity_and_negative_fall_back_to_the_default(self):
        for raw in ("nan", "NaN", "inf", "-inf", "Infinity", "-5", "1e400"):
            v = self.number(raw)
            self.assertEqual(v, 20, raw)
            self.assertTrue(math.isfinite(v))

    def test_valid_numbers_still_pass(self):
        self.assertEqual(self.number("12.5"), 12.5)
        self.assertEqual(self.number("0"), 0)

    def test_contradicting_thresholds_fall_back_to_the_defaults(self):
        env = {"ATMOTUBE_X_HIGH": "10", "ATMOTUBE_X_OK": "20"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(atmo._thresholds("ATMOTUBE_X_HIGH", "ATMOTUBE_X_OK", 25, 15, 1000),
                             (25, 15))
        # Battery the other way round: LOW above OK contradicts.
        env = {"ATMOTUBE_X_HIGH": "40", "ATMOTUBE_X_OK": "30"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(atmo._thresholds("ATMOTUBE_X_HIGH", "ATMOTUBE_X_OK", 15, 30, 100,
                                              downward=True), (15, 30))
        env = {"ATMOTUBE_X_HIGH": "30", "ATMOTUBE_X_OK": "20"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(atmo._thresholds("ATMOTUBE_X_HIGH", "ATMOTUBE_X_OK", 25, 15, 1000),
                             (30, 20))

    def test_humidity_above_100_percent_is_a_typo(self):
        env = {"ATMOTUBE_X_HIGH": "650", "ATMOTUBE_X_OK": "60"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(atmo._thresholds("ATMOTUBE_X_HIGH", "ATMOTUBE_X_OK", 65, 60, 100),
                             (65, 60))

    def test_quiet_hours_outside_the_day_are_none(self):
        self.assertFalse(atmo.in_quiet_hours("25-3", 2))
        self.assertFalse(atmo.in_quiet_hours("22--7", 23))
        self.assertTrue(atmo.in_quiet_hours("22-7", 23))

    def test_hard_deadline_never_shorter_than_a_healthy_round(self):
        calls = []
        fake = types.SimpleNamespace(dump_traceback_later=lambda s, **kw: calls.append(s))
        with mock.patch.object(atmo, "faulthandler", fake), \
                mock.patch.object(atmo, "HARD_DEADLINE", 30):
            atmo._arm_deadline()
        self.assertEqual(calls, [atmo.round_seconds()])
        self.assertGreater(calls[0], 30)


# ── P2: intervals on the monotonic clock ─────────────────────────────────────
class Clock(Saved):
    def test_wall_clock_set_back_does_not_block_gatt(self):
        # NTP corrects the clock by an hour after a boot without RTC battery.
        # 0.1.5 measured "since the last GATT read" on the wall clock and read
        # nothing for an hour.
        rounds = []
        reads = []
        start = 2_000_000_000.0

        def wall():
            return start - (3600 if len(rounds) > 1 else 0)
        atmo.time = types.SimpleNamespace(time=wall, monotonic=real_time.monotonic,
                                          localtime=real_time.localtime)
        atmo.PAUSE, atmo.GATT_AFTER, atmo.GATT_INTERVAL = 0, -1, 0.001

        class Client:
            def __init__(self, target, timeout=None):
                reads.append(1)

            async def __aenter__(self):
                await asyncio.sleep(0.002)
                return self

            async def __aexit__(self, *a):
                return False

            async def read_gatt_char(self, ch):
                return bytearray(b"\x41\x5a")
        asyncio.run(atmo.run(scanner_from([None, None, None], counter=rounds), Client, rounds=3))
        self.assertEqual(len(reads), 3)
        # Exported timestamps still follow the (corrected) wall clock.
        ts = int(re.search(r"^atmotube_last_run_timestamp_seconds (\d+)$", self.file(), re.M).group(1))
        self.assertLess(abs(ts - (start - 3600)), 5)


# ── P3: every setting documented in the example env file ────────────────────
class EnvExample(unittest.TestCase):
    def test_every_setting_is_in_the_example(self):
        # 0.1.5 shipped three hang-guard settings that only the README named.
        code = SCRIPT.read_text(encoding="utf-8")
        used = set(re.findall(r'"(ATMOTUBE_[A-Z0-9_]+)"', code))
        example = (pathlib.Path(__file__).resolve().parent.parent / "deploy" / "atmotube.env.example")
        listed = set(re.findall(r"^#?(ATMOTUBE_[A-Z0-9_]+)=", example.read_text(encoding="utf-8"), re.M))
        self.assertTrue(used, "no settings found - pattern outdated?")
        self.assertEqual(used - listed - {"ATMOTUBE_TEST"}, set())


if __name__ == "__main__":
    unittest.main(verbosity=1)
