# ha_update_metrics

Publishes what Home Assistant knows about waiting updates, its own backup and device firmware as Prometheus metrics. It only reads. It installs nothing, skips nothing and notifies nobody.

## How it works

1. 120 seconds after the app starts, and then every 10 minutes, it asks Home Assistant to render one template (`POST /api/template`). The answer holds all five sources, so all numbers are of the same moment.
2. Each source becomes a set of series. If a source cannot be read, its series are removed and `source_readable` says 0 for it. The other sources are not affected. When the app stops, which AppDaemon also does while Home Assistant is away, all sources become unreadable and only the time of the last answer stays.
3. The series go to the exporter in `providers/metrics`, which already serves `/metrics` on port 9100.

**A zero is always a real zero.** A value that cannot be read has no series. An empty answer, such as no update entities at all, counts as unreadable, because an integration that is not loaded looks the same.

This is not a health checker. It has no `checker_id`, no tile on the health card and no part in the overall status, and it cannot page.

## Series

All names start with `appdaemon_health_custom_`, and all series carry `checker_id="ha_updates"`.

| Metric | Labels | Meaning |
|--------|--------|---------|
| `updates_pending` | `integration` | Update entities that are `on`. No series when none of the integration's entities can be read |
| `update_entities` | `integration` | How many update entities exist |
| `update_entities_unavailable` | `integration` | How many of them are neither `on` nor `off` |
| `update_pending_info` | `entity_id`, `integration`, `installed_version`, `latest_version` | Always 1. Exists only while the update waits |
| `backup_last_success_timestamp_seconds` | | When the last automatic backup succeeded |
| `zwave_nodes` | `status` = `alive`, `asleep`, `awake`, `dead`, `unavailable` | Z-Wave nodes by status |
| `zigbee_firmware_queue` | `kind` = `remaining`, `installing`, `retrying`, `no_image` | The queue of `zigbee_ota`. `remaining` includes the devices that install or retry, so do not add the kinds up |
| `zigbee_firmware_devices` | | Zigbee devices that the queue knows |
| `zigbee_firmware_paused` | | 1 while the queue is paused |
| `esphome_device_info` | `device`, `version`, `project_version` | Always 1. `version` is the ESPHome version the device runs. `project_version` is set for firmware with a version of its own |
| `esphome_devices` | | How many ESPHome devices Home Assistant has |
| `esphome_devices_unreadable` | | How many of them have no version that can be read |
| `source_readable` | `source` = `updates`, `backup`, `zwave`, `zigbee`, `esphome` | 1 when the source was read, 0 when not |
| `last_read_timestamp_seconds` | | When Home Assistant last answered. Stays at the old time while it does not. No series before the first answer |

**Limit.** `update_pending_info` and `esphome_device_info` have at most `max_listed` series each, 50 by default. The counts stay complete, so `sum(updates_pending)` above `count(update_pending_info)` shows that the list is cut. Version labels are cut at 64 characters. The other metrics have three series per integration with update entities, and 20 more.

Useful queries:

```promql
sum by (integration) (appdaemon_health_custom_updates_pending)
time() - appdaemon_health_custom_backup_last_success_timestamp_seconds
time() - appdaemon_health_custom_last_read_timestamp_seconds   # grows when the app has stopped
appdaemon_health_custom_source_readable == 0
```

## What it does not show

- **Skipped updates.** Home Assistant reports a skipped update as `off`, so it does not count as waiting.
- **The newest ESPHome version.** Home Assistant has no update entities for ESPHome here, and the app does not ask the ESPHome dashboard.
- **A stopped `zigbee_ota`.** Home Assistant keeps the last state of its sensor, so the queue then shows old numbers.

## Dependencies

- `providers/metrics` holds the series. `health_check_controller` starts the server, so without it (or with `metrics_enabled: false` there) nothing is served.
- The HASS plugin's `render_template`, with its own login and its limit of 10 seconds. The app needs no address and no token.

## Self-provisioned entities

None.

## Associated card

None.

## Config reference

```yaml
ha_update_metrics:
  module: ha_update_metrics.ha_update_metrics
  class: HaUpdateMetrics
```

| Key | Default | Meaning |
|-----|---------|---------|
| `metrics_id` | `ha_updates` | The `checker_id` label. Must differ from every checker's id |
| `read_interval_s` | `600` | Time between two reads |
| `first_read_delay_s` | `120` | Wait after the app starts. Right after a restart of Home Assistant many update entities still read `unknown` |
| `max_listed` | `50` | Limit for each of the two lists above |
| `backup_entity` | `sensor.backup_last_successful_automatic_backup` | Sensor with the time of the last automatic backup |
| `zigbee_queue_entity` | `sensor.zigbee_ota_orchestrator` | Status sensor of `zigbee_ota` |

## Manual setup required

None.

## Upstream/downstream dependencies

- Reads the sensor of `zigbee_ota`. Without it, only the Zigbee series are missing.
- No app depends on this one.
