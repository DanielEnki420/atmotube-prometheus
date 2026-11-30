# Changelog

## 0.1.6 — 2026-11-30

Hardening after an independent audit. The report, with every finding,
whether it was confirmed, and its regression test, is in
[`docs/audit-v0.1.6.md`](docs/audit-v0.1.6.md).

### Fixed

- **BlueZ `InProgress` after an aborted scan.** A scan that timed out could
  leave its discovery open inside BlueZ; every later scan then failed with
  `org.bluez.Error.InProgress` and no readings came in until a manual restart
  (5.5 hours on the author's Pi on 30 November 2026). The exporter now exits
  after `ATMOTUBE_INPROGRESS_EXIT_AFTER` (3) of these in a row; systemd restarts
  it, and a new process has no open discovery.
- **Delivery and alert state are separate.** `atmotube_alert_active` now
  shows the alert state even if the notify command fails. Until 0.1.5 it only
  changed once a message got through, so with Telegram down the dashboard
  showed "no alert" during bad air. *Behaviour change for anything that read
  it as "delivered"; use `atmotube_alert_announced` for that.*
- **No alert from one stale reading.** Minimum durations are measured between
  readings. One PM reading, still "fresh" for up to 30 minutes, used to fire
  the PM2.5 alert after 10 minutes (and one battery reading the battery
  alert after 5).
- **Air quality score while VOC warms up.** `atmotube_air_quality_score` is
  left out while `atmotube_voc_ready` is 0.
- **Configuration checks.** `nan`, `inf`, negative and out-of-range numbers
  fall back to the default, and so do contradicting threshold pairs. Before,
  `nan` was accepted and made that alert impossible to fire. Quiet hours
  outside 0–24 are ignored. The hard deadline is never shorter than a healthy
  round.
- **Monotonic clock** for every internal interval (GATT spacing, ages, alert
  durations). Exported timestamps stay Unix time.

### Added

- Metrics: `atmotube_threshold_exceeded`, `atmotube_alert_announced`,
  `atmotube_alert_notification_pending`, `atmotube_notifications_total{kind,result}`,
  `atmotube_scan_failures_total{reason}`, `atmotube_start_time_seconds`,
  `atmotube_max_age_seconds{kind}`, `atmotube_voc_gatt_unvalidated`.
  All existing metric names and labels are unchanged.
- Rules: `AtmotubeNoPMReadings`, `AtmotubeMetricsMissing`,
  `AtmotubeScrapeTargetDown`, `AtmotubeBluetoothDown`,
  `AtmotubeNotificationsFailing`, each with a firing and a quiet test case.
- Panel *Alert notifications per hour* in both dashboards.
- Tests: `tests/test_hardening.py` (regression tests, each one red against
  0.1.5), `tests/test_real_bleak.py` (the stubs against the real bleak),
  `tests/test_perses_live.py` with `tests/perses-live.sh` (a throwaway Perses),
  `tests/sample_metrics.py` for `promtool check metrics`. CI runs the suite on
  ARM64 with bleak 0.22.3 and the newest bleak.
- `deploy/atmotube.env.example` now lists every setting, including the three
  hang-guard settings 0.1.5 had only in the README.

### Unchanged

No new runtime dependency (bleak only).

## 0.1.5 and earlier

See the git history and the README sections marked with their version.
