# OP1027 synthetic fixture and budget checks

OP1022 defines the Panel protocol. The fixtures in this directory exercise
OP1024 and OP1025 without a Home Assistant account or any household records.

## Lightweight checks

From the repository root with the Node version in `panel/client/.node-version`:

```sh
nice -n 19 npm --prefix panel/tools ci --ignore-scripts --no-audit --no-fund
nice -n 19 node --test --test-concurrency=1 panel/tools/*.test.mjs
```

The tests start the mock on an ephemeral IPv4 loopback port and run a short
synthetic protocol and fault sequence. The budget tests use deliberately
constructed reports and cross each threshold in turn. They also reject
missing, nonnumeric and nonfinite metrics, an unmeasured scaffold, and the
wrong browser or throttle. These checks yield no browser measurements.

## Home Assistant fixture wire behavior

Run the fixture by itself for a gateway integration. Generate the token for
this run and pass the same value to the gateway's fixture configuration
through its environment. Keep it out of command arguments, URLs and logs.

```sh
export PANEL_MOCK_HA_TOKEN="$(node -e 'process.stdout.write(require("node:crypto").randomUUID())')"
nice -n 19 node panel/tools/mock-ha.mjs --synthetic-loopback 8765
```

The listener is fixed to `127.0.0.1` and accepts one endpoint,
`ws://127.0.0.1:8765/api/websocket`. This mock makes no outbound connections.
The exact exchange is:

1. Server sends `auth_required` with a synthetic `ha_version`. Send
   `{"type":"auth","access_token":…}` with the generated value. The server
   sends `auth_ok` or `auth_invalid` and closes on failure.
2. Send `{"id":1,"type":"subscribe_entities","entity_ids":["light.fixture_lamp"]}`.
   The successful `result` contains `result:null`. The next frame is an
   `event` with the same ID and `event.a["light.fixture_lamp"]` containing
   compressed `s` (`"on"` or `"off"`), `a` (empty attributes), `c` (context
   ID), and `lc` (Unix time in seconds). Missing, empty, augmented and unknown
   scopes receive an `unauthorized` result. Authenticated command IDs are
   unique positive safe integers and increase for each connection.
3. Send `{"id":2,"type":"call_service","domain":"light","service":"turn_on","target":{"entity_id":"light.fixture_lamp"}}`
   or use `turn_off`. The only optional arguments are empty `service_data`
   and `return_response:false`. The successful result contains a synthetic
   `context` object. A change then arrives on each active subscription in
   `event.c["light.fixture_lamp"]["+"]` with the authoritative `s`, matching
   context ID `c`, and change time `lc`. A successful same-state call emits
   no change. Unknown targets, services and arguments have zero effects.
4. `ping` returns `pong` with the request ID. `unsubscribe_events` names the
   original subscription ID in `subscription`. Unsupported commands return
   an error.

For controlled faults, import `startMockHa({synthetic: true, token})` from
`mock-ha.mjs`. It returns `url`, `close()`, `audit()`, `burst()`, `drop()`
and `restart()`. `burst()` alternates the lamp at 20 ms intervals for up to
60 seconds and returns the number of changes applied. A shorter multiple of
20 ms gives a bounded drill. `drop(durationMs)` abruptly severs the upstream
TCP connection and preserves the state. `restart(durationMs)` sends close code
1012 and resets the lamp to off. Both reject upgrades with HTTP 503 until
ready and return the monotonic time at which upgrades resume. Existing
subscriptions end and must be rebuilt. The default drop is 60 seconds and
the default restart is one second. Both cancel an in-flight burst.

The separate [Panel transcript](../fixtures/panel-wire.json) gives the
camelCase `/ws` examples for initial navigation, stale view and command
rejection, authoritative lamp confirmation, and heartbeat echo. It is a
test-data example of the Panel side of the gateway, with no household data.
The gateway projects `light.fixture_lamp` to `{lamp:{on:boolean}}` for
`home`, `rooms`, and `rooms/kitchen`, and resolves the typed intent
`lamp.set({on:boolean})`. Snapshot sequence starts at zero per positive epoch.
Diffs replace top-level model values and remove named top-level keys. Use
fresh request IDs for navigation, resync and commands, and only the latest
snapshot and contiguous active-epoch diffs. Acceptance leaves a command
pending until authoritative confirmation. Echo the heartbeat ID and
availability. The transcript's empty telemetry map represents the frame
shape only. OP1022 controls the validated, bounded telemetry fields.

