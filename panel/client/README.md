# Panel client shell (OP1025)

Svelte 5, strict TypeScript and Vite, built for `chrome134`. The shell owns
routing, connection state, command feedback, layout order, version reload and
telemetry. It follows the [architecture decision](../docs/architecture.md).
Everything shown at this stage is synthetic fixture content.

## Layout of the code

| Path | Holds |
| --- | --- |
| `src/core/` | Framework-free logic, tested under Node: `protocol`, `session`, `fixture-gateway`, `ws-transport`, `layout`, `modules`, `router`, `telemetry`, `version`, `store`. |
| `src/shell/` | Browser wiring (`runtime.ts`), the module registry and `ModuleSlot.svelte`, which gives each slot its own loader and error boundary. |
| `src/views/` | Fixture views for Home, rooms, feature routes and diagnostics. |
| `src/styles/app.css` | Material 3 role tokens and the Everyday feel from the Panel 2.1 study. |
| `src/lib/ui/` | Reserved for the component story (OP1026). The shell does not write there. |

Routes are hash routes, so any static host can serve the build: `#/` Home,
`#/rooms`, `#/rooms/kitchen`, `#/features/calendar`, `#/features/timers` and
`#/diagnostics`. Route, slot and feature IDs are stable and independent of
labels and filenames. Home renders `EVERYDAY_LAYOUT` in this display's saved
order. Slot order is the only thing the client stores (`localStorage`,
key `panel.layout.<display>.<layout>`).

## Data source

The build variable `VITE_PANEL_TRANSPORT` selects the transport.

- Unset (default): the in-memory fixture gateway in `src/core/fixture-gateway.ts`.
  It opens no socket. The only requests are the page's own assets and
  `version.json`.
- `ws`: one WebSocket to `/ws` on the origin that served the page. The address
  comes from `location`. No origin, host, token or identity is compiled in.

## Wire behavior

JSON text frames with camelCase keys. A frame that is not valid JSON, has an
unknown `type` or fails a field check is dropped and counted (Diagnostics,
"Dropped frames"). Unknown extra fields are discarded.

**Client to gateway**

| Frame | When |
| --- | --- |
| `{"type":"hello","version":1,"viewId":"home","requestId"}` | First frame on every connection. `viewId` is always `home`. |
| `{"type":"view","viewId","requestId"}` | On navigation to a route with a gateway view, on a diff gap, and straight after `hello` when the current route's view is not `home`. A new request ID every time. Navigating to the view already requested sends nothing. |
| `{"type":"command","requestId","epoch","actionId","args"}` | At the tap, only while controls are enabled. `epoch` is the active epoch. Never queued, retried or replayed. |
| `{"type":"heartbeat","id","available"}` | Echo of each gateway heartbeat with the same `id` and `available`. |
| `{"type":"telemetry","metrics"}` | At most once per 60 s, only on a live session, and only with the six gateway fields listed under Telemetry. |

**Gateway to client**

| Frame | Accepted when |
| --- | --- |
| `snapshot` | `requestId` equals the latest `hello` or `view` sent on this connection, `viewId` equals the requested view, `epoch` is a positive integer above every epoch already accepted on this connection, `seq` is `0`, `schemaVersion` is `1`, `model` is an object and `available` is boolean. It replaces the whole model and starts a new epoch. The same request ID is accepted again under a strictly newer epoch: that is the gateway's recovery snapshot. Anything else is dropped and counted, with no resync and no reconnect: an earlier request (a view navigated away from), a replay, an equal or older epoch, or a view other than the one requested. Epochs may start again on a new connection. |
| `diff` | A snapshot is active (none outstanding) and `epoch` equals the active epoch. `seq == last + 1` applies: each key in `changes` replaces that top-level model key and each name in `removed` deletes one. `seq <= last` is dropped. `seq > last + 1` is a gap: the client sends `view` for the same view and ignores diffs until its snapshot arrives. |
| `result` | `requestId` matches a command still in flight. `accepted` keeps it pending. `confirmed` ends pending. `rejected` and `error` end pending with feedback. Results for unknown or finished requests are dropped. |
| `heartbeat` | Always. Sets upstream availability and is echoed. `available:false` disables controls and cancels pending commands. `available:true` alone never re-enables controls. |

