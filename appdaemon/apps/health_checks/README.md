# Health Checks

System health monitoring for the Home Assistant dashboard. Provides visibility into AppDaemon backend status, network protocol stack health (Zigbee, Z-Wave — with rate-limited ESPHome software-restart repair for the Z-Wave TCP serial bridge), MQTT broker and device health, environmental sensor monitoring, device health (Spa, fans, the printer, the Movie Room Sonos Port) with optional auto-repair capability, PowerView shade gateway RF-disconnect detection (with auto power-cycle repair), the UniFi Protect camera event stream (with config-entry-reload auto-heal), the ComfyUI image-generation service, and the Proxmox server `pve04` (with a power cycle by strict rules). Critical checker failures can page the phone via the cluster's Alertmanager (see [Alertmanager Bridge](#alertmanager-bridge)).

## Architecture

```
┌──────────────────────────┐      HA Events       ┌─────────────────────────┐
│  NetworkProtocolChecker  │ ──────────────────▶   │  HealthCheckController  │
│  (Zigbee instance)       │  register_checker     │                         │
│                          │  report_status        │  Provisions:            │
├──────────────────────────┤                       │  - input_datetime       │
│  RepairableNetwork-      │ ──────────────────▶   │    .appdaemon_heartbeat │
│  ProtocolChecker         │  + repair_state       │  - script               │
│  (Z-Wave instance,       │                       │    .health_check_relay  │
│   supports_repair: true) │                       │                         │
│  ◀── health_check_repair_zwave ──                │                         │
├──────────────────────────┤                       │                         │
│  MqttBrokerChecker       │ ──────────────────▶   │  Resolves dependencies: │
│                          │                       │  (published view only)  │
├──────────────────────────┤                       │                         │
│  MqttDeviceChecker       │ ──────────────────▶   │  Routes repair cmds:    │
│  (depends: mqtt_broker)  │  + dependencies       │  start_repair           │
├──────────────────────────┤                       │  update_repair_config   │
│  TempHumidityChecker     │ ──────────────────▶   │                         │
│                          │  + dependencies       │                         │
├──────────────────────────┤                       │                         │
│  SpaHealthChecker        │ ──────────────────▶   │  Publishes:             │
│  (supports_repair: true) │  + repair_state       │  - sensor               │
│                          │                       │    .health_check_status │
│  ◀── health_check_repair_spa ──                  │                         │
├──────────────────────────┤                       │                         │
│  ShadeGatewayChecker     │ ──────────────────▶   │  Mirrors to             │
│  (supports_repair: true) │  + alerting            │  Alertmanager:          │
│  ◀── health_check_repair_shade_gateway ──         │                         │
├──────────────────────────┤                       │                         │
│  ProtectHealthChecker    │ ──────────────────▶   │  Mirrors to             │
│  (supports_repair: true) │  + alerting           │  Alertmanager (when     │
│                          │                       │  URL env pointer set):  │
│  ◀── health_check_repair_protect ──              │  critical → page        │
├──────────────────────────┤                       │  warning  → UI only     │
│  ImageGenHealthChecker   │ ──────────────────▶   │  ok       → resolve     │
│  (page-only, no repair)  │  + alerting           │                         │
├──────────────────────────┤                       │                         │
│  ProxmoxHostChecker      │ ──────────────────▶   │                         │
│  (supports_repair: true) │  + repair_state       │                         │
│  ◀── health_check_repair_pve04 ──                │                         │
└──────────────────────────┘                       │                         │
                                                   │                         │
     ◀── health_check_controller_ready ──          │                         │
     ◀── health_check_recheck ───────────          └─────────────────────────┘
                                                              │
                                                              ▼
                                                   ┌─────────────────────────┐
                                                   │  Custom Lovelace Cards  │
                                                   │  health-check-card.js   │
                                                   │  health-check-detail    │
                                                   │    -card.js             │
                                                   └─────────────────────────┘
```

## How It Works

### Event-Based Decoupling

Checker apps communicate with the controller **exclusively via HA events** — never `get_app()`. This allows:

- The controller to run in production Kubernetes while new checkers are developed on a laptop
- Independent restart and lifecycle management
- Easy addition of new checker types without modifying the controller

### Heartbeat Mechanism

The controller updates `input_datetime.appdaemon_heartbeat` every 60 seconds. The custom card computes staleness client-side by comparing the timestamp against `Date.now()`. If stale > 180s, the card shows AppDaemon as offline — **no HA automation or template sensor needed**.

### Generic Protocol Checker

`NetworkProtocolChecker` is a single class instantiated per-protocol via `apps.yaml` config. Each instance performs three checks:

1. **Entity state** — verify an HA entity matches an expected healthy state
2. **Radio ping** — ICMP ping a PoE radio/coordinator hostname
3. **Web UI** — HTTP GET a management web interface URL

Adding a new protocol (e.g. Thread) requires only a new `apps.yaml` entry — no code changes.

`RepairableNetworkProtocolChecker` extends `NetworkProtocolChecker` with rate-limited auto-repair for radios reached over a **TCP serial bridge** (the TubesZB ESP32 boards running ESPHome), used by the `zwave` instance. The ESP32 stream server accepts exactly one client and never notices when that client dies, so a dropped TCP session wedges the protocol while the radio still answers ICMP and the ESPHome "serial connected" sensor stays on — on 2026-09-09 every Z-Wave entity sat `unavailable` for 4h20m without paging, because the partial-failure cross-check downgraded the lone integration failure to `warning`. Restarting the zwave-js pod does not help; the fix is an ESPHome **software** restart of the board. While the controller reads `jammed`, it also pings a mains-powered node (`jam_ping_nodes`): the driver can wait for itself after a jam, one ordinary message ends that, and a restart does not. The pings run beside the restart ladder and delay neither a restart nor a page — see `network_protocol_checker/README.md`. The only action this class ever takes on the board is a single `button/press` on that restart button — the board must **never** be power-cycled (PoE or otherwise); that destroyed a previous dongle. Every restart passes hard gates enforced in code: the stale-client signature (integration unhealthy *while* the radio still pings, optionally confirmed by `repair_serial_connected_entity`), a dwell (`auto_repair_delay_min_default`, always re-served in full after an AppDaemon start), a minimum interval, a rolling 24h cap, a post-action quiet period, and exactly one action per evaluation — and manual repair skips only the dwell, never the rate limits. Attempt timestamps are persisted to `input_text.<checker_id>_health_repair_attempts` and re-seeded from it on startup, so a deploy landing mid-outage resumes the ladder instead of resetting it — deliberately not read back from `sensor.health_check_status`, which the controller republishes as `checkers: {}` at its own startup and would race away. Once the 24h cap is spent the checker stops repairing and forces the integration check back to `critical`, bypassing the cross-check downgrade so Alertmanager pages.

### Spa Health Checker

`SpaHealthChecker` monitors a Gecko-integrated hot tub with four checks and optional auto-repair via power cycling. See `spa_health_checker/README.md` for details.

### Fan Health Checker

`FanHealthChecker` monitors all Modern Forms ceiling fans as a single checker (2 checks per fan). Supports per-fan repair via `script.zen32_hard_reset`; a fan with no ZEN32 (the outdoor Pavilion fan) is monitor-only. The Pavilion fan is powered off over the winter and commented out of `apps-prod.yaml` (since 2026-10-27). See `fan_health_checker/README.md` for details.

