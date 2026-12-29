# Smart-Home Shepherd — per-checker triage runbooks

Agent-facing runbooks for the **smart-home Shepherd** (design:
`.agents/plans/smart-home-shepherd.md`). The Shepherd is a headless Claude
Code agent (cluster tooling, not an AppDaemon app) that wakes on a firing
critical health-check alert, tries the documented remediation, waits for
recovery, and only pages a human — *with a diagnosis* — if the runbook fails.

These are **not** part of the published mkdocs site. They are operational
scripts for an autonomous agent.

## When the Shepherd runs

A CronJob (every ~10 min) queries Alertmanager for firing criticals with
`source="appdaemon-health-check"`. Each firing alert carries a
`checker=<checker_id>` label — that label is authoritative for picking the
runbook (`<checker_id>.md`). `alertname` is secondary (default
`<CamelCaseCheckerName>Unhealthy`, e.g. `SpaUnhealthy`,
`ShadeGatewayUnhealthy`, `CeilingFansUnhealthy`; overridden for protect →
`ProtectEventStreamFrozen`).

**`HealthCheckerNotRegistered` is the exception: check `alertname` first.**
The controller's registration watchdog raises it, under the missing checker's
own `checker=<id>`, when a checker *app* never registered (a start-up
exception, a bad config, an app that is disabled while others still depend on
it). It can arrive for **any** `checker_id`, including one with no runbook.
The checker's runbook does not apply, because the device was never checked:
the app is the fault. Precondition 0 below covers it.

Because of the controller's **for-gate**, a *firing* critical means the
checker stayed **non-ok** for ≥300s before promotion, ending on a critical
cycle — the clock starts at the first non-ok cycle of any severity, so
`warning → warning → critical` promotes on that one critical cycle. Except
`shade_gateway` and `ups`, which have a `critical: 0` override and page the
instant they go critical. For every other checker a single bad sample cannot reach the
phone, so the fault is *sustained* by the time the Shepherd sees it — but for `ups` and
`shade_gateway` it can be one cycle old. Confirm those two by **re-reading**
`sensor.health_check_status` after one `check_interval_s`, never with `force_recheck`:
that command runs a full cycle and can fire `shade_gateway`'s port cycle itself (see the
command table below).

Note "sustained" is measured on the **checker**, not a device: a checker whose
devices take turns failing stays non-ok throughout and can page without any one
device being down for the whole window. And if a *warning* alert is already
active, a critical must clear a **fresh** 300s escalation gate — a single cycle
back at warning logs `Escalation dropped …` and restarts it. `fans.md` step 2
works through both cases.

## Sanctioned-action ladder (do these in order)

1. **Context** — read state before touching anything:
   - HA REST: `GET /api/states/sensor.health_check_status` →
     `attributes.checkers.<checker_id>`. Key fields: `status`, `checks[]`
     (each `{name, status, detail}`), `repair_state` (`{status, detail}` —
     `idle|pending|in_progress|success|failed` — plus `auto_repair_enabled`,
     `auto_repair_delay_min`, `auto_repair_delay_bounds` (`{min, max, step}`, the range
     that checker's delay helper actually accepts — `shade_gateway` runs 15/360/15
     and `pve04` 10/120/5 where the other six run 1/60/1), `auto_repair_deadline` and `last_repair_attempt`,
     which decide whether a `force_recheck` would fire a repair. `zwave` additionally
     publishes `repair_attempts[]`, `repair_attempts_24h` and `repair_max_per_24h`
     — that is how you tell "auto-repair still has budget, leave it alone" from
     "budget spent, auto-repair has given up and this critical is mine to
     escalate". Only the **per-device**
     checkers (`fans`, and the device-group checkers) additionally publish
     `device_repairs[<device>]` with its own `status`/`next_retry_at`; on the others its
     absence means "not published", never "nothing queued" — use `auto_repair_deadline`
     there), `muted`, `muted_until`,
     `last_check`, `alert_history[]`, `is_dependency`.
   - Loki: `{namespace="home-automation", app="appdaemon"}` filtered to the
     checker (e.g. `|= "shade_gateway"` / `|= "Shade Gateway"`), last ~1h.
   - The checker's `README.md` in the baked repo copy
     (`appdaemon/apps/health_checks/checker_apps/<pkg>/README.md`).
   - HA state history (`GET /api/history/period/...` for a device entity) when a
     runbook needs *when* and *how long*, rather than the checker's 180 s-sampled
     view — e.g. true blip duration for a flapping Wi-Fi device.
   - HA entity state for infrastructure a runbook names (`GET /api/states/<entity_id>`)
     — e.g. the UniFi AP state sensors behind the fan checker's AP verdict. That verdict
     normally rides in a *failing* check's detail (`warning` included — the
     partial-failure downgrade appends to the string rather than rebuilding it), but
     never in a passing one and not in an `Error: …` one, so on a recovered-looking
     snapshot or a thrown entity read this is the only way to get it.
   - Prometheus (read-only) at
     `http://kube-prometheus-stack-prometheus.observability.svc.cluster.local:9090`
     (`/api/v1/query`, same cluster/namespace as the Alertmanager the bridge posts to),
     when a runbook's Diagnosis calls for it — the
     `unpoller` job carries UniFi device/client telemetry (AP airtime, per-client
     byte rates, RSSI) that HA does not expose. `fans.md` step 2 uses it to tell a
     2.4 GHz airtime problem from a fan fault, and that verdict can **halt** the
     remediation ladder, so it is a first-class source, not just an escalation link.
