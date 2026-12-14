# OP1027 synthetic fixture and budget checks

OP1022 defines the Panel protocol. These fixtures supply inputs for
OP1024 and OP1025 integration without a Home Assistant account or household records.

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
wrong browser or throttle. The R3 scope tests give `measureScope` recorded
subscription frames. They reject absent, empty or mislabelled evidence,
unfiltered frames, unlisted entities, extra, missing and duplicate entities,
a landing view other than Home, and a Home scope over 150 entities. The R10
tests give `measureRecovery` synthetic monotonic boundary timestamps at each
limit. They cross each limit and reject missing, mislabelled, nonfinite and
out-of-order timestamps, and unchanged readings. They also reject a drop that
admitted the display or saw no retry. The R9 tests give `measureSoak` and
`measureBurst` constructed soak reports. They reject a short or unwarmed window,
clocks that disagree, fewer than three, uneven, unforced or warmup samples, a
heap over 50 MB or growing over 5 MB/day, no bursts, a burst without
intermediate fresh readings in each third, a final-value-only burst, readings
that went backwards or were never sent, a wrong rate, late convergence, and any
reload, crash or page error. These checks yield no browser measurements.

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
`home` and `rooms/kitchen`. The `rooms` list has an empty model, and resolves the typed intent
`lamp.set({on:boolean})`. Snapshot sequence starts at zero per positive epoch.
Diffs replace top-level model values and remove named top-level keys. Use
fresh request IDs for navigation, resync and commands, and only the latest
snapshot and contiguous active-epoch diffs. Acceptance leaves a command
pending until authoritative confirmation. Echo the heartbeat ID and
availability.

## CI coverage

The fixture job runs these tests and then opens the standalone trial and
diagnostic page in Chromium 134, sequentially. Both pages are required.
The trial suite checks the artifact digest and drives simulated controls.
The diagnostic suite checks offline loading, event timing and API fallbacks.
These browser runs measure desktop behavior only.

The connected LAN run in `panel/runtime/tests/connected.cjs` supplies desktop
R10 evidence from synthetic loopback faults. It covers no physical sleep,
WiFi loss or hardware. Full integrated measurements remain open under OP1027. The budget validator
requires a report from the real client, gateway and loopback mock. During a
burst, sample fresh authoritative changes throughout the burst. The final lamp
value alone cannot prove delivery because an even number of toggles returns
it to the initial state. The two-hour R9 soak runs only in the manually
dispatched `Panel soak` workflow; see `panel/runtime/README.md`. Never run it locally.