### Basic Device Checker

`BasicDeviceChecker` is a generic, config-driven checker for any device needing entity state monitoring and an optional IP ping. No repair support. See `device_checker/README.md` for details.

`RepairableDeviceChecker` extends it with a smart-switch power-cycle repair, used by the `printer` and `movie_room_sonos` instances. `movie_room_sonos` watches the Movie Room Sonos Port by ping alone — deliberately no entity checks, so a Music Assistant restart (which takes `media_player.movie_room` unavailable) can never power-cycle it — and repairs it by power-cycling UniFi PDU Hi-Density outlet 21, auto-repair on by default after a 10-minute dwell. Every power cycle goes through `shared/switch_power_cycle.py`: after `turn_on` the switch must report `on` before the recovery wait starts, with one retry, and a switch that never comes back fails the repair immediately (`"<switch> did not turn back on — check the outlet"`) instead of leaving the device unpowered. `RepairableDeviceGroupChecker` and `SpaHealthChecker` use the same helper.

### Device Group Checker

`DeviceGroupChecker` monitors multiple devices as a single checker. Each device can have one or more entity checks and an optional IP ping. Check names are prefixed with the device name (e.g. "Movie Room Status", "Movie Room Ping"). No repair support.

`RepairableDeviceGroupChecker` extends `DeviceGroupChecker` with per-device repair via smart switch power cycling. Each device can have its own `repair_switch`, or all devices can share a top-level switch. Per-device repair state is tracked and reported via `device_repairs` in the repair_state payload. See `device_group_checker/README.md` for details.

### MQTT Broker Checker

`MqttBrokerChecker` verifies AppDaemon can communicate with the MQTT broker by performing a publish/subscribe round-trip ping test. Publishes a JSON message with a unique nonce to a configurable topic, then listens for the message to come back. Reports **ok** with round-trip latency on success, or **critical** on timeout. See `mqtt_broker_checker/README.md` for details.

### MQTT Device Checker

`MqttDeviceChecker` monitors devices via both HA entity state and MQTT message timestamps. Discovers entities using configurable regex patterns and creates two checks per device: a State check and an MQTT check. Cross-check logic is symmetric: if only one check fails it is downgraded to **warning**; both must fail for **critical**. MQTT checks can declare a dependency on a protocol checker (e.g. Zigbee) so they show as **unknown** when the protocol itself is down. See `mqtt_device_checker/README.md` for details.

**After an AppDaemon restart it starts `unknown`, and the overall status with it, by design.** A device's MQTT check is `unknown` ("no MQTT data yet") until the checker hears a message from it after startup. Retained messages delivered in the first 5 s of the subscribe are skipped, so a restart can't mask a device that stopped reporting. The overall `sensor.health_check_status` is `unknown` while any checker is `unknown` and none is bad, so it reads `unknown` for about 30–35 min after every restart (observed 2026-09-26/27/28) until the `*_lights` instances have heard from every device. `unknown` never pages. The one exception in that window: the downgrade needs the *other* check healthy, so a device whose HA state read fails is **critical**, not warning, until its MQTT check leaves `unknown`. Agents verifying a deploy read the checker they changed instead (`.agents/rules/git-workflow.md` step 6).

### Temp/Humidity Checker

`TempHumidityChecker` monitors environmental sensors with configurable warning and critical thresholds. Supports temperature, humidity, or both sensor types. Each sensor can have per-sensor threshold overrides and can declare a dependency on another checker. See `temp_humidity_checker/README.md` for details.

### Shade Gateway Checker

`ShadeGatewayChecker` owns gateway-wide RF-disconnect detection for all PowerView shade batteries, separate from the plain-threshold `shade_batteries` `BatteryChecker` instance. PowerView G3 shades report `0%` battery when they lose their RF link to the gateway, not only when the battery is genuinely dead — a disconnected gateway can cause every shade on it to flap `100% <-> 0%` many times over several hours. `ShadeGatewayChecker` detects the implausible-drop signature (a healthy reading collapsing straight to ~0%, which a real battery cannot do in one step) via `listen_state` on every shade battery sensor, models disconnects as a single gateway-level episode that survives mid-episode flap-backs to 100% (only sustained flap-free health clears it), and after a grace period auto-repairs by pressing a UniFi PoE power-cycle button on the port feeding the primary gateway — one restart attempt per episode, escalating to a critical page if that doesn't restore the shades. See `shade_gateway_checker/README.md` for full detail, and `battery_checker/README.md` for the cooperating `disconnect_aware` guard on the plain battery checker.

### Protect Health Checker

`ProtectHealthChecker` detects both UniFi Protect failure modes: the silent websocket freeze (sensors stay available but stop changing — zero log errors) and the hard integration outage (UNVR down/auth failure — everything flips `unavailable`). Four checks: **Sensor Discovery** finds all Protect event sensors via the entity registry (`integration_entities` template, with a `motion_entities` config override) and classifies devices into cameras vs USL entry sensors; **Sensor Availability** pages within `availability_grace_s` (15m) when essentially all sensors are unavailable — the fast path a staleness clock can't provide, since the unavailable transition itself refreshes `last_changed` — while warnings fire only for fully-dark devices witnessed alive this app-lifetime within a 24h window (disabled channels and intentionally-unplugged cameras stay quiet); **Camera Events** requires the newest `last_changed` across available camera sensors to be younger than `stale_after_s`, measured in *active-hours* seconds so overnight quiet never accumulates staleness; **Entry Sensors** tracks the USL group's availability without a freshness threshold (quiet doors never page). Once frozen, the check stays critical until a *genuine* event arrives — one strictly newer than the detection-time baseline — so the post-reload re-registration timestamps cannot fake a recovery. Auto-repair reloads the loaded Protect config entry (discovered at runtime via `HaAdminClient`, never hardcoded; max one reload per `reload_cooldown_s`), then waits for a real event past the settle window before declaring success.

### ImageGen Health Checker

`ImageGenHealthChecker` watches the ComfyUI image-generation service by polling `GET /prompt` (`exec_info.queue_remaining`) via `ComfyUIStatusClient`. Two checks: **API Reachable** is a warning while the endpoint is unreachable, escalating to critical after `unreachable_after_s`; **Queue Progress** goes critical when the queue counter stays > 0 without any movement for `queue_stuck_after_s`. A wedged ComfyUI is the canonical symptom of the GPU falling off the PCI bus on the Proxmox host — only a host reboot fixes that — so this checker is **page-only**: no repair support. The 30-minute stuck threshold sits safely above the ~10.5-minute cold-start generation, and ComfyUI's in-memory queue resets to 0 on restart, which simply reads as healthy.

### App Start Checker

`AppStartChecker` names the apps that have not finished starting after 10 minutes (warning), mostly because `/media` does not answer, and those that gave up (critical). It reads a list that `providers/late_start.py` keeps in memory and makes no file call, so it runs while `/media` hangs. It repairs nothing: an app that waits starts by itself.

### Proxmox Host Checker

`ProxmoxHostChecker` watches one server of the Proxmox cluster by what Proxmox itself says (`pve_up` in Prometheus), and cuts its power for 30 seconds when it has been offline for 15 minutes. The repair hits a real server that holds copies of our data, so it has rules the other power cycles do not have: missing or old data never cuts the power, all other servers and the storage must be fine, there is one attempt per outage, and the outlet comes back on even if AppDaemon dies in between. The only instance is `pve04`. Read `checker_apps/proxmox_host_checker/README.md` before you change anything in it.

