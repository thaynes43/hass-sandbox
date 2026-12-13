# Panel gateway core (OP1024)

The FastAPI gateway between wall-panel displays and Home Assistant (HA).
It implements the [architecture decision](../docs/architecture.md). This
directory holds source and tests only: there is no deployment, live
credential or live HA connection.

## Inert by default

`panel_gateway.app` has no routes and starts nothing. A working app needs an
explicit `GatewayConfig` and transport:

```python
from panel_gateway.config import GatewayConfig, env_token
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from panel_gateway.transport import WebSocketsTransport

gateway = Gateway(config, transport=WebSocketsTransport(max_size=1 << 20, open_timeout=5))
app = create_app(gateway)  # /ws, /healthz, /metrics; lifespan starts the HA connection
```

`GatewayConfig` validates every field and fails closed:

- `ha_url` must be `ws://` or `wss://` with the path `/api/websocket`, and
  must not contain userinfo, a query or a fragment.
- `ha_token` is a callable, such as `env_token("NAME")`, that reads the
  credential from a named environment variable at connect time.
- `allowed_origins` lists exact origins.
- `displays` maps the SHA-256 digest of each display's session token to a
  display ID and profile ID. Plaintext tokens are never stored.

The ASGI server must also cap the frame size, for example `--ws-max-size 4096`,
because the gateway checks message size only after receiving a frame.

## Module map

| Module | Role |
| --- | --- |
| `policy.py` | Feature, view, profile and action declarations. Undeclared references are rejected. |
| `fixture.py` | Synthetic fixture policy shared with OP1025 and OP1027. |
| `config.py` | Explicit configuration, limits and token digests. |
| `protocol.py` | Strict wire parsing, server message builders and close codes. |
| `upstream.py` | The single HA WebSocket: authentication, explicit `subscribe_entities`, ping liveness, backoff and recovery. |
| `gateway.py` | Admission, per-display sessions, epochs, diffs, commands and telemetry. |
| `server.py` | FastAPI factory. |
| `transport.py` | Production `websockets` client, used only when configured. |
| `clock.py` | Injectable clock, so tests drive every timer deterministically. |

## Wire contract v1 (JSON, camelCase, one WebSocket at `/ws`)

### Admission

Admission happens before `accept`, so a refusal closes the handshake.

| Check | Failure |
| --- | --- |
| `Origin` header is an exact match | close `4403` |
| `panel_session` cookie digest is a configured display | close `4401` |
| The display's profile exists | close `4403` |
| Session caps (16 total, 2 per display) | close `1013` |

The client sends no identity or profile: the gateway resolves both from the
session cookie.

### Client to gateway

Every message must have exactly the keys shown. IDs match
`^[A-Za-z0-9._:-]{1,64}$`. JSON with duplicate keys, `NaN` or `Infinity`, or a
top-level value that is not an object is rejected. The gateway counts the size
limit in characters and in UTF-8 bytes, up to 4096.

| Message | Shape |
| --- | --- |
| hello | `{type:"hello",version:1,viewId,requestId}` (must be the first message, within 5 s) |
| view | `{type:"view",viewId,requestId}` |
| heartbeat | `{type:"heartbeat",id,available}` (echo of a gateway probe) |
| command | `{type:"command",requestId,epoch,actionId,args}` |
| telemetry | `{type:"telemetry",metrics}` (fixed numeric allowlist below) |

### Gateway to client

| Message | Shape |
| --- | --- |
| snapshot | `{type:"snapshot",requestId,viewId,epoch,seq:0,available,model,schemaVersion:1}` |
| diff | `{type:"diff",epoch,seq,changes,removed}` (keys are top-level model keys) |
| heartbeat | `{type:"heartbeat",id,available}` |
| result | `{type:"result",requestId,status}` with status `accepted`, `confirmed`, `rejected` or `error` |

### Behaviour

- **Epochs.** Every accepted `hello` or `view` gets a snapshot under a new epoch,
  even for the same view. Epochs come from one gateway-wide counter, so an epoch
  from an earlier connection never matches a later one. Diffs carry only the
  current epoch, with `seq` 1, 2, 3 and so on. A burst of upstream changes is
  coalesced into one diff holding the latest state. A model key whose entity is
  unknown or unavailable is removed.
- **Views.** A view must be declared and also allowed by the profile. An
  unknown or disallowed view in `hello` or `view` closes the socket with
  `4403` before any state is sent.
- **Commands.** The gateway checks, in order:
  1. The request ID has not been used before for this display. The last 256
     are kept, across reconnects. A reused ID is rejected and never replayed.
  2. The command rate allows it (5 burst, 2 per second).
  3. The epoch is the current epoch.
  4. The action is declared and allowed by the profile.
  5. The action's feature is in the current view.
  6. The arguments have exactly the declared keys and types; booleans must be
     JSON `true` or `false`.
  7. HA is available.
  8. The snapshot came from the current HA connection (upstream generation).
  9. The view's scope is initialised: the snapshot was sent `available:true`
     and HA has sent the first event for every entity the view reads.

  Failing checks 1–6 or 8 returns `rejected`; HA being down or check 9 returns `error`. In both
  cases no service is called. A command that passes is queued (at most 8 per
  session) and dispatched one at a time. At dispatch the gateway checks the
  epoch, the profile, HA availability, the upstream generation and the view's
  scope again, and the upstream refuses a call bound to an earlier generation,
  or to an entity whose first event it has not received, before sending it. This is how a command delayed
  behind an in-flight one becomes `rejected` after navigation. The fixed target
  is resolved server-side. The upstream refuses any `(domain, service, entity)`
  outside the declared set before sending anything.