2. **Runbook match** — load `agent-docs/shepherd-runbooks/<checker_id>.md` and
   follow its **Diagnosis** section.
3. **Bounded remediation** — *sanctioned paths only* (below). The repair logic
   lives inside the checker apps; the Shepherd only **triggers** it.
4. **Verify** — wait one `check_interval_s` (+ any settle window the runbook
   names), re-read `sensor.health_check_status`. On recovery the
   AlertmanagerBridge posts `endsAt=now` and the page resolves itself.
5. **Escalate or stand down**:
   - Recovered → `record_note` the outcome, add a Grafana annotation, exit.
     Human never paged.
   - Not recovered within budget → let the page through to Pushover *with the
     diagnosis*: which check failed, what was tried, and the
     Alertmanager/Grafana links. `record_note` the same summary.

### The only sanctioned write actions

All Shepherd HA writes go through `script.health_check_relay`. Call it via HA
REST: `POST /api/services/script/health_check_relay` with body
`{"command": "<cmd>", "payload": "<json-string>"}` — note `payload` is a
**JSON-encoded string**, not a nested object.

| Command | Payload (JSON string) | Effect | Notes |
|---------|----------------------|--------|-------|
| `force_recheck` | `"{}"` | Broadcasts `health_check_recheck` to **all** checkers — re-runs every check immediately | Global, not per-checker, and **not a passive read**: each checker's cycle evaluates auto-repair, so this can fire a repair on any checker whose toggle is on and whose grace/backoff deadline has passed — including one you are not triaging (`shade_gateway`, `protect`, `zwave`, `movie_room_sonos` and `pve04` default to auto-repair **on** — a `movie_room_sonos` cycle can power-cycle PDU outlet 21 — and a `zwave` cycle can press the TubesZB board's ESPHome software-restart button). Nothing in the code counts those firings against the max-2-attempts-per-6h guardrail — **you** must, and against **the checker it fires on**, which may not be the one you are triaging. Before firing, check `auto_repair_enabled` on **every** checker that can auto-repair — `fans`, `printer`, `spa`, `shade_gateway`, `protect`, `zwave`, `movie_room_sonos`, `pve04` — not just your own. The `apps-prod.yaml` defaults (on for `shade_gateway`/`protect`/`zwave`/`movie_room_sonos`/`pve04`, off for the rest) are seeds **and** fallbacks: each re-reads its `input_boolean` live every cycle, so a `spa` toggle someone left on will power-cycle `switch.spa_intouch3_switch` — and while that helper is unreadable (a just-created one is registered with `add_entity` immediately; failing that, AppDaemon does not see it until its next plugin-state refresh, `refresh_delay`, 10 min) the checker runs on the `apps-prod.yaml` default instead and logs a WARNING naming the entity — but only until the helper has been read once, after which losing it fails the toggle closed. if a repair may land there, `record_note` it *on that checker* so the idempotency guardrail has something to match on the next wake, and debit its 2-per-6h budget. Never reach for it to get another power-cycle once a checker's two `start_repair` attempts are spent. Use it to confirm a fault is still live, not as a free look. |
| `start_repair` | `"{\"checker_id\": \"<id>\"}"` | Triggers that checker's built-in repair (power-cycle / port-cycle / config reload) | Rejected unless the checker's `supports_repair` is true. Battery checkers reject it. **Never for `pve04`**: it cuts the power of a server that holds our data. |
| `record_note` | `"{\"checker_id\": \"<id>\", \"note\": \"...\", \"source\": \"shepherd\"}"` | Inserts a note into the checker's alert history (visible on the detail card) | Note capped at 280 chars. Leaves the audit trail — always record what you tried. |

