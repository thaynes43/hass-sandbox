# Battery Checker

## Overview

A health checker that monitors battery levels across battery-powered devices and warns before batteries die. Uses a base `BatteryChecker` class that can be instantiated multiple times with different configs for different device groups.

A separate `UpsChecker` handles UPS-specific monitoring (battery charge + load utilization) since UPS devices have different health semantics than simple battery devices.

## Battery Device Audit (2026-03-25)

### Summary

- **Total battery-level sensor entities found**: 73
- **Integrations represented**: Z-Wave JS, Hunter Douglas PowerView, Airthings, Schlage, UniFi Protect, Mobile App (iOS), NUT (UPS), Zigbee2MQTT, Generac

### Devices Needing Immediate Attention

| Entity ID | Friendly Name | Level | Integration |
|-----------|--------------|-------|-------------|
| `sensor.primary_bedroom_wave_plus_battery` | Primary Bedroom Wave Plus | 0% | Airthings |
| `sensor.primary_bathroom_battery` | Primary Bathroom | 1% | Airthings |
| `sensor.front_door_lock_battery` | Front Door Lock | 4% | Schlage |
| `sensor.shed_temperature_sensor_battery_level` | Shed Temperature Sensor | 16% | Z-Wave JS |
| `sensor.upstairs_cloffice_temperature_sensor_01_battery_level` | Cloffice Temperature Sensor | 34% | Z-Wave JS |
| `sensor.cigar_humidity_sensor_01_battery_level` | Tupperdor 01 | 35% | Z-Wave JS |

## Checker Architecture

### BatteryChecker (base class)

Config-driven checker that monitors a list of battery percentage entities. Each instance can have its own warning/critical thresholds and dependency.

**Config pattern**:
```yaml
zwave_battery_checker_dev:
  module: health_checks.checker_apps.battery_checker.battery_checker
  class: BatteryChecker
  checker_id: zwave_batteries
  checker_name: Z-Wave Batteries
  check_interval_s: 300
  warning_threshold: 20
  critical_threshold: 10
  health_dependencies:
    - checker_id: zwave
  entity_patterns:
    - include: "sensor\\..*_battery_level$"
    - exclude: ".*iphone.*"
    - exclude: ".*ipad.*"
    - exclude: ".*unifi_display.*"
```

`entity_patterns` is a list of regex rules evaluated in order against entity IDs (via `re.search`, so substring matching). `include` adds matches to the monitored set; `exclude` removes them. This lets broad-include rules auto-enroll new devices while still filtering out known noisy entities (e.g. mobile_app/companion phones and tablets that share the `_battery_level` suffix with Z-Wave sensors). Each matched entity becomes a check named after its friendly name.

Status logic:
- `level > warning_threshold` → ok
- `warning_threshold >= level > critical_threshold` → warning
- `level <= critical_threshold` → critical
- Entity unavailable / unknown / missing / unreadable → **unknown** (never
  critical). A missing reading is *no data*, not a low battery, so it never
  pages: an integration/connectivity blip that drops a whole battery group
  at once would otherwise false-page as dead batteries (the entity goes
  straight to `unavailable` without ever reporting a low percentage). A
  genuine battery drains gradually and trips the warning/critical numeric
  thresholds *before* the device drops off; a device that goes straight to
  unavailable is a connectivity failure owned by that integration's own
  health checker.

#### Per-entity threshold overrides (opt-in)

Some models report a percentage that is not linear in remaining life. The
Airthings Wave Mini is the motivating case: it drifts 1-2 points a month down
to about 65%, then falls to 0 within about five weeks and goes dark (Primary
Bathroom unit, Nov-Dec 2025: `64 → 39 → 28 → 11 → 0`). A group-wide 20%
warning fires about two weeks before such a unit dies. Airthings publishes no
low-battery percentage for its consumer Wave devices; its Business devices flag
low battery below 15%, far too late for the Wave Mini's drop-off.
`threshold_overrides` gives matching entities their own thresholds inside the
same checker:

```yaml
  threshold_overrides:
    - include: "sensor\\.(basement_wave_mini|laundry_room_wave_mini)_battery$"
      warning_threshold: 70
      critical_threshold: 25
```

`include` is a regex (`re.search`) on the entity ID. The first matching
override wins. An override that leaves out one threshold inherits the
checker's default for it. An override whose `critical_threshold` is above its
`warning_threshold` is ignored with a WARNING, because a transposed pair would
page for every healthy reading. The disconnect-aware baseline uses the
entity's own `critical_threshold`.

#### Stale-reading detection (opt-in)

A cloud-polled integration (Airthings) keeps serving a device's last sample
after the device drops off, battery included. The Primary Bathroom Wave Mini
read 96% and 42% RH unchanged from 2026-07 while offline, and the checker
said ok. The battery value cannot show this on its own because it
legitimately sits flat for weeks, so the device's own sibling sensors are the
freshness signal. The sibling IDs are the battery entity ID with `_battery`
or `_battery_level` removed, plus each suffix. When none of them has changed
within `stale_after_h`, an ok reading becomes **warning** ("offline? no new
reading for 8d (temperature/humidity unchanged); 96% is its last sample"). A
warning or critical reading keeps its status and gets the same note added.
A missing or unreadable timestamp never counts as stale; the checker logs a
WARNING once per entity that the check is inert. An HA restart resets
`last_changed`, so a stale device is re-flagged `stale_after_h` after a restart.

| Option | Default | Meaning |
|--------|---------|---------|
| `stale_after_h` | `0` (off) | Hours without a change in any sibling before the reading is stale. |
| `freshness_sibling_suffixes` | `[]` | Suffixes appended to the device's entity-ID stem, e.g. `[_temperature, _humidity]`. Siblings that don't exist are skipped; a device with none logs a WARNING at discovery and is not stale-checked. |

#### Disconnect-aware guard (opt-in)

Some battery sensors report a physically-impossible reading when the device
loses its link to a hub/gateway rather than when the battery is actually low.
Hunter Douglas PowerView G3 shades are the motivating case: on an RF/gateway
disconnect the shade reports **0%**, and a flapping gateway makes it bounce
`100% ↔ 0%` many times an hour. A real battery never loses 40+ percentage
points between two consecutive readings, so treating that 0% as "critical low
battery" produces false pages for a condition a human can't fix by charging.

When `disconnect_aware: true`, an **implausible drop** — the last healthy
reading was `>= disconnect_healthy_floor` and the current reading is
`<= critical_threshold` — is reported as **warning** (UI-only, no page) with a
`shade unreachable (was N%, now M%) — dead battery or RF fault` detail,
instead of `critical`. A genuine gradual decline (the last healthy reading was
already below the floor) still pages `critical` as normal. The checker tracks
the last healthy reading per entity, seeded from the current state at startup;
a cold start never fabricates a baseline from a low reading.

| Option | Default | Meaning |
|--------|---------|---------|
| `disconnect_aware` | `false` | Enable the guard. Off by default so unrelated battery groups are unchanged. |
| `disconnect_healthy_floor` | `40` | The last-healthy reading must be at or above this (%) for a drop to count as a suspected disconnect rather than a real low battery. |
| `disconnect_low_threshold` | `critical_threshold` | Only readings at/below this (%) can be attributed to a disconnect. Set it below `critical_threshold` when the integration reports discrete bands and only the bottom band is an RF artifact — on G3 (`100/50/20/0`) a `20` is always a genuine measurement, so `shade_batteries` keys this at `5`. |

The per-shade warning here is the canonical surface for a single unreachable
shade (dead battery or RF fault). Paging and remediation for an actual
*gateway* outage are owned by the dedicated
[`shade_gateway_checker`](../shade_gateway_checker/README.md), which probes the
gateways directly (ping + REST API) and only power-cycles the PoE port on
gateway-level evidence — a confirmed probe failure or multiple shades dropping
together. `shade_battery_checker` sets `disconnect_aware: true`; the other
battery groups leave it off.

```yaml
shade_battery_checker:
  # ...
  warning_threshold: 50    # G3 50-band → recharge in the coming weeks
  critical_threshold: 20   # G3 20-band → charge now (pages)
  disconnect_aware: true
  disconnect_healthy_floor: 40
  disconnect_low_threshold: 5   # only a 0 can be an RF artifact
  refresh_time: "12:30:00"
```

#### Daily battery refresh sweep (opt-in)

PowerView G3 hubs **never re-measure shade batteries on their own**: the HA
integration's 60s coordinator poll serves the hub's cached value, and only an
explicit `homeassistant.update_entity` on the battery sensor triggers a real
re-measure (`shade.refresh_battery()`). Without that, every shade serves a
stale band forever — observed 2026-08-26: 90 days of Prometheus history
contained nothing but `100`s until the First Floor Bathroom shade cliff-dropped
straight to `0` with zero warning, because it silently passed through the `50`
and `20` bands while HA kept reporting the stale `100`.

When `refresh_time` is set (e.g. `"12:30:00"`), the checker sweeps all
discovered entities with `homeassistant.update_entity` once a day, in staggered
batches so the hub's radio queue stays shallow. Each refresh wakes the shade's
radio, so keep this daily — not per check cycle.

| Option | Default | Meaning |
|--------|---------|---------|
| `refresh_time` | unset (off) | Local time of day for the daily sweep. |
| `refresh_batch_size` | `6` | Entities per `update_entity` call. |
| `refresh_batch_spacing_s` | `20` | Seconds between batches. |

### UpsChecker (separate class)

Monitors UPS devices with two check types per UPS:
1. **Battery Charge** — percentage, warning at 90% (any discharge is concerning), critical at 50%
2. **Load Utilization** — percentage, warning at 90%, critical at 100%

**Config pattern**:
```yaml
ups_checker_dev:
  module: health_checks.checker_apps.battery_checker.ups_checker
  class: UpsChecker
  checker_id: ups
  checker_name: UPS
  check_interval_s: 120
  ups_devices:
    - name: APC 2700W
      battery_entity: sensor.apc_2700w_battery_charge
      load_entity: sensor.apc_2700w_load
      battery_warning: 90
      battery_critical: 50
      load_warning: 90
      load_critical: 100
    - name: APC 900W
      battery_entity: sensor.apc_900w_01_battery_charge
      load_entity: sensor.apc_900w_01_load
      battery_warning: 90
      battery_critical: 50
      load_warning: 90
      load_critical: 100

  alerting:
    conditions:
      physical:
        alertname: UPSUnhealthy
        labels:
          scope: host
      technical:
        alertname: UPSTelemetryFailure
```

## Alert Ownership

The six `BatteryChecker` instances and `UpsChecker` can use the fixed physical/technical Alertmanager conditions without adding a dashboard tile. A parsed battery percentage outside its threshold is physical. Missing, malformed, or non-finite battery telemetry remains `unknown` and does not page, preserving the existing rule that an integration outage is owned by the integration health check.

For the UPS, a parsed charge or load threshold failure is physical; unreadable or non-finite charge/load telemetry is critical and technical. Physical alerts use `scope: host`, which the installed responder skips. Technical alerts have no scope and remain responder eligible. The original `checker_id` continues to select its Alertmanager gate: UPS physical and technical critical failures both use its immediate (`0`) override. See [Alertmanager Bridge](../../README.md#alertmanager-bridge) for the condition schema, independent recovery behavior, and mute semantics.

## Planned Checker Instances

### 1. `zwave_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 27 Z-Wave JS battery sensors
- **Dependency**: `zwave`
- **Thresholds**: Warning 20%, Critical 10%

### 2. `shade_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 22 Hunter Douglas PowerView shade batteries
- **Dependency**: None
- **Thresholds**: Warning 25%, Critical 5%
- **Note**: Shades report battery in coarse steps (100→50→25→10→5→0), not smooth decrements. These thresholds account for that behavior.

### 3. `lock_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 4 Schlage lock batteries
- **Dependency**: `cloud` (Schlage cloud integration)
- **Thresholds**: Warning 25%, Critical 10%

### 4. `airthings_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 5 Airthings battery sensors. `sensor.primary_bathroom_battery` (a Wave Mini) is excluded since 2026-12-13: its reported level collapsed twice on fresh cells while the unit kept working, so the reading is not trusted (OP1126)
- **Dependency**: None
- **Thresholds**: Warning 20%, Critical 5%; the two monitored Wave Minis (Basement, Laundry Room) use Warning 70%, Critical 25% via `threshold_overrides`
- **Stale readings**: `stale_after_h: 24` with `_temperature`/`_humidity` siblings, so a unit that went offline shows as a warning instead of its last battery sample

### 5. `protect_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 4 UniFi Protect USL Entry sensors
- **Dependency**: None
- **Thresholds**: Warning 20%, Critical 10%

### 6. `zigbee_battery_checker`
- **Class**: BatteryChecker
- **Entities**: 3 Zigbee2MQTT battery sensors
- **Dependency**: `zigbee`
- **Thresholds**: Warning 20%, Critical 10%

### 7. `ups_checker`
- **Class**: UpsChecker
- **Entities**: 2 NUT UPS devices (charge + load per device)
- **Dependency**: None
- **Battery thresholds**: Warning 90% (any discharge is concerning), Critical 50%
- **Load thresholds**: Warning 90%, Critical 100%+

### Not Included

- **Mobile App entities** (phones, tablets, UniFi displays): Personal devices that fluctuate by design. Low-battery alerts would be noisy.
- **Generac generator**: Voltage-based (13.5V), not percentage. Separate concern from UPS monitoring — may get its own checker later.

## Entity Lists by Instance

### Z-Wave Batteries (27 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.basement_movie_room_wall_remote_battery_level` | Movie Room Wall Remote |
| `sensor.server_room_temperature_sensor_01_battery_level` | Server Room Temp |
| `sensor.upstairs_cloffice_temperature_sensor_01_battery_level` | Cloffice Temp |
| `sensor.cigar_humidity_sensor_01_battery_level` | Tupperdor 01 |
| `sensor.cigar_humidity_sensor_02_battery_level` | Tupperdor 02 |
| `sensor.cigar_humidity_sensor_03_battery_level` | Jar 01 |
| `sensor.cigar_humidity_sensor_04_battery_level` | Jar 02 |
| `sensor.cigar_humidity_sensor_05_battery_level` | Boveda |
| `sensor.cigar_humidity_sensor_06_battery_level` | Tupperdor 03 |
| `sensor.cigar_humidity_sensor_07_battery_level` | Tupperdor 04 |
| `sensor.upstairs_laundry_range_extender_battery_level` | Laundry Range Extender |
| `sensor.garage_range_extender_battery_level` | Garage Range Extender |
| `sensor.basement_rumpus_range_extender_battery_level` | Rumpus Range Extender |
| `sensor.shed_extender_battery_level` | Shed Extender |
| `sensor.shed_temperature_sensor_battery_level` | Shed Temp |
| `sensor.basement_storage_trap_leak_sensor_battery_level` | Storage Trap Leak |
| `sensor.basement_storage_sump_pump_leak_sensor_battery_level` | Sump Pump Leak |
| `sensor.basement_storage_open_closed_sensor_battery_level` | Storage Open/Close |
| `sensor.basement_movie_room_water_meter_leak_sensor_battery_level` | Movie Room Water Leak |
| `sensor.basement_server_room_water_main_leak_sensor_battery_level` | Server Room Water Main Leak |
| `sensor.basement_server_room_ac_leak_sensor_battery_level` | Server Room AC Leak |
| `sensor.shed_door_open_closed_sensor_battery_level` | Shed Door Open/Close |
| `sensor.shed_indoor_motion_sensor_battery_level` | Shed Motion |
| `sensor.upstairs_primary_closet_open_closed_sensor_battery_level` | Primary Closet Open/Close |
| `sensor.basement_hallway_qsensor_battery_level` | Hallway Q-Sensor |
| `sensor.basement_concessions_qsensor_battery_level` | Concessions Q-Sensor |
| `sensor.basement_rumpus_room_wall_remote_battery_level` | Rumpus Wall Remote |
| `sensor.basement_sump_pump_shock_sensor_battery_level` | Sump Pump Shock |
| `sensor.basement_ejector_pump_shock_sensor_battery_level` | Ejector Pump Shock |

### Shade Batteries (22 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.kitchen_shade_battery` | Kitchen |
| `sensor.livingroom_backyard_shade_1_battery` | Living Room Backyard 1 |
| `sensor.livingroom_backyard_shade_2_battery` | Living Room Backyard 2 |
| `sensor.livingroom_side_yard_shade_1_battery` | Living Room Side Yard 1 |
| `sensor.livingroom_side_yard_shade_2_battery` | Living Room Side Yard 2 |
| `sensor.livingroom_front_yard_shade_battery` | Living Room Front Yard |
| `sensor.dining_room_shade_1_battery` | Dining Room 1 |
| `sensor.dining_room_shade_2_battery` | Dining Room 2 |
| `sensor.study_shade_1_battery` | Study 1 |
| `sensor.study_shade_2_battery` | Study 2 |
| `sensor.first_floor_bathroom_shade_battery` | First Floor Bathroom |
| `sensor.primary_bedroom_front_shade_battery` | Primary Bedroom Front |
| `sensor.primary_bedroom_side_shade_battery` | Primary Bedroom Side |
| `sensor.primary_bathroom_shade_battery` | Primary Bathroom |
| `sensor.kids_bathroom_shade_battery` | Kids Bathroom |
| `sensor.blue_room_shade_1_battery` | Blue Room 1 |
| `sensor.blue_room_shade_2_battery` | Blue Room 2 |
| `sensor.white_room_shade_1_battery` | White Room 1 |
| `sensor.white_room_shade_2_battery` | White Room 2 |
| `sensor.pink_room_shade_1_battery` | Pink Room 1 |
| `sensor.pink_room_shade_2_battery` | Pink Room 2 |
| `sensor.cloffice_shade_battery` | Cloffice |

### Lock Batteries (4 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.bulkhead_lock_battery` | Bulkhead |
| `sensor.front_door_lock_battery` | Front Door |
| `sensor.side_door_lock_battery` | Side Door |
| `sensor.mudroom_door_lock_battery` | Mudroom |

### Airthings Batteries (5 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.livingroom_view_plus_battery` | Living Room View Plus |
| `sensor.basement_view_radon_battery` | Basement View Radon |
| `sensor.primary_bedroom_wave_plus_battery` | Primary Bedroom Wave Plus |
| `sensor.basement_wave_mini_battery` | Basement Wave Mini |
| `sensor.laundry_room_wave_mini_battery` | Laundry Room Wave Mini |

### UniFi Protect Batteries (4 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.usl_entry_battery_3` | Front Door |
| `sensor.usl_entry_battery_2` | Garage Side Door |
| `sensor.kitchen_slider_usl_entry_battery` | Kitchen Slider |
| `sensor.usl_entry_battery` | Basement Bulkhead |

### Zigbee Batteries (3 sensors)

| Entity ID | Name |
|-----------|------|
| `sensor.basement_rumpus_aqara_fp300_presence_battery` | Rumpus FP300 Presence |
| `sensor.basement_aqara_w100_01_battery` | MON1800 |
| `sensor.basement_aqara_w100_02_battery` | MA50 |

### UPS Devices (2 devices, 2 checks each)

| Battery Entity | Load Entity | Name |
|---------------|-------------|------|
| `sensor.apc_2700w_battery_charge` | `sensor.apc_2700w_load` | APC 2700W |
| `sensor.apc_900w_01_battery_charge` | `sensor.apc_900w_01_load` | APC 900W |