### Voice Health Checker

`VoiceHealthChecker` checks whether the voice assistant stack works, which HA's own `stt`/`tts`/`conversation` entities cannot show: they stay available while the servers behind them are down. Each configured check is one probe:
- **wyoming**: a Wyoming `describe` handshake to a speech-to-text or text-to-speech server, which must list an installed program.
- **agent**: the conversation agent entity must be loaded, and its LLM API must answer an anonymous GET below HTTP 500 (a 401 counts as reachable; no key is held).

No cross-check: any piece down breaks voice and is critical. In production the Assistant check is the local phone agent plus llama-server's `/health`. The Tom Mobile Phone Assist card uses this checker's status as its icon.

### Dependency System

Checkers can declare `dependencies` during registration to express that some of their checks depend on another checker being healthy. At publish time, the controller resolves these dependencies: if a dependency checker is unhealthy (`critical`/`degraded`) or missing entirely, the affected checks are overridden to `unknown` with detail `"dependency unavailable: <name>"` in the **published view only** -- the internal state is never modified. This prevents misleading alerts when a shared dependency (e.g., the Zigbee protocol stack) is down. A dependency that is merely `unknown` (registered but not reporting) does **not** mask its dependents: an unknown dependency raises no Alertmanager alert of its own, so masking would let a genuine dependent failure go completely silent.