**Explicitly whitelisted repair switches**: the design authorizes documented
repair switches (e.g. `switch.spa_intouch3_switch`) as a fallback. In
practice **every repair-capable checker here already exposes a built-in repair
via `start_repair`**, so prefer `start_repair` and do **not** toggle switches
directly — the built-in path carries the grace periods, one-attempt-per-episode
guards, and recovery verification that a raw switch toggle would bypass. Only
reach for a whitelisted switch if a runbook explicitly tells you to.

## Guardrails (never violate)

- **Max 2 remediation attempts per checker per 6h.** Persist the counter
  (ConfigMap or HA helper). No repair loops fighting hardware failures — a
  third would-be attempt goes straight to **Escalate**.
- **Never mute.** The Shepherd never issues `mute_checker` / `unmute_checker`.
  If something is too noisy, escalate to a human; do not silence it.
- **Never kubectl writes.** No cluster mutations, no `call_service` beyond
  `script.health_check_relay`, no HA config-entry / helper edits.
- **Idempotency.** Skip an alert already carrying an in-flight/exhausted
  triage marker (Alertmanager annotation or the checker's `record_note`
  history). Don't double-triage the same episode. A `record_note` deferral
  (`re-check <device> after <YYYY-MM-DD HH:MM>`) counts only while its
  deadline is in the future and it names the device that is failing now:
  the alert is checker-level, and notes never expire from `alert_history`.

## Universal preconditions (check before *any* remediation)

Run these gates first, in order — several send you straight to skip/escalate:

