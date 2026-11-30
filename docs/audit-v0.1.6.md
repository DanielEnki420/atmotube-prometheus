# Audit re-check, 0.1.5 → 0.1.6

An independent technical re-check of the audit findings for
`atmotube-prometheus`, plus one finding from operation. Base: commit `9a3e511`
(0.1.5). Result: branch `audit/v0.1.6-hardening`, version 0.1.6.

Line numbers: **old** = `atmotube.py` at `9a3e511`, **new** = `atmotube.py` on
this branch. "Red against 0.1.5" means the test was run with
`ATMOTUBE_SCRIPT=<0.1.5 copy>` (or, for rules, against the 0.1.5 rules file)
and failed.

## Summary

| # | Finding | Verdict | Fix | Regression test |
|---|---|---|---|---|
| B1 | BlueZ `InProgress` loop after an aborted scan (30.11.2026) | **confirmed** | exit after 3 in a row | `InProgress.test_repeated_in_progress_ends_the_process` |
| P1.1 | Missing series not detected (`absent`, target `up`) | **confirmed** | 2 rules | promtool cases *MetricsMissing*, *ScrapeTargetDown* |
| P1.2 | No PM freshness of its own; no PM cycle | **confirmed** | rule + 2 metrics | promtool cases *NoPMReadings* (3), `Freshness.*` |
| P1.3 | Threshold, alert state and delivery mixed up | **confirmed** | `Alert.state` / `.active` / `.exceeded` | `Delivery.test_failed_delivery_does_not_change_the_alarm_state` |
| P1.4 | No metrics for delivered / failed notifications | **confirmed** | `atmotube_notifications_total` + rule | `Delivery.*`, promtool case *NotificationsFailing* |
| P2.1 | One single, then stale reading can fire | **confirmed** (PM2.5, battery) | durations between readings | `SingleReading.*` |
| P2.2 | AQS ignores VOC warm-up | **confirmed** | score left out | `Voc.test_no_air_quality_score_while_voc_warms_up` |
| P2.3 | VOC GATT format not marked as unvalidated | **partly confirmed** (documented, invisible at runtime) | metric + log line | `Voc.test_voc_from_gatt_is_marked_unvalidated` |
| P2.4 | Numeric config not validated | **confirmed** (NaN, inf, negative, contradicting pairs) | `_number`, `_thresholds` | `Config.*` |
| P2.5 | Wall clock for internal intervals | **confirmed** | monotonic clock | `Clock.test_wall_clock_set_back_does_not_block_gatt` |
| P3.1 | Regression test per finding | done | — | 24 Python tests, 15 promtool checks |
| P3.2 | `promtool check metrics` | **no defect** (0.1.5 output was already clean); step was missing | CI step + sample | `tests/sample_metrics.py` |
| P3.3 | Perses integration against a live instance | done (throwaway, 127.0.0.1) | — | `tests/test_perses_live.py` |
| P3.4 | Real bleak besides the stubs | done | — | `tests/test_real_bleak.py` |
| P3.5 | ARM64 compatibility | **no defect**; now in CI | CI job on `ubuntu-24.04-arm` | whole suite |
| P3.6 | Missing parameters in `atmotube.env.example` | **confirmed** (3 missing) | added | `EnvExample.test_every_setting_is_in_the_example` |
| P3.7 | README and CHANGELOG | done | — | — |

## Findings

### B1 — BlueZ `InProgress` after an aborted scan (operation, 30.11.2026)

**Evidence.** Journal on the Pi, read only:

```
03:12:28 Bluetooth not usable - retrying every minute. TimeoutError: Bluetooth scan timed out after 65 s
03:13:28 Bluetooth not usable - retrying every minute. BleakDBusError: [org.bluez.Error.InProgress] Operation already in progress
08:58:45 Stopping atmotube.service ...  (manual restart; values again from 08:59:05)
```