- **Results.** The HA acknowledgement produces `accepted`. `confirmed` needs,
  within 3 s and on the same HA connection, a state event for the target
  entity received after the call was sent (it may arrive before the ACK). When
  the call's result carries an HA context, only an event with that context
  counts. The state HA reported with that event must then match the action's
  confirmation rule; it is never combined with a later value from another
  actor. Without a context, any event after the call counts, each judged on its
  own reported state. Each entity keeps its last 8 events, so a correlated event
  pushed out by later traffic does not confirm. The ACK alone, the cached state,
  or a change made by another context never confirms, so a no-op command (lamp already on, `on:true`) ends in
  `error`. An HA failure or a lost connection during
  dispatch is `error`. Commands are dropped on disconnect and never replayed.
- **Command errors versus protocol errors.** A malformed command with a valid
  `requestId` is answered with `rejected`, and the session stays open. Any
  other malformed message, a binary frame, a second `hello` or an unknown type
  closes the socket with `4400`. An oversized message closes it with `1009`.
  Inbound traffic is limited to 40 burst and 20 messages per second;
  exceeding that closes with `4429`.
- **Subscription scope.** The upstream subscribes only the entities of the
  views that connected displays have open and are authorised for. The scope
  moves with `hello`/`view` (`unsubscribe_events`, then `subscribe_entities`
  with the explicit list) before the snapshot is sent, and is released when a
  display disconnects. An empty scope sends no subscription at all, since HA
  reads a missing or empty list as every entity. No display open, or only
  views with no entities (`rooms`), means no subscription.
- **Heartbeat.** The gateway sends a probe every 5 s, and immediately on any
  change in HA availability. The client echoes the probe. If no matching echo
  arrives for 15 s, the gateway closes with `4408`.
- **Recovery.** When HA is lost, the gateway sends a probe with
  `available:false` and keeps the last authoritative values. It retries with
  full jitter capped at 2 s, a 5 s attempt timeout, and a 5 s ping and pong
  liveness check. A native socket closure, including one during a service
  send, is handled as a lost connection: the command gets `error` and the
  session stays open. After reconnecting it authenticates, subscribes the
  current scope only, and replaces its cache from the first `a` event. That
  starts a new upstream generation. Each display gets `available:true`, then a
  fresh snapshot of its current view under a new epoch, reusing the `requestId`
  of the `hello` or `view` that opened the view. Commands carrying a
  pre-restart epoch are rejected. A snapshot reports `available:true` only once
  HA has sent the first event for that view's scope. A view opened while the
  scope is still moving, including one changed during the reconnect handshake,
  gets `available:false` and no diffs, and its fresh snapshot follows as soon as
  the scope is subscribed.
- **Telemetry.** Allowed fields are `tapMs`, `longTaskMs`, `longTaskCount`,
  `heapBytes`, `reconnectCount` and `reconnectMs`. Values must be finite
  numbers within fixed ranges, and at most one report is accepted per 10 s.
  An invalid or too-frequent report is dropped and logged, and the session
  stays open. `/metrics` shows the count, sum and maximum for each field.
- **Health.** `/healthz` returns 200 `{status:"ok",upstream:"available"}` or
  503 `{status:"degraded",upstream:"unavailable"}`. `/metrics` holds counters
  and denial reasons only, with no entity IDs, display IDs or tokens.
- **Logs.** Every denial is logged as `deny reason=<fixed reason> display=<id>`.
  Client-supplied strings, tokens and payloads are never logged.

### Fixture mapping

The fixture model is `{lamp:{on:boolean}}`, read from `light.fixture_lamp`. The
action `lamp.set` with arguments `{on:boolean}` calls `light.turn_on` or
`light.turn_off` on that one entity. There is no other control.

| View | Model keys |
| --- | --- |
| `home` | `lamp` |
| `rooms` | none |
| `rooms/kitchen` | `lamp` |

| Profile | Views | Actions |
| --- | --- | --- |
| `everyday` | all three | `lamp.set` |
| `readonly` | `home` | none |

## Tests and smoke

The tests use a fake clock, an in-process synthetic HA at `/api/websocket` with
a test-only identity, and an ASGI driver in the same event loop. Only the
transport test opens a socket, a loopback server bound to `127.0.0.1`. Nothing
connects to a live system.

```sh
cd panel/gateway
uv sync --locked
nice -n 19 uv run --locked ruff check .
nice -n 19 uv run --locked mypy panel_gateway tests
nice -n 19 uv run --locked pytest
# Smoke: handshake, snapshot, command, then HA restart and recovery drill
nice -n 19 uv run --locked pytest -q tests/test_protocol.py -k "wire_shape or accepted_then_confirmed or reconnect_drill"
```
