# Spa Health Checker

Monitors a Gecko-integrated hot tub (Westford Spa) connected via the [ha-gecko-integration](https://github.com/geckoal/ha-gecko-integration). Detects network failures, cloud connectivity issues, and the "zombie" state where entities report normal values but commands time out.

## Checks

| Check | Method | Healthy When |
|-------|--------|-------------|
| Gateway Ping | ICMP ping to in.touch gateway IP (`gateway_host`) | Responds within timeout |
| Connection entity checks | Entity state for each entry in `connection_entities` | `"on"` |
| Staleness | Age of `last_updated` across all entities in `staleness_entities` | ANY entity is fresh (< `staleness_threshold_s`); fails if ALL are stale or `unavailable`/`unknown` |

The checks are config-driven: `connection_entities` accepts a list of binary sensor entity IDs. Check names are derived from the entity ID (e.g. `binary_sensor.westford_spa_overall_connection` becomes "Overall Connection"). Any check can be omitted by removing its config key.

The staleness check is the key zombie detector — the Gecko integration's coordinator polls every 30 seconds, so if no tracked entity has been updated recently, the data path is stale even if connectivity sensors still report "on". Using multiple entities (thermostat, lights, pumps) with OR logic reduces false positives: any one fresh entity keeps the check healthy.

An `unavailable` or `unknown` entity is never fresh. Going `unavailable` stamps `last_updated`, so counting it would hold the check ok for a full `staleness_threshold_s` after the gateway dies — and with one check still passing, the cross-check keeps the spa at warning and auto-repair never starts. With every tracked entity `unavailable`, Staleness is critical at once, and a dead gateway (ping, connection and staleness all failing) is repaired after the configured auto-repair delay.

## Repair

Supports auto-repair via power cycling a smart switch. The repair action:

1. Turns off `repair_switch` (cuts power to the hot tub controller)
2. Waits `repair_power_off_s` (default 60s — a 10s cut proved too short to
   un-wedge an in.touch3 gateway on 2026-08-26; 60s worked)
3. Turns on `repair_switch` and confirms it reports `on` — every 5 s for up
   to 60 s, then one more `turn_on` and another 60 s
   (`shared/switch_power_cycle.py`, shared with the device checkers; see
   `device_checker/README.md` for why). If it still is not on, the attempt
   fails at once with `"<switch> did not turn back on — check the outlet"` (or `"… — the entity is missing from Home Assistant — reload the integration that owns it"`, `"… — the entity is unavailable in Home Assistant — reload the integration that owns it"`, or `"… — the switch could not be read — see the AppDaemon log"`),
   skips the recovery wait, and counts on the backoff ladder like any other
   failed attempt. If the switch reads `on` but never reported `off`, the
   attempt goes ahead; should it then fail, its detail ends
   `(the outlet never reported off — it may not have been power cycled)`
4. Polls health checks every ~5 seconds for up to `repair_recovery_wait_s` of
   wall-clock time (checks included, not just the sleeps), counted from the
   moment the switch is confirmed on
5. Reports success immediately when all checks go green, or failure after timeout

### Repair State Machine

```
idle → pending    (unhealthy for configured duration, auto-repair enabled)
pending → idle    (no longer critical before the deadline, OR cancel_repair command received)
pending → in_progress  (deadline reached, executing power cycle)
in_progress → success  (checks green during recovery polling)
in_progress → failed   (timeout without recovery, or the switch never came back
                        on — next retry scheduled)
failed → in_progress   (backoff retry due, still critical — CrashLoopBackOff)
failed → idle    (checks recover naturally — state clears automatically)
```

### CrashLoopBackOff Retries

A failed repair never ends the episode. The n-th failure schedules retry
n+1 after `delay × 2^(n-1)` minutes (with the default 15m delay:
15m → 30m → 1h → 2h → 4h → 6h cap), capped at `repair_backoff_max_min`
(default 360 = 6h). Retries continue indefinitely at the cap until the spa
recovers. The attempt counter resets on full recovery or manual repair.

### Safety Rules

- **Unknown** status does NOT trigger auto-repair (handles AppDaemon-down case)
- Only sustained **critical** triggers auto-repair. The delay counts from the
  start of the outage, also while auto-repair is off. A cycle that is not
  critical, a partial recovery included, ends it, and the next critical one
  waits a full delay of its own
- After failure, retries follow the capped backoff schedule — never more
  often than scheduled, but never stopping entirely
- Resets to **idle** automatically when all checks pass, or via the manual "Repair" button

## Self-Provisioned Entities

| Entity | Type | Purpose |
|--------|------|---------|
| `input_boolean.spa_health_auto_repair` | Helper | Toggle auto-repair on/off |
| `input_number.spa_health_auto_repair_delay` | Helper | Minutes before auto-repair triggers (1-60) |

## Configuration Reference

```yaml
spa_health_checker:
  module: health_checks.checker_apps.spa_health_checker.spa_health_checker
  class: SpaHealthChecker
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  checker_id: spa                              # Unique ID
  checker_name: Spa                            # Display name on cards
  gateway_host: "192.168.50.122"                # in.touch gateway IP to ping
  connection_entities:                         # Binary sensors to monitor
    - binary_sensor.back_yard_westford_spa_overall_connection
  staleness_entities:                          # Entities for staleness detection (OR logic — any fresh entity passes)
    - climate.back_yard_westford_spa_thermostat_1
    - light.back_yard_westford_spa_light_1
    - light.back_yard_westford_spa_light_2
    - fan.back_yard_westford_spa_pump_1
    - fan.back_yard_westford_spa_pump_2
  staleness_threshold_s: 10800                 # Seconds before all entities are considered stale (3 hours)
  repair_switch: switch.spa_intouch3_switch    # Z-Wave switch controlling spa power
  repair_recovery_wait_s: 420                  # Max wall-clock seconds to wait for recovery after repair (prod; the old sleep-counted 300 ran ~420 s)
  repair_power_off_s: 60                       # Seconds to hold power off during the cycle
  repair_backoff_max_min: 360                  # Backoff cap for repair retries (minutes)
  check_interval_s: 120                        # Check frequency (seconds)
  auto_repair_enabled_default: false           # Seeds the toggle AND is the fallback while the helper is unreadable
  auto_repair_delay_min_default: 15            # Default minutes before auto-repair; seeded the same way, clamped to 1-60
```

> **Backward compatibility**: the legacy `staleness_entity` (single string) is still accepted and is treated as a one-element list. Prefer `staleness_entities` for new configs.

## Commands

The checker listens for relay commands routed by the controller:

| Command | Payload | Description |
|---------|---------|-------------|
| `trigger_repair` | `{"checker_id": "spa"}` | Manually trigger a power-cycle repair |
| `cancel_repair` | `{"checker_id": "spa"}` | Cancel a pending auto-repair (returns to idle) |

## Dependencies

- `providers/ha_provisioner` — creates HA helpers on startup
- `shared/check_utils` — `ping_check()` for gateway ICMP ping
- `shared/auto_repair_config` — `AutoRepairConfigMixin`: the auto-repair toggle/delay helpers
- `shared/switch_power_cycle` — `power_cycle_switch()`: the off / wait / on + confirm sequence, `switch_not_on_detail()` and `with_note()` for the repair detail