The second line is logged once only, because the text never changed (old
`atmotube.py:917`). **Cause.** BlueZ (`adapter.c`, `start_discovery`) allows
one discovery per D-Bus client and answers `org.bluez.Error.InProgress` to a
second one. The scan cancelled by `_bounded` (old `:910`, timeout = LISTEN 20 +
LISTEN_GRACE 45 = 65 s) never ran its `StopDiscovery`. The process kept its
D-Bus connection and with it the open discovery, so every retry was refused.
Ending the process closes the connection, and BlueZ then drops the discovery.
That is why `systemctl restart` helped.

**Fix.** New `:1086-1107` (in `run`). Scan failures are sorted into `timeout`,
`in_progress` and `other` (`scan_failure_reason`, `is_in_progress` `:513`) and
counted in `atmotube_scan_failures_total{reason}`. After
`ATMOTUBE_INPROGRESS_EXIT_AFTER` (default 3, `:156`) InProgress answers in a
row, the exporter writes its metrics and exits with code 1. The unit has
`Restart=on-failure` and `RestartSec=30`. A successful scan resets the count.
Other Bluetooth errors still never end the process ("no Bluetooth, no crash"
stays). Expected outage now: about 3 retries × 60 s + 30 s RestartSec ≈ 4 min
instead of 5.5 h. There is also a new rule, `AtmotubeBluetoothDown`
(`prometheus/atmotube-rules.yml:78`).

**Not chosen: ending the discovery actively.** It would mean calling
`org.bluez.Adapter1.StopDiscovery` on the same D-Bus connection as bleak. bleak
keeps that connection in a private manager (`bleak.backends.bluezdbus.manager`)
with no public API. A second connection is a different client and gets
`org.bluez.Error.Failed` ("No discovery started"). Exiting is the reliable way
that doesn't depend on bleak internals. A second opinion (advisor) agreed.

**Tests.** `tests/test_hardening.py:126` (TimeoutError, then InProgress →
exit 1, counters written) is red against 0.1.5. Guards that also pass on 0.1.5
by design: `:138` (a good scan resets the count) and `:145` (NotReady never
exits). `:154`, and `tests/test_real_bleak.py` with the **real**
`bleak.exc.BleakDBusError`, check that the text matches the journal line exactly.

### P1.1 — Missing time series

**Confirmed.** Both 0.1.5 rules are comparisons (`time() - x > N`). Without the
series `x` the result is empty, so neither rule fires if node_exporter stops,
the `.prom` file is deleted, or node_exporter refuses the file. **Fix.**
`AtmotubeMetricsMissing` (`absent_over_time(...[10m])`, `rules.yml:36`) and
`AtmotubeScrapeTargetDown` (`rules.yml:49`):
`up == 0 and on(job, instance) last_over_time(atmotube_last_run_timestamp_seconds[1h])`.
The second one is bound to the target that carried the atmotube metrics in the
last hour; no job name is hard-coded. **Tests.**
`tests/atmotube-rules.test.yml`: series that end in `stale`, and a second target
that is down and must not fire. Red against the 0.1.5 rules.

### P1.2 — PM freshness

**Confirmed.** `AtmotubeNoReadings` only watches the base readings
(`last_reading` = VOC/temperature/humidity, old `:680`). A dead PM sensor or
swallowed scan responses go unnoticed as long as base packets arrive.
`atmotube_last_pm_reading_timestamp_seconds` existed but no rule used it, and
before the first PM reading it is absent. **Fix.** New metrics
`atmotube_start_time_seconds` and `atmotube_max_age_seconds{kind}` (new
`:802-805`), and the rule `AtmotubeNoPMReadings` (`rules.yml:61`):
`time() - (last_pm or start) > on(job, instance) max_age_seconds{kind="pm"}`.
The limit is the user's own `ATMOTUBE_MAX_AGE_PM`, which accounts for the PM
cycle. Raise it for a long interval in the app, and the rule follows with no
second edit. **Tests.** Three promtool cases: PM stops while base readings go
on (the base rule must stay quiet); a 40-minute cycle with MAX_AGE_PM=3600 stays
quiet; no PM at all since start. Plus `Freshness.*` in Python.