## CI evidence

The `budget` job uses Playwright 1.51.1 and checks the Chromium 134 major at
runtime. The browser and its child processes run muted and serially under
`nice -n 19` with one page and provisional 6× CDP CPU throttling. Each scenario
runs on GitHub's Ubuntu runner in a fresh network namespace with only the
loopback interface enabled. Tooling and the built assets are prepared before
entering it. The numeric report and job summary contain no request addresses
or raw runtime logs.

- Scaffold smoke uses the actual built scaffold and reports bundle, cold and
  warm requests, idle long tasks and heap. Its observations cannot satisfy
  the integrated budget check.
- Integrated mode requires both the client and gateway. Cold and warm
  loads use the same fresh browser context. CDP counts HTTP requests and
  WebSocket upgrades, cache misses and transferred bytes, and calculates
  gzip bytes for initial script and stylesheet response bodies. A complete
  idle minute supplies the long-task counts. The gate measures R3 against
  the mock's actual subscription audit and a deliberate unfiltered request.
- Integrated recovery times the fresh authoritative UI after HA restart
  and after a full Panel WebSocket link drop, plus the first successful
  fixture tap after an emulated wake. The two-hour CI soak samples
  post-collection Chromium heap during repeated 50/s bursts, projects the
  measured growth rate to 24 hours, and detects reload or crash. Physical
  sleep, the seven-day soak and the measured device calibration remain
  device evidence. The 5 MB/day projection is a CI screen for growth.
- Gitleaks scans tracked Panel source and the workflow, the built bundle,
  and the fixture runtime log with redaction and no raw output. The runner
  also checks that its own generated identity never appears in the fixture
  runtime log. This provides CI scan evidence for R13. Live identity and
  local-only permission acceptance belong to the separately approved pilot.
- The existing client and gateway checks still run. The aggregate accepts
  the budget job skipping only on positively detected non-Panel changes.
  A missing adapter, failed measurement or absent metric fails the budget
  gate and the aggregate. A workflow-only change runs Panel checks.

### Coordinator integration seam

Provide `panel/tools/budget-integration.mjs` in the integrated tree. Export
`async start({mock, token, dist, runtimeLog})`. Start the OP1024 gateway with
`mock.url` and the generated synthetic token, serve the OP1025 build in
`dist` on its same loopback origin (possibly through a loopback fault proxy),
and capture sanitized runtime output at `runtimeLog` before closing. The
job prepares the locked gateway environment at `panel/gateway/.venv`. The
returned object supplies:

- `origin`, an `http://127.0.0.1:<port>` origin, and `close()`.
- `waitForLamp(page, on)`, which waits for the real UI to render the requested
  authoritative state with enabled controls. `tapLamp(page, on)` operates
  the real fixture control. `waitForStale(page)` checks the actual stale
  indicator and disabled controls.
- `disconnectPanel(page, durationMs)`, which immediately cuts the Panel
  WebSocket and refuses reconnects for at least the specified duration.
  Return the `performance.now()` timestamp at link restoration from the same
  Node process. Do not dispatch an online or offline browser event. This is
  independent of the mock's HA upstream drop method.
- `sleepPanel(page)` and `wakePanel(page)`, which exercise a browser lifecycle
  transition through the actual client. The runner times wake through the
  first confirmed lamp tap. These functions supply a CI surrogate for
  physical screen sleep.
- `inspectHome()` returning `{viewsInspected, violations}` from the actual
  Home definition (R11, OP1013 section 11). `inspectStylesAndTimers()`
  returning `{filesInspected, violations}` from real lint of production
  styles and timers (R12). A zero inspection count fails. Inspect live
  video, refreshing stills, photo rotation, media browsers, expanded
  calendars, school detail, iframes, history, templated Markdown, mounted
  popups, automatic height/content rotation, and third-party scripts/fonts
  for R11. Inspect blur, backdrop filters, layout-changing animation and
  intervals below 1000 ms while idle for R12.

Full runs are through **Panel CI** after the coordinator opens its PR. To
validate a captured full report independently using only Node:

```sh
nice -n 19 node panel/tools/budget.mjs /path/to/panel-budget-full.json
```

Run the identical command against a copy of an integrated report with any
required metric removed to verify a nonzero exit. The script also rejects a
scaffold report. OP1015/OP1017 can update the throttle and thresholds in
`budget.mjs` when calibrated readings exist.
