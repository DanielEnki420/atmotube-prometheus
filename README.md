# atmotube-prometheus

[![tests](https://github.com/DanielEnki420/atmotube-prometheus/actions/workflows/tests.yml/badge.svg)](https://github.com/DanielEnki420/atmotube-prometheus/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9–3.14](https://img.shields.io/badge/python-3.9%E2%80%933.14-blue.svg)](pyproject.toml)

Reads an **Atmotube PRO** air sensor over Bluetooth LE and hands its readings to
**Prometheus** through node_exporter's textfile collector — PM1/PM2.5/PM10, VOC,
temperature, humidity, pressure, battery — plus threshold alerts to any command
you like. One Python file, no cloud, no Home Assistant required. Dashboards for
**Perses** and **Grafana** are included.

![The bundled Grafana dashboard over 24 hours: air quality, particulate matter, VOC, climate, battery, signal, data path and alerts](docs/dashboard.png)

<sub>The bundled Grafana dashboard (`grafana/atmotube-dashboard.json`) after a day in a living room on a Raspberry Pi 5. The Perses dashboard (`perses/`) has the same panels.</sub>

---

## Why this exists

I wanted the air in my living room next to everything else my homelab already
graphs, with an alert when it stays bad — not an app I have to open. The Atmotube
PRO broadcasts its readings over BLE anyway. The existing integration is for
Home Assistant, which I don't run.

The part that took longer than expected is a quirk of how the device talks.
It sends its readings in **two** packets — an advertisement (VOC, temperature,
humidity, pressure, battery) and a scan response (PM1/2.5/10) — and **both carry
manufacturer ID `0xFFFF`**. The Linux kernel merges advertisement and scan
response into one report, and BlueZ keeps manufacturer data in a map keyed by
ID. Same key twice: one packet can overwrite the other before any program sees
it, and you silently lose half the readings. On my Raspberry Pi 5 both arrive.
Whether they do on yours depends on the controller and on timing, so the
exporter doesn't assume — it notices when one packet type stays away and reads
the missing values over a short GATT connection instead. `--diagnose` shows you
which case you're in.

## How it works

- **Listen, then fill gaps.** Every round (30 s) it listens for 20 s. If base or
  PM packets have been missing for two minutes, it connects, reads four
  characteristics and disconnects. Advertisements always win; GATT only fills
  gaps, so graphs don't jump between two sources.
- **No made-up values.** A reading older than its maximum age (10 min, 30 min
  for PM — the sensor measures at intervals) is **left out** of the file, not
  repeated. A gap in the graph is honest. A flat line holding the last value looks
  exactly like clean air.
- **Implausible data is dropped.** `0xFFFF` is the manufacturer ID "for
  testing" and other devices use it too. Only the name `ATMOTUBE` or the
  Atmotube service UUID counts, and every value is checked against the sensor's
  physical limits.
- **Atomic writes, mode 644.** node_exporter never reads half a file, and the
  file stays readable under a hardened unit with `UMask=0077`.
- **Alerts with hysteresis.** Alert from HIGH after a minimum duration, clear
  only below OK — a value hovering around the threshold doesn't flap. An unknown
  value never clears an alert: without a reading, nobody knows the air got
  better. Quiet hours postpone, they don't drop. The duration is measured
  between readings, so one single reading can't fire an alert on its own
  (0.1.6). Threshold, alert state and delivery are kept apart: a notify
  command that fails doesn't change the alert state.
- **No Bluetooth, no crash.** `atmotube_bluetooth_up` goes to 0 and it retries
  every minute. A service stuck in a restart loop can look "active" in
  `systemctl` between crashes; this one keeps writing its heartbeat.

The first evening produced both cases the design is for. PM2.5 went to
185 µg/m³ within minutes of setup — real, just unflattering — and the alert
arrived after the configured ten minutes. Later, fifteen minutes of complete
silence: the Atmotube phone app had connected, and while a phone holds the
connection the device stops advertising. That's what `AtmotubeNoReadings` in
the Prometheus rules is for, and why a failed GATT read while the app is open is
expected, not an error.

## Metrics

Example file content, shortened (`# HELP`/`# TYPE` lines and some samples omitted):

```
atmotube_last_run_timestamp_seconds 1790380030
atmotube_start_time_seconds 1790370000
atmotube_max_age_seconds{kind="base"} 600
atmotube_max_age_seconds{kind="pm"} 1800
atmotube_bluetooth_up 1
atmotube_device_seen 1
atmotube_last_reading_timestamp_seconds 1790380026
atmotube_last_pm_reading_timestamp_seconds 1790380026
atmotube_temperature_celsius 22
atmotube_humidity_percent 47
atmotube_pressure_hpa 968.1
atmotube_voc_ppb 212
atmotube_voc_gatt_unvalidated 0
atmotube_battery_percent 90
atmotube_charging 0
atmotube_pm_sensor_active 1
atmotube_voc_ready 1
atmotube_device_error 0
atmotube_pm_ugm3{size="PM1"} 3
atmotube_pm_ugm3{size="PM2.5"} 5
atmotube_pm_ugm3{size="PM10"} 7
atmotube_air_quality_score 87
atmotube_rssi_dbm -62
atmotube_advertisements_total{type="base"} 55
atmotube_advertisements_total{type="pm"} 1482
atmotube_gatt_reads_total{result="ok"} 1
atmotube_gatt_reads_total{result="error"} 1
atmotube_gatt_errors_total{reason="timeout"} 1
atmotube_gatt_errors_total{reason="disconnected"} 0
atmotube_gatt_errors_total{reason="device_not_found"} 0
atmotube_gatt_errors_total{reason="bluez"} 0
atmotube_gatt_errors_total{reason="no_data"} 0
atmotube_gatt_errors_total{reason="other"} 0
atmotube_scan_failures_total{reason="in_progress"} 0
atmotube_threshold_exceeded{kind="pm25"} 0
atmotube_alert_active{kind="pm25"} 0
atmotube_alert_announced{kind="pm25"} 0
atmotube_alert_notification_pending{kind="pm25"} 0
atmotube_notifications_total{kind="pm25",result="ok"} 0
atmotube_notifications_total{kind="pm25",result="error"} 0
atmotube_alert_threshold{kind="pm25",level="high"} 25
atmotube_alert_threshold{kind="pm25",level="ok"} 15
atmotube_info{firmware="74051E",source="advertisement"} 1
```

`atmotube_air_quality_score` is 0–100 the way the Atmotube app computes it: the
worst sub-score of VOC, PM1, PM2.5 and PM10. It's left out while the VOC sensor
is still warming up (`atmotube_voc_ready 0`), because a score built from those
readings would be just as unreliable as they are (0.1.6). The thresholds are exported too, so
a dashboard can colour by them instead of keeping a copy that drifts the day you
change one.

`atmotube_gatt_last_read_seconds{result}` is how long the latest GATT read took
(connect, read four characteristics, disconnect), and
`atmotube_gatt_read_seconds_total{result}` adds them up — divided by
`atmotube_gatt_reads_total` you get the average. Both appear once the fallback
has run at least once. Someone asked whether the fallback makes readings late;
this is the honest way to find out on your own adapter, and both dashboards
show it in the panel *GATT read duration*. (Until v0.1.3 the first one was
called `atmotube_gatt_read_seconds`; renamed because in OpenMetrics that is
also the name of the counter's family.)

`atmotube_gatt_errors_total{reason}` says why reads fail — the panel *GATT
errors per hour, by reason* shows it:

| reason | meaning |
|---|---|
| `timeout` | no answer in time: out of range, or busy elsewhere |
| `disconnected` | the connection dropped while connecting, or while disconnecting with nothing read — bleak reports this as an empty `EOFError` (on the author's Pi 44 of 46 failures in a week, see below) |
| `device_not_found` | BlueZ no longer knows the device (bleak: `BleakDeviceNotFoundError`, or a plain `BleakError` "device '…' not found") |
| `bluez` | BlueZ refused, e.g. `le-connection-abort-by-local` or `InProgress` — often the phone app holding the connection |
| `no_data` | connected, but nothing readable and plausible came back |
| `other` | anything else; the log line has the details |

The log line also says where it failed — `while connecting`, `while reading`
or `while disconnecting` — and after how many seconds.

If the connection only drops **while disconnecting** — after all four
characteristics were read — the values are kept and the read counts as `ok`;
the log says `GATT read OK - values kept, but disconnecting failed`. On the
author's Pi failed and successful reads took the same time (5.0 s vs 5.2 s
over 55 reads), which is what this looks like: until v0.1.3 about half of all
GATT reads threw away values that had already arrived.

### Alert state and delivery (0.1.6)

| Metric | Meaning |
|---|---|
| `atmotube_threshold_exceeded{kind}` | the latest reading is at or beyond HIGH right now, no minimum duration. Missing while the value is unknown |
| `atmotube_alert_active{kind}` | the alert state: HIGH held for the minimum duration, until OK held for its own. **Independent of delivery** |
| `atmotube_alert_announced{kind}` | the state the notify command last announced successfully |
| `atmotube_alert_notification_pending{kind}` | 1 while a change has not been announced yet (quiet hours, or retrying) |
| `atmotube_notifications_total{kind,result}` | runs of the notify command, `ok` / `error`; a failure is retried every 10 minutes |

Until 0.1.5 `atmotube_alert_active` only changed once the message got through:
with Telegram down, the dashboard said "no alert" while the air was bad. Now it
shows the state, and `announced` and `pending` show whether anyone was told. Only
the latest state is sent, nothing is queued: an alert that came and went during
the night produces no message in the morning. After a restart nothing counts as
announced, so an alert that still applies is sent again.

`atmotube_start_time_seconds` and `atmotube_max_age_seconds{kind}` are there for
the rules: `AtmotubeNoPMReadings` counts from the start if no PM reading has
arrived yet, and it takes its limit from `ATMOTUBE_MAX_AGE_PM`.
`atmotube_voc_gatt_unvalidated` is 1 while the VOC value comes from GATT (see
Limitations). `atmotube_scan_failures_total{reason}` counts failed scans:
`timeout`, `in_progress`, `other`.

All GATT error reasons are exported from the start, at 0, and they always add up to
`atmotube_gatt_reads_total{result="error"}`. That counter keeps its labels, so
anything that reads it by `result` keeps working.

## Setup (Raspberry Pi OS / Debian)

```bash
sudo apt install python3-bleak prometheus-node-exporter
sudo useradd --system --no-create-home --shell /usr/sbin/nologin --groups bluetooth atmotube
sudo git clone https://github.com/DanielEnki420/atmotube-prometheus /opt/atmotube-prometheus

# let the exporter write into node_exporter's textfile directory
sudo chgrp atmotube /var/lib/prometheus/node-exporter
sudo chmod g+w /var/lib/prometheus/node-exporter
```

Find your device and see which data path works on your machine:

```bash
sudo -u atmotube python3 /opt/atmotube-prometheus/atmotube.py --diagnose
```

```
  AA:BB:CC:DD:EE:FF  ATMOTUBE    -58 dBm  12 bytes  base        01039E321A19000140EA4164
      -> 25 °C · 26 % · 821.5 hPa · VOC 0.259 ppm · battery 100 % · status 0x41 (pm_on, voc_ready)
  AA:BB:CC:DD:EE:FF  ATMOTUBE    -58 dBm   9 bytes  pm          00030005000774051E
      -> PM1 3 / PM2.5 5 / PM10 7 µg/m³ · firmware 74051E

Atmotube PRO: AA:BB:CC:DD:EE:FF
  ✓ Base readings (VOC, temperature, humidity, pressure, battery) arrive by advertisement
  ✓ PM readings arrive by advertisement

GATT read from AA:BB:CC:DD:EE:FF ...
  BME280   8 bytes  1A19EA400100D009           -> 25.12 °C · 26 % · 821.5 hPa
  Status   2 bytes  4164                       -> battery 100 % · status 0x41 (pm_on, voc_ready)
  PM      12 bytes  2C0100F40100BC02004C0400   -> PM1 3 / PM2.5 5 / PM10 7 µg/m³
  VOC      4 bytes  06010000                   -> VOC 0.262 ppm

  VOC cross-check: advertisement 259 ppb, GATT 262 ppb - should be close.

To pin this device, put into /etc/atmotube.env:
  ATMOTUBE_MAC=AA:BB:CC:DD:EE:FF
```

Close the Atmotube phone app first — while it's connected, the device doesn't
advertise. Then configure and start:

```bash
sudo cp /opt/atmotube-prometheus/deploy/atmotube.env.example /etc/atmotube.env
sudo chmod 600 /etc/atmotube.env
sudoedit /etc/atmotube.env        # at least ATMOTUBE_MAC
sudo cp /opt/atmotube-prometheus/deploy/atmotube.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now atmotube
journalctl -u atmotube -f
```

Pin the address. Without `ATMOTUBE_MAC` the exporter takes the first Atmotube
it hears — possibly your neighbour's — and says so in the log.

Then add `prometheus/atmotube-rules.yml` to your Prometheus `rule_files`. The
rules watch the measuring chain, not the air:

| Rule | Fires when |
|---|---|
| `AtmotubeExporterStalled` | the heartbeat is older than 5 min |
| `AtmotubeNoReadings` | no base reading (VOC/temperature/humidity) for 30 min |
| `AtmotubeNoPMReadings` | no PM reading for longer than `ATMOTUBE_MAX_AGE_PM`, even while base readings arrive (0.1.6) |
| `AtmotubeMetricsMissing` | the atmotube series are gone from Prometheus: file deleted, refused, node_exporter not scraped (0.1.6) |
| `AtmotubeScrapeTargetDown` | `up == 0` for the target that carried the atmotube metrics (0.1.6) |
| `AtmotubeBluetoothDown` | scans have failed for 10 min (0.1.6) |
| `AtmotubeNotificationsFailing` | the notify command failed within the last hour (0.1.6). Route it somewhere other than that command |

Then pick a dashboard:

- **Perses:** `percli apply -d perses/` (after `percli login`) creates the
  project `atmotube` and the dashboard in it. For file provisioning, copy both
  files into your provisioning folder instead. The dashboard names no data
  source of its own, so it uses your default Prometheus data source.

  ![The Perses dashboard over 24 hours: air quality, particulate matter, VOC, climate, pressure, battery, signal and data path](docs/dashboard-perses.png)

- **Grafana:** import `grafana/atmotube-dashboard.json` (it asks for your
  Prometheus data source).

Both ask Prometheus exactly the same queries; a test keeps it that way.

### About the hardening

The unit runs under a strict systemd sandbox. One line in it matters more than
the rest: `ReadWritePaths=` for the textfile directory. `ProtectSystem=strict`
makes `/var` read-only, and a write that fails there doesn't make anything go
red: the old `.prom` file stays, node_exporter keeps serving it, and the dashboard
draws flat, perfectly plausible lines. I found exactly that on the same box,
with a different exporter, fifteen days after hardening it. If your textfile
directory lives elsewhere, add it there. `AtmotubeExporterStalled` catches it
if you don't.

## Alerts

Set `ATMOTUBE_NOTIFY_CMD` to any executable. It's called as
`<command> <title> <text>` — argument list, no shell, 30 s timeout. Without it,
alerts are only logged, and still visible as `atmotube_alert_active`.

`examples/notify-telegram.sh` sends to a Telegram chat. Put `TELEGRAM_BOT_TOKEN`
and `TELEGRAM_CHAT_ID` into `/etc/atmotube.env`. The script hands the token to
curl on stdin rather than as an argument, because the arguments of running
processes are visible to every user via `ps`.

| Alert | Fires | Clears |
|---|---|---|
| PM2.5 | ≥ 25 µg/m³ for 10 min | < 15 for 10 min |
| VOC | ≥ 1 ppm for 15 min (only once the sensor has warmed up) | < 0.5 ppm for 10 min |
| Humidity | ≥ 65 % for 30 min | < 60 % for 10 min |
| Battery | ≤ 15 % for 5 min (not while charging) | > 30 % for 5 min |

Quiet hours default to 22–7: whatever becomes due at night is sent in the
morning if it still applies. If sending fails, the next attempt comes ten
minutes later; the alert state (`atmotube_alert_active`) changes anyway, and
`atmotube_notifications_total{result="error"}` counts the failure (rule
`AtmotubeNotificationsFailing`). Until 0.1.5 a failed delivery kept the state
from changing.

The minimum durations are measured between **readings**, not between rounds.
PM may count as fresh for 30 minutes, and until 0.1.5 one single PM reading of
40 µg/m³ that was never followed by another one fired the PM2.5 alert after
ten minutes. Now it takes a second reading that is still high ten minutes
later.

## Configuration

All settings are environment variables; `deploy/atmotube.env.example` lists
every one with its default. The ones you're most likely to touch:

| Variable | Default | |
|---|---|---|
| `ATMOTUBE_MAC` | *(first one heard)* | Pin your device |
| `ATMOTUBE_METRICS_FILE` | `/var/lib/prometheus/node-exporter/atmotube.prom` | Your textfile collector directory |
| `ATMOTUBE_NOTIFY_CMD` | *(none)* | Alert command |
| `ATMOTUBE_ROOM` | *(none)* | Prefix for alert titles |
| `ATMOTUBE_LANG` | `en` | Alert texts: `en` or `de` |
| `ATMOTUBE_QUIET_HOURS` | `22-7` | Empty = none |
| `ATMOTUBE_GATT` | `auto` | `never` = listen only |
| `ATMOTUBE_PM25_HIGH` / `_OK` | `25` / `15` | Likewise `VOC`, `HUMIDITY`, `BATTERY_LOW`/`_OK` |
| `ATMOTUBE_HARD_DEADLINE_SECONDS` | `300` | If one round does not finish in this time, the exporter logs every thread's stack and exits (systemd restarts it). `0` = off |
| `ATMOTUBE_HANG_GRACE_SECONDS` | `20` | How long a Bluetooth call that timed out may take to unwind before the exporter exits |
| `ATMOTUBE_LISTEN_GRACE_SECONDS` | `45` | Extra time for starting/stopping the scan, on top of `ATMOTUBE_LISTEN_SECONDS` |
| `ATMOTUBE_INPROGRESS_EXIT_AFTER` | `3` | Exit after this many BlueZ `InProgress` answers in a row (see below). `0` = off |

Numbers are checked when the exporter starts (0.1.6). `nan`, `inf`, negative
values, a humidity or battery level above 100, or a pair of thresholds that
contradicts itself (OK above HIGH; for the battery LOW above OK) fall back to
the default, with a warning in the log. Before, `nan` was accepted and made
every comparison false: that alert could never fire. A hard deadline shorter
than a slow but healthy round (about 210 s with the defaults) is raised to that.
Internal intervals run on the monotonic clock, so an NTP correction after
booting can't block GATT reads or stretch alert durations.

### If BlueZ keeps saying InProgress (0.1.6)

On 30 November 2026 a scan on the author's Pi timed out
(`TimeoutError: Bluetooth scan timed out after 65 s`). After that every scan
failed with `BleakDBusError: [org.bluez.Error.InProgress] Operation already in
progress`, `bluetoothctl show` said `Discovering: yes`, and no readings came in
for 5.5 hours, until `systemctl restart atmotube`. BlueZ allows one discovery
per D-Bus client. The aborted scan's discovery stayed open, so the exporter
blocked itself, and only the end of the process closes it. Since 0.1.6 the
exporter exits after `ATMOTUBE_INPROGRESS_EXIT_AFTER` (3) of these in a row,
about three minutes, and systemd restarts it (`Restart=on-failure`). Outside
systemd you need another supervisor that restarts it, for example Docker's
`--restart on-failure`. If a *different* program keeps the adapter busy, this
turns into a restart every few minutes; the log line says so.

### If the exporter freezes (0.1.5)

On a Pi 5 a BlueZ/D-Bus call sometimes never returned (about every 2 days).
Older versions then stopped for good: no more rounds, a stale
`atmotube_last_run_timestamp_seconds`, and `systemctl stop` waited 90 s because
SIGTERM only sets a flag that a frozen loop never reads. Since 0.1.5 every
Bluetooth call has a time limit, a call that ignores being cancelled ends the
process, and a hard deadline per round is the last resort. systemd restarts
the exporter after `RestartSec` (30 s). The log then shows a line such as
`Bluetooth scan hung and ignored being cancelled` or, for the hard deadline,
`Timeout (0:05:00)!` followed by every thread's stack - please attach that to
a bug report; it shows where the call was stuck.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

No Bluetooth and no bleak needed — the radio is replaced by stubs. The decoding
tests run on **real captures** from [ha-atmo](https://github.com/natekspencer/ha-atmo),
not on bytes I made up: a hand-built packet only proves that the parser and the
test share the same misunderstanding. The notify tests include one that passes
`; touch x` and `$(id)` through and checks that nothing gets executed.
`tests/test_dashboards.py` checks that both dashboards ask the same queries,
that every metric they use is one the exporter writes, and that the Perses
layout points only at panels that exist.

`tests/test_hardening.py` holds the regression tests for the 0.1.6 audit
(`docs/audit-v0.1.6.md`); each one failed against 0.1.5.
`tests/test_real_bleak.py` checks the stubs against the real bleak (API and
exception texts, no radio) and runs when bleak is installed. CI does that on
ARM64 with bleak 0.22.3 and the newest one.

`tests/perses-live.sh` starts a throwaway Perses on `127.0.0.1`, loads the
project and dashboard into it, checks that they come back unchanged and that a
broken panel is refused, then removes it. Never point `PERSES_URL` at a Perses
you use. `python3 tests/sample_metrics.py | promtool check metrics` lints the
exporter's output.

The alert rules have their own tests, run with Prometheus' `promtool`:

```bash
promtool test rules tests/atmotube-rules.test.yml
```

Each rule gets a case where it has to stay quiet and one where it has to fire,
because a rule that never fires passes "stays quiet" just as well. CI also runs
`promtool check rules` and `percli lint` on the Perses dashboard.

## Limitations

- **The readings are not authenticated.** The Atmotube broadcasts them in the
  clear, and a Bluetooth address is easy to fake. Anyone within radio range
  could send made-up values, even with `ATMOTUBE_MAC` pinned. Treat the alerts
  as a hint about your air, not as a safety system.
- **Atmotube PRO only.** The PRO 2 uses a different protocol; `--diagnose`
  detects it and says so, the exporter ignores it.
- **Temperature from advertisements is whole degrees.** GATT reads give
  1/100 °C.
- **On the charger the Atmotube warms itself**, so temperature and humidity are
  slightly off while charging.
- **GATT reads fail while the phone app is connected** — and the device stops
  advertising altogether. Close the app when you don't need it.
- **The VOC GATT format is the one field not backed by a capture.** ha-atmo
  reads it the same way but never uses it; `--diagnose` compares it with the
  advertised VOC so you can see whether they agree. While the VOC value comes
  from GATT, `atmotube_voc_gatt_unvalidated` is 1 and the log says so once.
- **Tested on** a Raspberry Pi 5, Raspberry Pi OS (Debian trixie), BlueZ 5.82,
  bleak 0.22, with node_exporter in Docker. Other setups should work; reports
  welcome.

## Credits

Packet layout from Atmotube's own library,
[atmotube-android-ble](https://github.com/atmotube/atmotube-android-ble)
(Apache 2.0; no code copied). Test captures and GATT formats from
[ha-atmo](https://github.com/natekspencer/ha-atmo) by Nathan Spencer (MIT).
See `NOTICE`.

Atmotube is a trademark of Atmotube, Inc. This project is not affiliated with or
endorsed by Atmotube, Inc.

## License

MIT