### P1.3 / P1.4 — Threshold, alert state, delivery

**Confirmed.** Old `:640-645`: `a.active` changed only if `send()` returned
true, and `atmotube_alert_active` exported exactly that (old `:736`). With
Telegram down the alert state stayed 0 during bad air. No metric showed
successful or failed notifications.

**Fix.** `Alert` (new `:548ff`) now keeps three things apart:
`exceeded` (latest value beyond HIGH), `state` (hysteresis plus minimum
duration, switching even during quiet hours and failed deliveries) and
`active` (last announced state; the attribute name is kept for code and the
existing tests that read it). Metrics: `atmotube_alert_active` = `state`,
plus `atmotube_threshold_exceeded`, `atmotube_alert_announced`,
`atmotube_alert_notification_pending` and
`atmotube_notifications_total{kind,result}`, all present from the start at 0.
Only the latest state is sent, nothing is queued. Without a notify command
`notify()` returns `None`: announced, but not counted as a delivery. Rule
`AtmotubeNotificationsFailing` (`rules.yml:89`).

**Compatibility.** The metric name is unchanged; what changes is what it
means while a delivery fails. That change *is* the fix. Without a notify
command, or with one that works, the values are identical to 0.1.5. It is
listed in the CHANGELOG as a behaviour change.

**Tests.** `Delivery.*` (`test_hardening.py:191-232`), red against 0.1.5. The
old test `test_failed_delivery_retries_later` (`test_atmotube.py:313`) stays
unchanged and green: it reads `a.active`, which keeps its meaning (announced).

### P2.1 — A single reading that then goes stale

**Confirmed** for PM2.5 and battery. `Alert.check` measured the duration on the
round clock (old `:508`, `now - bad_since`). `State.value` returns a value for
up to its maximum age, 1800 s for PM (old `:351`). So one PM reading of
40 µg/m³ with nothing after it counted as 10 minutes of bad air and fired at
t = 600 s. Battery: MAX_AGE 600 s > duration 300 s, so the same applies. VOC
(900 s) and humidity (1800 s) are longer than MAX_AGE 600 s, so they are not
affected. **Fix.** `check(..., measured=)` (new `:593`) measures between
reading times (`State.measured`, `alert_times` `:720`). One reading never
covers a duration; two readings ≥ 10 min apart do (the periodic PM sensor).
**Tests.** `SingleReading.*`; `:237` and `:258` are red against 0.1.5.

### P2.2 — VOC warm-up in the air quality score

