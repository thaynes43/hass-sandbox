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
| `{"type":"telemetry","metrics"}` | At most once per 60 s, only on a live session. |

**Gateway to client**

| Frame | Accepted when |
| --- | --- |
| `snapshot` | `requestId` equals the latest `hello` or `view` request on this connection, `viewId` equals the requested view, `epoch` is a positive integer above every epoch already accepted on this connection, `seq` is `0`, `schemaVersion` is `1`, `model` is an object and `available` is boolean. It replaces the whole model. Anything else is dropped, so an earlier request or older epoch never replaces the model. Epochs may start again on a new connection. |
| `diff` | A snapshot is active (none outstanding) and `epoch` equals the active epoch. `seq == last + 1` applies: each key in `changes` replaces that top-level model key and each name in `removed` deletes one. `seq <= last` is dropped. `seq > last + 1` is a gap: the client sends `view` for the same view and ignores diffs until its snapshot arrives. |
| `result` | `requestId` matches a command still in flight. `accepted` keeps it pending. `confirmed` ends pending. `rejected` and `error` end pending with feedback. Results for unknown or finished requests are dropped. |
| `heartbeat` | Always. Sets upstream availability and is echoed. |

**Controls** are enabled only when the socket is open, the snapshot for the
latest request has been accepted, the gateway reports upstream available and
liveness is not lost. A refused tap sends nothing.

**Commands.** The tap sets pending and shows the optimistic value. One
command per action ID may be in flight. On `rejected`, `error`, disconnect or
three seconds without `confirmed`, pending clears, feedback shows for five
seconds and the display returns to the last authoritative value. After
`confirmed` the value stays until a diff or snapshot covers it. Optimistic
values are shown only for the epoch they were sent in.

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

**Telemetry.** Only these integers are sent, each clamped to a fixed range:
`tapCount`, `tapP95Ms`, `tapMaxMs`, `longTaskCount`, `longTaskMaxMs`,
`longTaskTotalMs`, `heapUsedBytes` (where the engine exposes it),
`reconnectCount`, `reconnectMaxMs`, `reconnectTotalMs`. Tap samples are capped
at 256. No text, URL, entity ID or identifier is collected.

**Version reload.** The build writes `version.json` (`{"version":"<release>+<digest>"}`).
The client reads it at load as its baseline and every five minutes after. A
different value reloads the page once there has been no touch for 60 s and no
command is pending.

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
6. Edit `dist/version.json` to another value. With no touch, the page reloads
   within about six minutes; while tapping it does not.

Stale banner, reconnect and rejected commands need a gateway that can fail.
They are covered by the unit tests here and by the OP1027 fixture gates.