0. **`alertname=HealthCheckerNotRegistered` → the app is broken, not the
   device.** The snapshot entry for that checker has exactly one check,
   `Registration`, with `last_check: null`, `supports_repair: false` (so
   `start_repair` is rejected) and no `repair_state`. Its detail says how long
   it has been missing, which dependents it masks, and how many automatic
   restarts the watchdog has made (up to 3, at 120 s, then +240 s, then
   +480 s, each counted from when AppDaemon last finished starting the app).
   Do **not** work the checker's own runbook. Instead:
   - While the detail says `retrying`, `restart of app … pending` or
     `AppDaemon has not finished starting app …`, the watchdog is still
     self-healing (in the last case it waits for AppDaemon to finish a start
     or restart before its next try). `record_note` the wake and skip.
   - Otherwise, pull the start-up traceback for the app named in the detail:
     `{namespace="home-automation", app="appdaemon"} |~ "<app name>|Unhandled exception|failed to start"`.
     Then **Escalate** with that traceback. The fix is code or config, which
     is not a Shepherd lever.
   - `missing again …s after it last registered (crash loop)` together with
     `brought it back but it did not stay registered` means the app starts
     but dies again soon after: restarts are spent and will not hold. Pull
     the traceback as above and **Escalate** as a crash loop. The leading
     duration is how long it has been down *this* time, not the whole episode.
   - `no checker app with checker_id '<id>' is configured` means another
     checker still declares `<id>` as a dependency but no app provides it
     (a typo, or an app that was removed). That is a config error: **Escalate**.
   - `automatic restarts are off` (`registration_restart_attempts: 0`, or an
     AppDaemon with no `restart_app()`; the controller logs "AppDaemon offers
     no restart_app()" at start-up in that case) or `AppDaemon's app list
     could not be read` means no restart is coming. Say which in the escalation.
     Pull the traceback as above and **Escalate**.
   - The alert resolves by itself once the checker registers, after the
     controller's usual improvement hold.
1. **Muted → SKIP entirely.** If `checkers.<id>.muted == true`, do nothing:
   no remediation, no page. A human silenced it deliberately (the spa, for
   example, is muted indefinitely because the hardware is physically broken).
2. **Repair already running → wait, don't stack.** If `repair_state.status`
   is `pending` or `in_progress`, the checker is self-healing and the
   controller is withholding the page under the repair-hold cap (1800s). Let
   it run; do not fire a second `start_repair`.
3. **Attempt budget exhausted → escalate.** ≥2 Shepherd remediation attempts
   for this checker in the last 6h → skip to **Escalate**.
4. **Fresh AppDaemon restart → re-check, don't remediate.** For about
   30–35 min after any AppDaemon restart, the `*_lights` MQTT checkers (and
   so the overall `sensor.health_check_status`) read `unknown` while they
   wait to hear from every device. That is by design and never pages. You
   can see the window directly: the checker's `checks[]` has `<device> MQTT`
   rows at `unknown` with detail `no MQTT data yet`, and Loki shows those
   checkers starting, one line per warming checker (prefixed with its app key):
   `{namespace="home-automation", app="appdaemon"} |= "ignoring first 5s for retained"`.
   The one case in that window that **does** page: a light whose HA state
   read fails reads `critical` rather than `warning`, because the cross-check
   only downgrades a failure when the device's MQTT side is healthy. Its
   `<device> State` row says `state: unavailable`, `state: unknown`,
   `state: not found` or `error: …`, with no `(MQTT ok)` suffix, beside
   `<device> MQTT` = `no MQTT data yet`.
   The `*_lights` checkers set no `supports_repair`, so `start_repair` is
   rejected and **Escalate** is the only lever; this gate holds it back.
   The action on *this* wake: `record_note` a deferral that names the
   device and an absolute deadline about 45 min after the restart, e.g.
   `post-restart warm-up; re-check <device> after <YYYY-MM-DD HH:MM>`, then
   skip. Notes persist in `alert_history`, so a bare "no action" would read
   to the **Idempotency** guardrail as a finished triage and every later
   wake would skip too. On the first wake after that deadline this gate no
   longer holds: re-triage from the top, and if the `<device> State` row is still
   bad it is a real outage → **Escalate**. Never wait on the failing
   device's own MQTT row: a dead device never publishes, so it stays
   `no MQTT data yet` for good. Write no deferral once the row has cleared;
   the episode is over. An `unknown` alone is worth a
   look only when, after about 45 min, most of a `*_lights` checker's
   devices still have a `no MQTT data yet` row. Count those rows in
   `checks[]` (it always keeps every non-ok row) against
   `checks_summary.total / 2` (each device has a `State` and an `MQTT`
   row). A single quiet device can stay `unknown` longer, since it leaves
   `unknown` only when it next publishes.
5. **Dependency first.** If the checker declares a `health_dependencies` entry
   (e.g. spa/locks depend on `cloud`, zigbee batteries depend on `zigbee`)
   and that dependency is itself critical, triage the dependency's runbook —
   the leaf alert is a symptom.

## Runbook index

| Runbook | checker_id | Repairable? | Built-in remediation |
|---------|-----------|-------------|----------------------|
| [spa.md](spa.md) | `spa` | yes | power-cycle `switch.spa_intouch3_switch` — **but muted indefinitely, skip** |
| [shade_gateway.md](shade_gateway.md) | `shade_gateway` | yes | PoE port-32 cycle of the PowerView gateway (auto, one/episode) |
| [protect.md](protect.md) | `protect` | yes | reload the `unifiprotect` config entry (auto, 1/hour) |
| [protect_batteries.md](protect_batteries.md) | `protect_batteries` | **no** | none — physical battery replacement |
| [shade_batteries.md](shade_batteries.md) | `shade_batteries` | **no** | none — disconnects owned by `shade_gateway`; real decline = replace |
| [fans.md](fans.md) | `fans` | yes | per-fan `script.zen32_hard_reset` scene-controller cycle |
| [movie_room_sonos.md](movie_room_sonos.md) | `movie_room_sonos` | yes | power-cycle UniFi PDU outlet 21 (`switch.power_distribution_hi_density_outlet_21`, labelled "Sonos Port"), confirming it came back on (auto; 10m dwell, one/outage) |
| [pve04.md](pve04.md) | `pve04` | yes, but **never by the Shepherd** | cuts the power of the Proxmox server at its PDU outlet, by strict rules (auto; 15m waiting time, one/outage, 6h apart, max 2/24h) — wait or escalate only |
| *(none)* | `app_start` | **no** | none. A waiting app starts by itself when `/media` answers. Critical means that an app gave up → **Escalate** with its traceback (`This app does not start`) from the AppDaemon log |
| *(any)* | any, with `alertname=HealthCheckerNotRegistered` | n/a | the controller restarts the app itself (max 3); then precondition 0 → **Escalate** with the start-up traceback |
| [`zwave.md`](zwave.md) | `zwave` | yes | ESPHome **software** restart of the TubesZB TCP bridge (auto; 5m dwell, 15m apart, max 3/24h, then it forces `critical` itself); beside it, controller `jammed`: pings of a range extender (auto, after 60s, max 6/h) — **never** power-cycle or PoE-cycle that board |

The runbooked checkers caused ~43 critical episodes/week before the v1.4.0
paging fixes and the auto-repair work — they are the highest-value triage
targets.