**Confirmed.** The alerts already checked `voc_ready` (old `:608`), but the
score did not (old `:707`). **Fix.** New `:843`: no score while `voc_ready` is
0 or the status is unknown. `air_quality()` itself is unchanged (its test from
the app's values stays). **Test.** `Voc.test_no_air_quality_score_while_voc_warms_up`.

### P2.3 — VOC GATT format unvalidated

**Partly confirmed.** It was documented in the code (old `:274-278`) and the
README "Limitations", but nothing showed it at runtime. A dashboard with VOC
from GATT looked exactly like one with VOC from the advertisement
(`atmotube_info{source}` follows humidity). **Fix.**
`atmotube_voc_gatt_unvalidated` (new `:828`) and a one-time warning in the log
(`:1150-1156`). The value is still used. Dropping it would make VOC disappear
entirely on stacks that merge the packets, and `--diagnose` keeps the
cross-check. **Tests.** `Voc.test_voc_from_gatt_is_marked_unvalidated` (red),
`..._from_advertisement_is_not_marked` (red: the metric did not exist).

### P2.4 — Numeric configuration

**Confirmed.** `float()` accepts `nan`, `inf`, `-5` and `1e400`. Measured
consequences:
- `nan` as a threshold makes every comparison false, so that alert can never fire, silently.
- `ATMOTUBE_HARD_DEADLINE_SECONDS=inf` or `nan` crashes on start:
  `faulthandler.dump_traceback_later(inf)` raises `OverflowError` and `nan`
  raises `ValueError` (checked on CPython 3.15). That is a restart loop, exactly
  what `_number` was meant to prevent.
- Contradicting pairs (OK > HIGH) were accepted. Quiet hours `25-3` were quiet
  at 2 am.

**Fix.** `_number(name, default, minimum, maximum)` (new `:73`) rejects
non-finite and out-of-range values. `_thresholds` (`:95`) falls back to both
defaults on a contradiction. Ranges: humidity and battery 0..100, PM 0..1000,
VOC 0..60000 (the plausibility limits), durations ≤ 30 days. `in_quiet_hours`
(`:685`) ignores hours outside 0..24. `round_seconds()` (`:992`) keeps the hard
deadline from being shorter than a slow but healthy round (210 s with defaults;
it is raised and a warning logged). **Tests.** `Config.*`; 5 of 6 red,
`test_valid_numbers_still_pass` is a guard.

### P2.5 — Monotonic time

**Confirmed.** Every interval used `time.time()` (old `:858, 891, 922, 930,
939, 961`). If NTP sets the clock back (a Pi without an RTC battery after
boot), `now - s.last_gatt` goes negative, and GATT reads stop until the wall
clock catches up. Alert durations and value ages stretch or shrink with every
jump. **Fix.** Inside the exporter everything uses `time.monotonic()`
(`:1025, 1058, ...`). Only `metrics_text(..., wall_offset)` (`:794`) converts to
Unix time for the exported timestamps, and quiet hours use the wall clock.
**Test.** `Clock.test_wall_clock_set_back_does_not_block_gatt`: the clock goes
back 1 h after round 1. 0.1.5 makes 1 GATT read, 0.1.6 makes 3. Red.

### P3 — Quality assurance

- **promtool check metrics.** `tests/sample_metrics.py` writes a file with every
  metric family (76 samples). It is clean with Prometheus v3.15.0 promtool, and
  the 0.1.5 output was clean too. So this is no defect, but the step was missing
  and is now in CI.
- **Perses live.** `tests/perses-live.sh` starts `persesdev/perses` v0.55.0-rc.0
  (pinned digest) on `127.0.0.1` with a random port. It creates the project,
  posts the dashboard, and checks that it reads back with the same panels and
  queries. It also checks that a panel with an unknown plugin field gets
  **400**, which proves that plugin validation is active. Then it removes the
  container. The test refuses any host other than localhost. Run on the Mac
  (Docker 29.8.2, arm64): 2/2 OK. The production Perses was not touched.
- **Real bleak.** `tests/test_real_bleak.py` covers 6 tests without radio:
  signatures of `BleakScanner` (`detection_callback`, `bluez`) and `BleakClient`
  (`timeout`), the fields of `AdvertisementData`, and the real exception classes
  and texts. It passes with bleak **0.22.3** (as on the Pi) and **3.1.0**
  (newest).
- **ARM64.** Linux `aarch64` containers: Python 3.9.25 and 3.13.18 with bleak
  0.22.3, and Python 3.14.10 with bleak 3.1.0, all 105 tests OK (before the env
  test was added; the code is unchanged since). On the Raspberry Pi 5 itself
  (aarch64, Python 3.13.5, system bleak 0.22.3), all 105 OK. That ran in a
  throwaway directory under `/tmp`, since deleted, with no Bluetooth access, no
  service restart and no change to `~/homelab`. New CI job on
  `ubuntu-24.04-arm`.
- **env.example.** `ATMOTUBE_LISTEN_GRACE_SECONDS`, `_HANG_GRACE_SECONDS` and
  `_HARD_DEADLINE_SECONDS` were missing from it in 0.1.5. They are added, with
  `ATMOTUBE_INPROGRESS_EXIT_AFTER`. The test compares every `"ATMOTUBE_…"` in
  the code with the example file.

## Test count and results

| Suite | Before (0.1.5) | Now | Result |
|---|---|---|---|
| `test_atmotube.py` + `test_dashboards.py` | 74 | 74 (unchanged) | 74 OK |
| `test_hardening.py` | — | 24 | 24 OK; 20 red against 0.1.5 |
| `test_real_bleak.py` | — | 6 | 6 OK with bleak 0.22.3 and 3.1.0 (skipped without bleak) |
| `test_perses_live.py` | — | 2 | 2 OK against the throwaway Perses (skipped without `PERSES_URL`) |
| **Python total** | **74** | **106** | **all OK**; on the Mac without bleak: 98 run, 8 skipped |
| promtool rule checks (`eval_time`) | 7 | 22 | `SUCCESS`; the 6 new firing cases fail against the 0.1.5 rules |
| `promtool check rules` | 2 rules | 7 rules | `SUCCESS` |
| `promtool check metrics` | — | 1 file | clean |

Red against 0.1.5: 19 of the 23 new Python tests in the first run, plus the
env test (red against the 0.1.5 example file: 3 settings missing). The four
that stay green on 0.1.5 are deliberate guards for behaviour that must not
change: valid numbers, the PM timestamp while only base readings arrive, the
reset after a good scan, and other Bluetooth errors not exiting.

## Acceptance

| Criterion | Status |
|---|---|
| All 74 earlier Python tests stay green | yes, files unchanged |
| Missing PM data detected while base readings still arrive | yes: `AtmotubeNoPMReadings`, promtool case |
| Telegram failures don't change the alert state | yes: `Delivery.test_failed_delivery_does_not_change_the_alarm_state` |
| Vanished metrics detected | yes: `AtmotubeMetricsMissing`, `AtmotubeScrapeTargetDown` |
| All Prometheus rule tests pass | yes, 22/22 |
| Perses and Grafana consistent in their PromQL | yes: `test_both_dashboards_ask_the_same_questions`; the new panel is in both; Perses accepts it live |
| Existing metric names backward compatible | yes: no name or label removed or renamed. `atmotube_alert_active` changes meaning only while a delivery fails (that is the fix) |
| No unnecessary new runtime dependencies | yes: only `math` from the standard library; `dependencies` in `pyproject.toml` unchanged |

## Remaining risks

1. **Restart loop if *another* program holds discovery.** InProgress then comes
   from someone else's session; this process can't close it. It ends up with a
   restart every ~4 min and a clear log line, which is better than silence. A
   real fix would need `StopDiscovery` on bleak's own connection, and bleak
   offers no public API for that.
2. **Without systemd** (Docker without `--restart`, a manual start) the exit
   ends the exporter for good. `AtmotubeExporterStalled` and
   `AtmotubeMetricsMissing` catch that. It is documented in the README.
3. **The cause of the scan hang is still open.** It is unknown whether
   `StartDiscovery` or `StopDiscovery` took more than 45 s. 0.1.6 limits the
   damage; it doesn't remove the cause.
4. **Meaning of `atmotube_alert_active`.** Anything that read it as "delivered"
   (an unusual reading) now sees the alert state. Use `atmotube_alert_announced`
   for that.
5. **VOC over GATT** is still not validated against a capture. It is marked, not
   proven.
6. **`AtmotubeNoPMReadings` fires if the PM sensor is switched off on purpose**
   in the app. Then raise `ATMOTUBE_MAX_AGE_PM` or silence the rule. This is
   intended: an alert switched off silently is the bigger risk.
7. **Perses v0.55.0-rc.0** is a release candidate (the same pin as the existing
   CI job). The live test proves that this version accepts the dashboard, not
   every later version.
8. **The CI jobs** (`ubuntu-24.04-arm`, Perses live, check metrics) were run
   locally with the same commands, but not yet on GitHub: the branch isn't
   pushed.
9. **HomeLab copy.** `~/homelab/scripts/atmotube.py` stays at 0.1.5 (sha256
   pinned in `tests/run-tests.sh`). Taking 0.1.6 over is a separate step, and
   the HomeLab rules (`AtmotubeKeineWerte` and others) do not include the new
   rules yet.