A dependency that has **never registered** is named as such — `dependency unavailable: Z-Wave (not registered)` — and the [registration watchdog](#registration-watchdog) restarts it and, after its grace period, reports it as a `critical` checker of its own. The masking is therefore never silent: either the dependency comes back, or it pages like any other critical dependency.

Dependencies are declared per-check via `affects_checks`, or if omitted, all checks in the registering checker are affected:

```json
{
  "dependencies": [
    {
      "checker_id": "zigbee",
      "affects_checks": ["Device1 MQTT", "Device2 MQTT"]
    }
  ]
}
```

The checker-level status is recomputed from the modified checks in the published view using the standard severity precedence: critical > degraded > warning > unknown > ok.

### Registration Watchdog

A checker that dies before it registers (a start-up exception, a bad config, a typo in a `checker_id`) used to vanish without a trace: no tile, no alert, and every check that depends on it masked as `unknown`. On 2026-10-03 the Z-Wave checker died that way during an AppDaemon re-initialisation and its 36 dependent checks (Z-Wave Batteries, Cigars) read `unknown` for three hours with nothing paging ([#226](https://github.com/thaynes43/hass-sandbox/issues/226)). The controller now watches for it on every heartbeat tick.

- **Expected checkers.** A checker is expected when it is an enabled app in this AppDaemon instance whose module lives under `health_checks.checker_apps` (keyed by its `checker_id`), or when a registered checker declares it as a dependency. The apps come from AppDaemon's admin namespace, `get_state(namespace="admin")`: each enabled app has an `app.<name>` entity whose state is its lifecycle state and whose `args` attribute is its config (disabled apps have no entity). The read happens on the heartbeat tick, a worker thread; on AppDaemon's event loop `get_state` returns a Task instead. A failed read keeps the last list it read, so it never resets the clocks below. A read that finds no checker app at all is logged once as a warning, because the watchdog can then restart nothing.
- **Self-heal first.** An expected checker still unregistered `registration_restart_after_s` (120 s) after AppDaemon *finished starting its app* is restarted through AppDaemon's `restart_app`. The clock waits while the app's state is `loaded`, `created` or `initializing`, so a slow AppDaemon-wide re-initialisation is never interrupted mid-start. Further restarts back off by doubling — the second comes 240 s after the first, the third 480 s after that — up to `registration_restart_attempts` (3). Each wait counts from when the app last *finished* starting: a tick that catches the app still starting re-arms it, so even a slow restart is followed by a full window to register. A checker known only as a declared dependency has no app to restart and is surfaced without one. `restart_app` goes through AppDaemon's `app/restart` admin service, which stops and starts the app in a task AppDaemon owns. From a sync callback it returns `None` once the restart is scheduled, and the restart log line is written only after that call returns. This was verified against AppDaemon 4.5.13: a checker whose first start-up raised was restarted from the heartbeat tick and then registered.
- **Then surface.** Still missing `registration_grace_s` (300 s) after it became expected (whether or not AppDaemon ever finished starting it), it is published as a `critical` checker with one check, `Registration`, whose detail says how long it has been missing, which dependents it masks and how many restarts failed. It reaches Alertmanager as `HealthCheckerNotRegistered` (`checker=<id>`) through the default for-duration gate (`alert_for_seconds.critical`, 300 s in production), so a restart that heals it before the gate elapses never pages. Per-checker `alert_for_overrides` do not apply (the alert sets `ignore_for_overrides`): `ups: critical: 0` was chosen for a power loss the running checker reports, not for an app that never started. It can be muted from its tile like any other checker; an `alerting: {enabled: false}` in the app's config is honoured. If its app is then disabled or removed, the alert is resolved at once (`AlertmanagerBridge.forget`) and its metrics series are dropped. Otherwise the bridge would keep re-posting the alert of a checker that had vanished from the snapshot.
- **Registered, then died.** If a checker registered earlier but its app is now `initialize_error`, `compile_error` or `terminated` (for example a single-app reload whose `initialize()` raised), the stale registration is voided and the checker goes through the same restart-then-surface path. Its alert history is kept for when it registers again. Without this, its tile would stay frozen at its last status with nothing paging. A registration that follows the watchdog's restarts, or follows the checker's app dying after it had registered, has to hold for 30 minutes before the episode is forgotten: a checker that dies again sooner resumes its restart count and its missing-since time, so a crash loop still runs out of restarts and pages, the same reset rule the ceiling fans' repair ladder uses. If its app disappears from this instance altogether (disabled or removed, so AppDaemon drops its entity), the registration is removed and any alert it had firing is resolved; if other checkers still depend on it, it is then reported as missing like any other. Only checkers whose app this instance has had are affected, so a checker registering from another AppDaemon (a laptop during development) is never dropped.
- **No false alarms.** Every checker registers within seconds of start-up (all 26 inside 8 s, measured 2026-10-04). The MQTT lights checkers' ~30-minute warm-up is a *status* (`unknown`) after registration, not a missing registration, so the watchdog never touches it.
- **Log lines.** `Registration watchdog armed: N configured checker app(s) tracked …` once AppDaemon's app list has settled: on the first tick that finds checker apps, or after `registration_grace_s`, when an empty list is also warned about. The first tick can run before AppDaemon has created the other apps. `Registration watchdog: all N expected checkers registered …` is logged once they have all registered. Restarts and surfacing log at `WARNING`, recoveries at `INFO`.

### Repair Feature

Checkers can declare `supports_repair: true` during registration. The controller routes repair commands to the specific checker without knowing how to repair — all repair logic lives in the checker app. The detail card shows repair controls (manual button, auto-repair toggle, delay config) for repair-capable checkers.

A repair-capable checker reports a `repair_state` object on every status report. Its auto-repair fields all come from `shared/auto_repair_config.py` (`_auto_repair_state_fields`), so all eight repairable checkers publish them identically:

| Field | Type | Meaning |
|-------|------|---------|
| `auto_repair_enabled` | bool | The live value of `input_boolean.<checker_id>_health_auto_repair` |
| `auto_repair_delay_min` | int | The live value of `input_number.<checker_id>_health_auto_repair_delay`, in minutes |
| `auto_repair_delay_bounds` | `{min, max, step}` | The bounds that delay is clamped to, and that its helper was created with |
| `auto_repair_note` | string, only from `pve04` | A line the detail card shows under the auto-repair switch: it is also the maintenance pause |

The bounds are **per checker**, not global: `shade_gateway` is `15/360/15` (default 120) and `pve04` is `10/120/5` (default 15), while the other six are `1/60/1`. The detail card renders them straight onto its delay input's `min`/`max`/`step`, which is what makes the spinner step and stop in the right places. It does **not** use them to reject what it sends: the only bound the card enforces is a floor of 1 (a zero or negative delay would collapse the dwell gate), and everything else goes to the backend, which clamps it with `_clamp_delay(loud=True)` — a WARNING plus an immediate republish of the corrected value. A card-side rejection would instead be a silent no-op, which is exactly what it was: with the bounds not yet published the fallback `1/60/1` applied to every checker, so typing a legal `180` on the shade-gateway row dropped the command with no relay call and no log. A checker that does not publish the field (or a sensor payload cached from before it existed) still makes the card fall back to `1/60/1` for rendering.

**When the delay starts.** Every repairable checker counts it from the start of the outage, also while auto-repair is off. Turning auto-repair on during a long outage therefore starts the repair at the next check, with no countdown. A recovery ends the outage whatever the repair status is, so the next one always gets its full countdown and its Cancel button. `tests/test_auto_repair_outage_clock.py` runs seven checkers through this. The exception is `pve04`: there the delay also begins again when somebody switches auto-repair or the outlet on, because the server may be starting right then.

### Environment pointers

Health service URLs are supplied through environment variables. App configuration
contains only the variable names. Providers resolve the values at runtime.

| Configuration key | Environment variable | Existing target to preserve |
|-------------------|----------------------|-----------------------------|
| Controller `alertmanager_url_env` | `ALERTMANAGER_HEALTH_URL` | Alertmanager headless service, so posts reach every replica |
| Zigbee `web_ui_url_env` | `ZIGBEE_HEALTH_URL` | Zigbee web UI |
| Z-Wave `web_ui_url_env` | `ZWAVE_HEALTH_URL` | Z-Wave web UI |
| Voice agent check `reachability_url_env` | `VOICE_HEALTH_URL` | Local LLM health endpoint, including its health path |
| ImageGen `comfyui_url_env` | `COMFYUI_URL` | ComfyUI service base URL |
| Proxmox host `prometheus_url_env` | `PROMETHEUS_HEALTH_URL` | Prometheus of the cluster, read only |

Populate these variables with the existing deployment targets before switching the
configuration. Keep endpoint values in the runtime environment. Do not put them in
app YAML, examples, logs, or Home Assistant state. Local variable placeholders are
listed in `appdaemon/.env.example`.

A missing or empty target variable produces a warning and disables that endpoint.
The controller keeps registering checkers even if the Alertmanager bridge is
unavailable. Restore the variable and reload the affected app to resume the probe.

### Alertmanager Bridge

When `alertmanager_url_env` is configured on the controller, checker health is mirrored into the cluster's Prometheus Alertmanager. Most checkers produce one alert per unhealthy checker. A checker with physical and technical conditions, or with `check_alertnames`, produces independent alert streams while keeping its original checker ID and its single dashboard tile. The decision logic lives in `shared/alertmanager_bridge.py` (pure, no HTTP); `providers/alertmanager` does the actual `POST /api/v2/alerts`.

Severity mapping (the cluster's Alertmanager routes only `severity=critical` to Pushover):

| Checker status | Alert severity | Effect |
|----------------|----------------|--------|
| `critical` | `critical` | Pages the phone |
| `warning` / `degraded` | `warning` | Visible in Alertmanager/Grafana UI only |
| `ok` / `unknown` | — | Alert resolved (`unknown` is typically a dependency outage already alerted by the dependency's own checker) |

Mechanics:

- **For-duration gate (flap suppression)** — a checker stream that is non-ok for only a poll or two should not page. Each severity has a configurable `for` duration (`alert_for_seconds` on the controller, with per-checker `alert_for_overrides`). When a stream first goes non-ok the alert is held *pending* — nothing is posted — and only promoted to firing once it has stayed non-ok for `>= for` seconds, confirmed on a **later** status report (Prometheus `for:` semantics: a single-sample blip can never be promoted). If the stream recovers while pending, the alert is dropped silently (no page, no `[RESOLVED]` noise). `for=0` (the default when unconfigured) raises immediately. Most checkers poll every 300s, so `critical: 300` ≈ "two consecutive failing checks": a sustained 0%/offline still pages, a one-poll glitch does not.
- **Escalation gate** — a *severity escalation* of an already-firing alert (warning → critical) goes through the same for-duration gate instead of paging immediately: the firing warning stays up while the critical escalation is held *pending*, and only after the checker has stayed critical for `>= for(critical)` seconds is the warning resolved and the critical raised. If the checker de-escalates — or falls back to the severity already firing — while the escalation is pending, the pending escalation is dropped silently and the warning keeps firing, so a warning↔critical flapper can never page. Everything raises immediately when `for=0`. A de-escalation (critical → warning) of an already-*firing* alert applies immediately only while `alert_improve_hold_s=0` — otherwise it goes through the improvement hold below.
- **Improvement hold (resolve/de-escalation hysteresis)** — the mirror image of the for-duration gate. Once an alert is firing, any *improvement* — the checker going `ok`/`unknown` (resolve) or de-escalating critical → warning — must be sustained for `alert_improve_hold_s` seconds before the bridge acts on it. Meanwhile the firing alert stays up unchanged (annotations still refreshed, so the UI shows what is failing right now). If the checker deteriorates again inside the window the improvement is discarded and nothing was ever posted, so an oscillating condition produces exactly one `[FIRING]` and one `[RESOLVED]` page instead of a pair per flap — the cluster's Pushover receiver sets `send_resolved: true`, which is what turns unheld flapping into a page storm (a Wi-Fi ceiling fan flapping for five hours sent 18 notifications on 2026-08-31). *Escalations are never held*: anything at or above the firing severity cancels the hold on the spot. `alert_improve_hold_s=0` (the default) restores act-immediately behaviour.
- **Repair hold** — while a repair-capable checker's auto-repair is scheduled or running (`repair_state.status` of `pending`/`in_progress`, and `success` — held to bridge the gap before a successful repair's recovery reaches the controller, which is why `RepairableDeviceChecker` turns a relapse after `success` into `failed`), a *due* critical promotion is withheld so auto-repair gets a chance to fix the problem before anyone is paged — up to `alert_repair_hold_cap_s` total pending time (default 1800s) so a stuck repair can never permanently silence a real outage. A failed repair releases the hold on the next report. Checkers with `for=0` (explicit "page now" overrides) never enter the pending gate and are therefore never held.
- **Label-set identity** — `alertname` + `severity` + `source=appdaemon-health-check` + `checker=<id>`, plus any [extra labels](#extra-alert-labels), identify the alert. If the labels change, the old alert is resolved and a new one raised; if only the failing-check details change, annotations are refreshed in place. A severity change that *escalates* (warning → critical) is held by the escalation gate above first; a de-escalation swaps once the improvement hold has elapsed (immediately when `alert_improve_hold_s=0`). Split streams use different alert names and therefore resolve independently, while their `checker` label remains the original ID.
- **Re-post keep-alive** — Alertmanager auto-resolves silent alerts after its `resolve_timeout` (5m in this cluster), so the controller re-posts all firing alerts every `alertmanager_repost_interval_s` (default 120s — must stay below the resolve_timeout).
- **Immediate resolve** — once a recovery is applied (after the improvement hold, if any) the bridge sends one final post with `endsAt=now`, producing an immediate `[RESOLVED]` notification instead of waiting out the resolve_timeout.
- **Fail-open** — Alertmanager being down never breaks health checking: failed posts are logged and retried by the next sync or re-post tick. An unsent raise stays in the active set so the re-post loop delivers it; an unsent resolve falls back to the resolve_timeout.
- **Repair context** — the alert description includes auto-repair progress ("auto-repair in progress" / "auto-repair FAILED: ...") alongside the failing checks.

Checkers opt in/out and name their alert via an `alerting` block in the registration payload (forwarded from their `apps.yaml` config):

```yaml
alerting:
  enabled: true                        # default true
  alertname: ProtectEventStreamFrozen  # default <CheckerName>Unhealthy (e.g. ImageGenUnhealthy)
  ignore_for_overrides: false          # true = use alert_for_seconds, never alert_for_overrides
  labels:                              # optional extra alert labels
    namespace: ai
  check_alertnames:                    # optional: check name -> its own alert name
    API Reachable: ImageGenUnreachable
```

`ignore_for_overrides` exists for the [registration watchdog](#registration-watchdog)'s synthetic not-registered checker; a real checker has no reason to set it.

A checker that sets neither `labels` nor `check_alertnames` sends exactly the alerts it sent before they existed; `TestUnchangedDefaultContract` in `tests/test_alertmanager_bridge.py` pins that byte for byte.

#### Extra Alert Labels

`labels` adds labels after the bridge's four (`alertname`, `severity`, `source`, `checker`); it can never replace them. Each entry is checked on its own, and a bad one is dropped with one WARNING while the rest still apply, so the alert always fires. An entry is dropped when its name is not a valid label name (`[A-Za-z_][A-Za-z0-9_]*`), is one of the four reserved labels, is `scope` (only the physical condition below may set `scope=host`, which makes the responder skip an alert), or has an empty or non-scalar value. Numbers and booleans become strings. The labels apply to every stream of the checker; on a condition stream a condition label with the same name wins. A label is part of the alert's identity, so adding or changing one resolves a firing alert and raises it again once.

#### One Alert Name per Failure

`check_alertnames` sends the failures of the named checks under their own alert name. Every other check stays under `alertname`. Use it when one checker watches two failures that need different handling, so the responder's per-alertname cooldown cannot mistake one for the other (Image Gen: `ImageGenQueueStuck` for a stuck queue, `ImageGenUnreachable` for an unreachable API).

- Each alert name is an independent stream with its own for-gate, escalation gate, improvement hold and re-post, all with the controller's normal values; `alert_for_overrides` still apply by checker ID to every stream. The alert description lists only that stream's failing checks.
- When a checker moves from one named failure to another, the old name resolves through the normal recovery path (after `alert_improve_hold_s`) and the new name raises through its for-gate. The streams are not coupled. The two alerts overlap while the old name sits in its recovery hold after the new one has raised, and the old name can resolve before the new one has promoted to the same severity. For Image Gen (stuck queue, then unreachable), the unreachable warning fires during the stuck alert's hold, and then about six minutes pass with no critical firing. Both alerts can also fire at once if both checks fail.
- Every stream is keyed `(checker_id, "alertname", name)`, the default name included. No condition stream can take that shape, even for an alert named `physical` or `technical`. Moving a name between `alertname` and the map (a re-registration with a reshaped config) keeps its key. Adding or removing the map changes the key between the single legacy stream and the named ones. A firing alert then moves, with its recovery hold, to the live stream with the same labels apart from severity, instead of being resolved and re-raised. Pending state (a raise or an escalation not yet promoted) is not carried, so the new stream starts a fresh gate. That can delay a page by one gate after a reshape, but never sends one early. The transfer happens only when a `check_alertnames` stream is on one side of the change. Any other reshape, such as the physical/technical conditions to the single stream and back, resolves and re-gates exactly as before. An alert whose name no longer exists in the config resolves on the next report.
- A check name the checker does not report, or an entry without a check name or alert name, falls back to `alertname` with one WARNING; a typo never drops a failure. An unhealthy checker with no failing check alerts under `alertname`.
- The map is ignored, with a WARNING, on a checker that declares `conditions`.

#### Physical and Technical Conditions

The cigar humidity, battery, and UPS checkers use a fixed two-condition contract. Numeric threshold failures are **physical** owner-action conditions. Unreadable cigar/UPS telemetry is **technical**, so the responder can investigate it. Each condition has its own alert name, gate, firing state, recovery hold, and re-post cycle; one tile continues to show the complete aggregate checker result.

```yaml
alerting:
  conditions:
    physical:
      alertname: CigarsUnhealthy
      labels:
        scope: host
    technical:
      alertname: CigarsTelemetryFailure
```

`scope: host` is required on the physical condition and makes the installed responder skip the owner-action alert. The technical condition has no `scope` label, so it remains responder eligible. The bridge accepts only these two condition names and rejects labels that could change `alertname`, `severity`, `source`, or `checker`. Checker-level `labels` also apply to both condition streams. An incomplete or invalid condition block falls back to the ordinary responder-eligible checker alert; it never drops an unhealthy result or applies a physical skip label to that fallback. Invalid condition metadata is handled as technical.

Battery readings that are missing, unreadable, or non-finite remain `unknown`, as before, and do not page; the integration's own health checker owns that connectivity failure. UPS unreadable telemetry remains critical and uses the technical condition. The production cigar checker has nine humidity sensors only; it does not monitor temperature.

### Per-Checker Mute

Any checker's paging can be silenced on demand from the detail card — useful during planned maintenance or a known-but-unactionable outage. The detail card shows an **Alerting** row for every checker with **Mute 1d**, **Mute 7d**, and **Mute** (indefinite) buttons, an **Unmute** button while muted, and a **MUTED** chip in the checker's header. These fire the `mute_checker` / `unmute_checker` relay commands.

A muted checker still runs its checks and reports status to the sensor — the card renders it normally, just with the MUTED chip — but its Alertmanager alert is suppressed: `_publish_status` passes the checker to the bridge with `alerting.enabled=false`, so the bridge resolves any firing alert and drops any pending one immediately. For a split checker that applies to both condition streams and bypasses the normal improvement hold. Nothing pages while muted. Unmuting restores alerting; if the checker is still unhealthy the alert re-raises (back through the for-duration gate) on the next report.

- **Timed vs indefinite** — `mute_checker` takes an optional `duration_s`; absent means mute indefinitely. Timed mutes are lifted automatically by the heartbeat tick once their expiry passes.
- **Persistence** — mute state is stored per checker in a lazily-provisioned `input_text.health_check_mute_<checker_id>` helper (JSON `{"muted", "until"}`), so it survives an AppDaemon restart and is restored when the checker re-registers, or when the registration watchdog reports it as not registered (a deliberately muted checker that goes missing does not page). An expired mute found on restart is treated as unmuted.
- **Audit trail** — mute and unmute are recorded in the checker's `alert_history` as `Alerting` events, and each checker's sensor attributes expose `muted` (bool) and `muted_until` (ISO timestamp or `null`).

### Prometheus Metrics

The controller exposes Prometheus metrics on a dedicated port (default `9100`, `/metrics`), scraped by a `ServiceMonitor` in the cluster. Because every checker reports through the controller, **base metrics are emitted for all checkers with zero per-checker code** — the controller mirrors its resolved (dependency- and mute-aware) snapshot into gauges on every `_publish_status()`. The exporter lives in `providers/metrics` and runs its exposition server in a daemon thread, isolated from AppDaemon's asyncio loop; it degrades to a no-op if `prometheus-client` is missing or `metrics_enabled: false`.

**Base metrics** (all prefixed `appdaemon_health_`):

| Metric | Type | Labels | Meaning |
|--------|------|--------|---------|
| `checker_status` | gauge | `checker_id` | Aggregate status as a severity int (`ok=0, warning=1, degraded=2, critical=3, unknown=-1`) |
| `check_status` | gauge | `checker_id, check` | Per-check status (same severity encoding) |
| `checks` | gauge | `checker_id, kind` | Check counts (`kind=total\|ok\|non_ok`) |
| `checker_last_report_timestamp_seconds` | gauge | `checker_id` | Unix time of last report (freshness) |
| `check_state_entered_timestamp_seconds` | gauge | `checker_id, check` | When the check entered its current state (time-in-state) |
| `checker_supports_repair` / `checker_auto_repair_enabled` / `checker_muted` | gauge | `checker_id` | Repair capability / auto-repair toggle / mute flags |
| `alerts_firing` / `alerts_pending` | gauge | `severity` | Firing / for-gated pending Alertmanager alerts by severity |
| `controller_up` | gauge | — | 1 while the controller runs |
| `repairs_total` | counter | `checker_id, device, result` | Repair completions (`result=success\|failed`) |
| `repair_recovery_duration_seconds` | histogram | `checker_id, result` | Recovery time from repair start to recovery |

**Checker-emitted metrics (opt-in protocol).** A checker adds richness by including two optional fields on its `report_status` payload; the controller (`_ingest_reported_metrics`) forwards them to the exporter — no controller changes needed for new metrics:

- `repair_events`: `[{ "result": "success"|"failed", "duration_s"?: float, "device"?: str }]` — a one-shot edge event emitted when a repair concludes (feeds `repairs_total` + the recovery histogram). Repair-capable checkers buffer these in `self._pending_repair_events` and drain them into the next report exactly once.
- `metrics`: `[{ "name": snake_case, "value": number, "type"?: "gauge"|"counter"|"histogram", "labels"?: {...} }]` — arbitrary domain values, exposed as `appdaemon_health_custom_<name>` with a `checker_id` label plus any supplied labels. Current emitters: `temp_humidity` (`temperature_fahrenheit`, `humidity_percent`), `battery`/`ups` (`battery_percent`, …), `imagegen` (`queue_remaining`).

The same port also serves the series of [`ha_update_metrics`](../ha_update_metrics/README.md). Their `checker_id` is `ha_updates`, but that app is no health checker and has none of the base metrics above.

Keep custom names unit-suffixed and labels low, stable cardinality (never timestamps / free-text / unbounded ids).

## Dependencies

- `providers/ha_provisioner` — creates HA helpers and scripts (and ProxmoxHostChecker's one automation) on startup; `HaAdminClient` gives ProtectHealthChecker entity discovery and config-entry reload; `HaDirectClient` gives ProxmoxHostChecker states that are not AppDaemon's copy
- `providers/prometheus` — `PrometheusQueryClient` (ProxmoxHostChecker)
- `providers/health_probes` — HTTP status/reachability probes, reexported by `shared/check_utils.py` for existing checker imports
- `providers/alertmanager` — posts/resolves alerts in the cluster Alertmanager (controller, when `alertmanager_url_env` is set)
- `providers/metrics` — Prometheus exporter; exposition server + base gauges + repair/custom metric ingest (controller)
- `providers/ai_providers/comfyui` — `ComfyUIStatusClient` queue polling (ImageGenHealthChecker)
- `shared/auto_repair_config` — `AutoRepairConfigMixin`: provisioning, reading, clamping and applying the auto-repair toggle/delay helpers, plus `_stand_down_pending_repair` (the one place a `pending` countdown or a stale `success` is dropped when auto-repair stops being allowed to act), mixed into all eight repair-capable checkers
- `shared/switch_power_cycle` — `power_cycle_switch()`: turn a repair switch off, wait, turn it back on and confirm it reports `on` (one retry), shared by `RepairableDeviceChecker`, `RepairableDeviceGroupChecker` and `SpaHealthChecker`; its second half, `turn_on_and_confirm()`, by `ProxmoxHostChecker`
- `aiohttp` — HTTP health checks (in `providers/health_probes/http_checks.py`); the Wyoming probe uses plain `asyncio` streams
- `prometheus-client` — metrics exposition (controller)

## Self-Provisioned Entities

| Entity | Type | Purpose |
|--------|------|---------|
| `input_datetime.appdaemon_heartbeat` | Helper | Controller heartbeat timestamp |
| `script.health_check_relay` | Script | Card → AppDaemon command relay |
| `sensor.health_check_status` | Virtual sensor | Aggregated health status (via `set_state`) |
| `input_text.health_check_mute_<checker_id>` | Helper | Per-checker mute state as JSON (lazily provisioned on first mute) |
| `input_boolean.spa_health_auto_repair` | Helper | Auto-repair toggle (provisioned by SpaHealthChecker) |
| `input_number.spa_health_auto_repair_delay` | Helper | Auto-repair delay in minutes (provisioned by SpaHealthChecker) |
| `input_boolean.fans_health_auto_repair` | Helper | Auto-repair toggle (provisioned by FanHealthChecker, default OFF) |
| `input_number.fans_health_auto_repair_delay` | Helper | Auto-repair delay in minutes (provisioned by FanHealthChecker, default 5) |
| `input_text.fans_health_repair_ladder` | Helper | Per-fan repair backoff ladder, so it survives an AppDaemon restart (provisioned by FanHealthChecker) |
| `input_boolean.printer_health_auto_repair` | Helper | Auto-repair toggle (provisioned by RepairableDeviceChecker per `checker_id`, default OFF) |
| `input_number.printer_health_auto_repair_delay` | Helper | Auto-repair dwell in minutes (provisioned by RepairableDeviceChecker per `checker_id`, 1-60, default 5) |
| `input_boolean.movie_room_sonos_health_auto_repair` | Helper | Auto-repair toggle (provisioned by RepairableDeviceChecker per `checker_id`, default ON) |
| `input_number.movie_room_sonos_health_auto_repair_delay` | Helper | Auto-repair dwell in minutes (provisioned by RepairableDeviceChecker per `checker_id`, 1-60, default 10) |
| `input_boolean.protect_health_auto_repair` | Helper | Auto-repair toggle (provisioned by ProtectHealthChecker) |
| `input_number.protect_health_auto_repair_delay` | Helper | Auto-repair delay in minutes (provisioned by ProtectHealthChecker) |
| `input_boolean.shade_gateway_health_auto_repair` | Helper | Auto-repair toggle (provisioned by ShadeGatewayChecker, default ON) |
| `input_number.shade_gateway_health_auto_repair_delay` | Helper | Auto-repair grace period in minutes (provisioned by ShadeGatewayChecker, 15-360, default 120) |
| `input_boolean.zwave_health_auto_repair` | Helper | Auto-repair toggle (provisioned by RepairableNetworkProtocolChecker per `checker_id`, default ON) |
| `input_number.zwave_health_auto_repair_delay` | Helper | Auto-repair dwell in minutes (provisioned by RepairableNetworkProtocolChecker per `checker_id`, 1-60, default 5) |
| `input_text.zwave_health_repair_attempts` | Helper | Rolling 24h restart log as compact JSON (provisioned by RepairableNetworkProtocolChecker per `checker_id`) -- makes the cap survive an AppDaemon restart |
| `input_boolean.pve04_health_auto_repair` | Helper | Auto-repair toggle and maintenance pause (provisioned by ProxmoxHostChecker per `checker_id`, default ON) |
| `input_number.pve04_health_auto_repair_delay` | Helper | Waiting time in minutes (provisioned by ProxmoxHostChecker per `checker_id`, 10-120, default 15) |
| `input_text.pve04_health_repair_record` | Helper | Attempts and the state of a running power cycle as compact JSON (provisioned by ProxmoxHostChecker per `checker_id`) |
| `script.pve04_health_power_back_on` | Script | Switches the outlet back on if AppDaemon dies during a power cycle (provisioned by ProxmoxHostChecker per `checker_id`) |
| `automation.pve04_health_power_back_on_after_restart` | Automation | Starts that script again when Home Assistant starts while the record says the power may be off (provisioned by ProxmoxHostChecker per `checker_id`) |

## Associated Cards

| Card | File | Purpose |
|------|------|---------|
| `health-check-card` | `cards/health-check-card.js` | Compact summary bar for wall-display. Optional `height` (px) pins the card so dashboard columns align; the check list fills the space and scrolls |
| `health-check-detail-card` | `cards/health-check-detail-card.js` | Full detail popup with alert history, repair controls, and per-checker mute (Alerting row) |

## Configuration Reference

### HealthCheckController

```yaml
health_check_controller:
  module: health_checks.controller.health_check_controller
  class: HealthCheckController
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  heartbeat_interval_s: 60       # Heartbeat update frequency (seconds)
  alert_history_max: 50          # Max alerts retained per checker
  alert_retention: "1:12:00:00"  # TTL for alert history entries (DD:HH:MM:SS or HH:MM:SS)
  metrics_enabled: true          # Expose Prometheus metrics (default true)
  metrics_port: 9100             # /metrics exposition port (scraped by ServiceMonitor)
  # Optional Alertmanager mirroring — omit alertmanager_url_env to disable.
  # The HEADLESS service on purpose: it resolves to every replica, and the
  # client fans each post out to all of them (Alertmanager HA pairs do not
  # replicate the alert set, so a ClusterIP left both replicas paging).
  alertmanager_url_env: ALERTMANAGER_HEALTH_URL
  alertmanager_repost_interval_s: 120  # Firing-alert re-post period; must stay < Alertmanager resolve_timeout (5m)
  # Improvement hold — a resolve or de-escalation of a FIRING alert must be
  # sustained this long before it is applied. Stops flap page-storms (the
  # Pushover receiver has send_resolved: true, so every resolve is a page).
  alert_improve_hold_s: 900      # default 0 (act immediately); 900 in production
  # For-duration gate (flap suppression) — omit for raise-immediately (for=0).
  alert_for_seconds:           # how long a checker must stay non-ok before paging, by severity
    critical: 300              # ~5 min; ≈ two consecutive failing checks at the default 300s poll
    warning: 600               # warnings are UI-only; quieter still
  alert_for_overrides:         # per-checker override: checker_id -> severity -> seconds (0 = page now)
    ups:
      critical: 0              # power loss is time-sensitive — never debounce
      warning: 0
  # Repair hold — a scheduled/running auto-repair withholds a due critical page
  # (up to this many total pending seconds) so it can fix the problem first.
  alert_repair_hold_cap_s: 1800  # default 1800s (30 min); 0 disables the hold
  # Registration watchdog — restart, then report as critical, any expected
  # checker that never registers (see "Registration Watchdog").
  registration_watchdog_enabled: true  # default true
  registration_restart_after_s: 120    # first restart; later ones double the wait
  registration_restart_attempts: 3     # restarts per missing checker; 0 = surface only
  registration_grace_s: 300            # report as critical after this long missing
```

### NetworkProtocolChecker

```yaml
zigbee_health_checker:
  module: health_checks.checker_apps.network_protocol_checker.network_protocol_checker
  class: NetworkProtocolChecker
  checker_id: zigbee                                          # Unique ID
  checker_name: Zigbee                                        # Display name
  entity_id: binary_sensor.zigbee2mqtt_bridge_connection_state  # HA entity to monitor
  entity_healthy_state: "on"                                  # Expected healthy state
  entity_check_name: Bridge Connection                        # Check display name
  radio_host: tubeszb-zigbee01.haynesnetwork                  # Hostname to ping
  radio_check_name: Coordinator Ping                          # Check display name
  web_ui_url_env: ZIGBEE_HEALTH_URL                       # Environment variable name
  web_ui_check_name: Web UI                                   # Check display name
  check_interval_s: 180                                       # Check frequency (seconds)
```

Any check can be disabled by omitting its config key (e.g., remove `radio_host` to skip the ping check).

### RepairableNetworkProtocolChecker

Every `NetworkProtocolChecker` key, plus the repair keys below. Also needs `ha_url_env` / `ha_token_env` so it can provision its auto-repair helpers.

```yaml
zwave_health_checker:
  module: health_checks.checker_apps.network_protocol_checker.repairable_network_protocol_checker
  class: RepairableNetworkProtocolChecker
  # ...all NetworkProtocolChecker keys...
  repair_button: button.restart_the_esp32_device_2  # ESPHome SOFTWARE restart — never a power cycle
  repair_requires_radio_ping: true                  # Only repair while the radio still pings (default true)
  repair_serial_connected_entity: binary_sensor.tubeszb_zw_serial_connected_2  # Optional 2nd signature check
  repair_serial_connected_state: "on"               # State meaning "board still has a client" (default "on")
  repair_min_interval_s: 900                        # Minimum gap between restarts (default 900)
  repair_max_per_24h: 3                             # Rolling 24h cap, then escalate to critical (default 3)
  repair_quiet_period_s: 180                        # Settle time after an action (default 180)
  repair_recovery_wait_s: 300                       # Wall-clock seconds to watch for recovery after a press (default 300)
  auto_repair_enabled_default: true                 # Seeds the toggle at creation AND is the fallback while it is unreadable (default false)
  auto_repair_delay_min_default: 5                  # Dwell before the first restart, minutes (default 5)
  jam_grace_s: 60                                   # "jammed" this long before the first ping (default 60)
  jam_ping_interval_s: 30                           # Least time between two pings (default 30)
  jam_ping_max_per_hour: 6                          # Limit of pings in any hour since the start (default 6)
  jam_ping_nodes:                                   # Mains-powered nodes to ping when jammed; omit to disable
    - name: basement rumpus range extender
      button: button.basement_rumpus_range_extender_ping
      status_entity: sensor.basement_rumpus_range_extender_node_status
```

## Relay Commands

| Command | Payload | Description |
|---------|---------|-------------|
| `force_recheck` | `{}` | Triggers all checkers to run immediately |
| `start_repair` | `{"checker_id": "spa"}` | Trigger manual repair for a specific checker |
| `update_repair_config` | `{"checker_id": "spa", "auto_repair_enabled": true, "auto_repair_delay_min": 5}` | Update auto-repair settings |
| `clear_alert_history` | `{"checker_id": "optional"}` | Clear alert history for one or all checkers |
| `mute_checker` | `{"checker_id": "spa", "duration_s": 86400}` | Suppress a checker's Alertmanager paging; omit `duration_s` to mute indefinitely. Also accepted for a checker the registration watchdog reports as not registered |
| `unmute_checker` | `{"checker_id": "spa"}` | Re-enable a checker's paging |
| `record_note` | `{"checker_id": "spa", "note": "power-cycled gateway", "source": "shepherd"}` | Insert a triage note into the checker's alert history (audit trail for automation; `source` defaults to `agent`). Also accepted for a checker the registration watchdog reports as not registered; its notes are kept and carried over when it registers |

## Sensor Attributes Schema

`sensor.health_check_status` attributes:

```json
{
  "checkers": {
    "<checker_id>": {
      "name": "Zigbee",
      "status": "ok|warning|degraded|critical|unknown",
      "last_check": "2026-03-19T20:00:00",
      "checks": [
        {
          "name": "Bridge Connection",
          "status": "ok",
          "detail": "on",
          "last_changed": "2026-03-19T20:00:00"
        }
      ],
      "checks_summary": {
        "total": 3,
        "ok": 3,
        "non_ok": 0
      },
      "alert_history": [
        {
          "timestamp": "2026-03-19T19:55:00",
          "check": "Bridge Connection",
          "from_status": "ok",
          "to_status": "critical",
          "detail": "Expected 'on', got 'off'",
          "previous_state_entered": "2026-03-19T18:30:00",
          "previous_state_duration_s": 5100.0
        }
      ],
      "supports_repair": false,
      "repair_state": null,
      "muted": false,
      "muted_until": null
    }
  },
  "last_updated": "2026-03-19T20:00:00",
  "friendly_name": "Health Check Status",
  "icon": "mdi:heart-pulse"
}
```

**Note:** For checkers with more than 20 checks, only non-ok checks are included in the `checks` array to stay within HA's WebSocket attribute size limit. The `checks_summary` object always contains the full counts.

**Note:** A checker the [registration watchdog](#registration-watchdog) reports as not registered appears under its `checker_id` with `status: critical`, `last_check: null` and a single `Registration` check.

## Manual Setup Required

1. **Lovelace resources** — register the JS card files:
   - `/local/health-checks/health-check-card.js`
   - `/local/health-checks/health-check-detail-card.js`
2. **Copy card JS** to `/config/www/health-checks/` on the HA instance
3. **Add cards** to the Wall-Display dashboard (see `home-assistant/cards/wall-display/`)
4. **Prometheus scrape** (haynes-ops, not provisionable from HA): the AppDaemon HelmRelease (`kubernetes/main/apps/home-automation/appdaemon/app/helmrelease.yaml`) exposes the controller's `metrics_port` (9100) as the Service port `metrics` and scrapes `/metrics` every minute through its `serviceMonitor` block. Change `metrics_port` in both places together.
5. **`movie_room_sonos` network prerequisites** (UniFi, not provisionable from HA) — the Sonos Port's DHCP reservation for `192.168.0.70` (its `ping_fallback_host`) with the local DNS record `movieroomsonos.haynesnetwork` (its `ping_host`), both created 2026-09-28
6. **Supply health targets in the AppDaemon pod** through the haynes-ops HelmRelease environment (`ALERTMANAGER_HEALTH_URL`, `ZIGBEE_HEALTH_URL`, `ZWAVE_HEALTH_URL`, `VOICE_HEALTH_URL`, `PROMETHEUS_HEALTH_URL`) and existing environment import (`COMFYUI_URL`). See [Environment pointers](#environment-pointers) for the expected destinations.

## Folder Structure

```
health_checks/
├── controller/
│   ├── __init__.py
│   └── health_check_controller.py
├── checker_apps/
│   ├── __init__.py
│   ├── network_protocol_checker/
│   │   ├── __init__.py
│   │   ├── network_protocol_checker.py
│   │   ├── repairable_network_protocol_checker.py
│   │   └── README.md
│   ├── mqtt_broker_checker/
│   │   ├── __init__.py
│   │   ├── mqtt_broker_checker.py
│   │   └── README.md
│   ├── mqtt_device_checker/
│   │   ├── __init__.py
│   │   ├── mqtt_device_checker.py
│   │   └── README.md
│   ├── temp_humidity_checker/
│   │   ├── __init__.py
│   │   ├── temp_humidity_checker.py
│   │   └── README.md
│   ├── spa_health_checker/
│   │   ├── __init__.py
│   │   ├── spa_health_checker.py
│   │   └── README.md
│   ├── fan_health_checker/
│   │   ├── __init__.py
│   │   ├── fan_health_checker.py
│   │   └── README.md
│   ├── device_checker/
│   │   ├── __init__.py
│   │   ├── device_checker.py
│   │   ├── repairable_device_checker.py
│   │   └── README.md
│   ├── device_group_checker/
│   │   ├── __init__.py
│   │   ├── device_group_checker.py
│   │   ├── repairable_device_group_checker.py
│   │   └── README.md
│   ├── battery_checker/
│   │   ├── __init__.py
│   │   ├── battery_checker.py
│   │   ├── ups_checker.py
│   │   └── README.md
│   ├── app_start_checker/
│   │   ├── __init__.py
│   │   ├── app_start_checker.py
│   │   └── README.md
│   ├── cloud_checker/
│   │   ├── __init__.py
│   │   ├── cloud_checker.py
│   │   └── README.md
│   ├── protect_health_checker/
│   │   ├── __init__.py
│   │   ├── protect_health_checker.py
│   │   └── README.md
│   ├── shade_gateway_checker/
│   │   ├── __init__.py
│   │   ├── shade_gateway_checker.py
│   │   └── README.md
│   ├── imagegen_health_checker/
│   │   ├── __init__.py
│   │   ├── imagegen_health_checker.py
│   │   └── README.md
│   ├── proxmox_host_checker/
│   │   ├── __init__.py
│   │   ├── proxmox_host_checker.py
│   │   ├── repair_record.py         # what survives a restart
│   │   ├── rules.py                 # when the power may be cut
│   │   └── README.md
│   └── voice_health_checker/
│       ├── __init__.py
│       ├── voice_health_checker.py
│       └── README.md
├── shared/                          # shared library code, the one exception to
│   ├── __init__.py                  # "no shared code under apps/"
│   ├── check_utils.py               # ping/Wyoming checks, HTTP provider exports + cross-check downgrade
│   ├── alertmanager_bridge.py       # pure alert decision logic (no HTTP)
│   ├── auto_repair_config.py        # AutoRepairConfigMixin: the auto-repair
│   │                                # toggle/delay helpers, shared by all eight
│   │                                # repair-capable checkers
│   └── switch_power_cycle.py        # power-cycle a repair switch and confirm it
│                                    # came back on (device, device group, spa + Proxmox host checkers)
├── cards/
│   ├── health-check-card.js
│   └── health-check-detail-card.js
└── README.md
```