**Controls** are enabled only when the socket is open, the snapshot for the
latest request has been accepted, the gateway reports upstream available,
liveness is not lost, and no outage has been reported since that snapshot. A
refused tap sends nothing.

**Upstream recovery.** The gateway reports a lost Home Assistant with a
heartbeat `available:false`, then `available:true`, then a snapshot of the
current view under a new epoch that reuses the request ID of the `hello` or
`view` that opened the view. A short outage may arrive as `available:true` and
the snapshot only. The client:

1. On `available:false`: disables controls, keeps the last model on screen and
   cancels every unconfirmed command with the feedback "Home Assistant is
   unavailable. Change not confirmed." Nothing is re-sent. A later `result` for
   a cancelled command is dropped.
2. On `available:true`: keeps controls disabled and shows "Connecting." The
   epoch in hand predates the outage, and the gateway rejects commands on it.
3. On the recovery snapshot: replaces the model, adopts the new epoch and
   enables controls. A snapshot whose own `available` is `false` leaves them
   disabled until the next one.

If no snapshot follows `available:true` within five seconds, the client sends
one `view` for the current view. That request then has the usual five seconds
before the connection is replaced. Navigation during recovery sends its own
`view`, whose snapshot is the one that counts; the recovery snapshot of the
view left behind is dropped.

**Commands.** The tap sets pending and shows the optimistic value. One
command per action ID may be in flight. On `rejected`, `error`, disconnect,
upstream unavailable or three seconds without `confirmed`, pending clears,
feedback shows for five seconds and the display returns to the last
authoritative value. The feedback for a missing confirmation, a lost
connection and an outage says "Change not confirmed": the command may have
reached the device, so the client does not claim that nothing changed.
`confirmed` ends the command and removes the optimistic value: the display is
the latest model again, and the next tap starts from it. The client does not
depend on the order of a `diff` and the `confirmed` result. A confirmation
reports a value seen at some point after dispatch, so it can arrive before the
`diff` that carries that value, after a later `diff` that changed the value
back elsewhere, or with both changes merged into no `diff` at all. In each
case the model is whatever the accepted diffs have made it, and `confirmed`
only ends the command. The fixture happens to send the `diff` first and
`confirmed` second; nothing relies on that. Optimistic values are shown only
for the epoch they were sent in.

**Liveness and reconnect.** Any valid frame counts as liveness. Eight seconds
without one marks the session stale, closes the socket and reconnects; the
banner shows at once. A connect or view request with no accepted snapshot
within five seconds is abandoned the same way. Retries wait 250 ms, doubling to
a cap of 2 s; jitter only shortens the wait. Retries continue without any
browser event. `online`, `pageshow` and becoming visible retry immediately,
and replace an open socket whose liveness is overdue. One socket exists at a
time and frames from an earlier socket are ignored. While stale the last model
stays on screen with controls disabled.

**Fixture gateway.** Views `home`, `rooms` and `rooms/kitchen`, model
`{"lamp":{"on":boolean}}`, action `lamp.set` with `{"on":boolean}`. It answers
`accepted`, then a `diff` and `confirmed` 150 ms later, sends a heartbeat every
4 s, rejects a stale epoch, unknown action or bad arguments, ignores a repeated
request ID and sends no snapshot for a view outside the fixture set.

**Telemetry.** The collector keeps ten integer aggregates on the device for
Diagnostics (`tapCount`, `tapP95Ms`, `tapMaxMs`, `longTaskCount`,
`longTaskMaxMs`, `longTaskTotalMs`, `heapUsedBytes`, `reconnectCount`,
`reconnectMaxMs`, `reconnectTotalMs`). They never go on the wire under those
names. `metrics` holds only the gateway's allowlist (`TELEMETRY_FIELDS` in
`panel/gateway/panel_gateway/protocol.py`), mapped in `toWireMetrics` and
applied by the session to whatever it is asked to send:

| Wire field | Range | Source aggregate | Sent when |
| --- | --- | --- | --- |
| `tapMs` | 0 to 60000 | `tapP95Ms`, the 95th percentile tap to paint | `tapCount` is above 0 |
| `longTaskMs` | 0 to 60000 | `longTaskMaxMs`, the longest long task | `longTaskCount` is above 0 |
| `longTaskCount` | 0 to 10000 | `longTaskCount` | always |
| `heapBytes` | 0 to 8589934592 | `heapUsedBytes`, the last reading | the engine exposes it |
| `reconnectCount` | 0 to 10000 | `reconnectCount` | always |
| `reconnectMs` | 0 to 600000 | `reconnectMaxMs`, the longest reconnect | `reconnectCount` is above 0 |

Each duration is the window's p95 (taps) or maximum (long tasks, reconnects),
never a total. A source that is absent, not a number, not finite or negative
is rejected: the field is left out, not defaulted. A value above the range is
sent as the range's maximum. Values are integers. No other key is ever sent,
and a report with no valid field is not sent. The gateway drops a whole report
for one unknown key or out-of-range value, so the tests pin the exact JSON
keys and both ends of every range. Tap samples are capped at 256. No text,
URL, entity ID or identifier is collected.

**Version reload.** The build computes one version,
`<release>+<digest of the build inputs>`, compiles it into the client and writes
it to `version.json`. The running client compares its own compiled version with
the served file at load and every five minutes. The first fetch is never the
baseline, so an old build that was cached or in flight during a deploy sees
the new version on its first read. If the file cannot be read, nothing happens
and it is read again at the next poll. A different served version shows
"Update ready" and loads the new build once there has been no touch for 60 s
and no command is pending. A reload that had to wait for that reads
`version.json` again at the moment the display is idle and acts on that read
only: it reloads for the version served then, and not at all if the build is
no longer behind or the file cannot be read. Touch and pending commands are
checked again after that read returns, and a touch during it starts the wait
over. The load keeps the hash route and adds
`?panelVersion=<served version>&panelReload=<attempt>`, which makes it a fresh
document request and tells the next page what it was reloaded for and how many
times. A page that still does not match that version (a cached index, a
half-finished rollout) retries: it waits 2 minutes, doubling per retry up to
30, reads `version.json` again, and reloads only if that version is still
served, the display is idle and no command is pending. One version gets at
most four reloads in total; after that the page stays put until a different
version is served, which starts again at one. A page reloads at most once in
its life, so there is no loop. Nothing is stored for this, so it behaves the
same with browser storage disabled. An address with a target and no count
counts as one reload, and a count that cannot be read counts as used up.

## Checks

Run serially from `panel/client`, as CI does:

```sh
npm ci --no-audit --no-fund
npm run lint
npm run check
npm test
npm run build
npm run check:bundle
```

Tests use a mock transport and Node's fake timers. No test opens a socket,
starts a browser or reads the clock.

## Browser smoke

Not run by the shell story. From `panel/client` after `npm run build`, serve
`dist/` with `npx vite preview --host 127.0.0.1 --port 4173` and open
`http://127.0.0.1:4173/` at 1920 × 1080.

1. Home shows five tiles and no banner after load. The Network tab shows at
   most ten requests, all same origin, and no WebSocket.
2. Tap the lamp: it reads "Turning on" at once, then "On".
3. Use the rail: Rooms, then Kitchen. The lamp is still on. Calendar and
   Timers show placeholders.
4. Diagnostics, "Seed a module fault": the drill becomes a fault tile, the
   rest of the page and the rail still work, and "Module faults" counts up.
   Clear the seed, then "Try again" restores it.
5. Reload on `#/rooms/kitchen`: it opens on Kitchen.
6. Diagnostics shows the same "Version" and "Served version". Edit
   `dist/version.json` to another valid value and reload the page: "Served
   version" changes at once and "Update ready" shows. With no touch for 60 s
   the address gains `?panelVersion=<that value>&panelReload=1` and the page
   loads again. The edited value never matches the build, so it retries with
   `panelReload=2`, `3` and `4` after 2, 4 and 8 idle minutes and then stops.
   While tapping it does not reload at all.
7. Diagnostics, "Sent to gateway" (after the first report, 60 s) lists only
   `tapMs`, `longTaskMs`, `longTaskCount`, `heapBytes`, `reconnectCount` and
   `reconnectMs`.

Stale banner, reconnect, upstream recovery and rejected commands need a
gateway that can fail.
They are covered by the unit tests here and by the OP1027 fixture gates.
