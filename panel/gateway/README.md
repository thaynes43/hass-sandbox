# Panel gateway core (OP1024)

The FastAPI gateway between wall-panel displays and Home Assistant (HA).
It implements the [architecture decision](../docs/architecture.md). This
directory holds source and tests only, with no live credential. The
[runtime](../runtime/README.md) starts it, and haynes-ops
(`home-automation/panel-gateway`) runs the image.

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
| `checker_rows.py` | Projects Home Health statuses and read-only results from the existing checker subscription (OP1329, OP1393). |
| `board_ideas.py` | What the Board suggests: ready drawings (`board_drawings.json`) with a small picture of each, ready words and ideas for AI. Also the AI desk of the Vestaboard app in the words of the screen. |
| `board_readings.py` | The readings a message on the Board can hold, by name: the list, the wording and the placeholders the controller fills in. |
| `board_shown.py` | Reads the flaps of the Vestaboard itself (`sensor.vestaboard_message`) beside Home, in place of the frame its controller chose. |
| `board_status.py` | Restricts the Board preview to published display status, sleep times, queue and upcoming schedule. |
| `lunch_week.py` | Projects the selected schools' seven-day menu rows and every listed school's published months within the date limit. |
| `schedule_glance.py`, `schedule_week.py`, `schedule_cycle.py` | Build the Schedule card, dated classes and six-day rotation. |
| `fixture.py` | Synthetic fixture policy shared with OP1025 and OP1027. |
| `connected.py` | Connected read-only policy (OP1119): `load_policy(data)` validates the private binding supplied at runtime from outside the repo; `project_view(policy, view_id, states, attributes)` is the same projection the gateway sends, for an independent HA inventory audit. |
| `config.py` | Explicit configuration, limits and token digests. |
| `protocol.py` | Strict wire parsing, server message builders and close codes. |
| `upstream.py` | The single HA WebSocket: authentication, explicit `subscribe_entities`, ping liveness, backoff and recovery. |
| `gateway.py` | Admission, per-display sessions, epochs, diffs, commands and telemetry. |
| `server.py` | FastAPI factory. |
| `transport.py` | Production `websockets` client, used only when configured. |
| `clock.py` | Injectable clock, so tests drive every timer deterministically. |
| `calendar_feed.py` | Optional seven-day Home calendar feed (OP1156) over HA's read-only `GET /api/calendars/{entity_id}`. Inert unless a fetcher is passed. |
| `health_actions.py` | Check again, mute, unmute and clear the alert history through the health controller's own relay script. |
| `calendar_layout.py` | The days of a calendar view, the place of each event in it, and the names of its dates. |
| `calendar_actions.py`, `card_http.py` | Serve on-demand calendar ranges and enforce separate access for viewers and controllers. |

## Wire contract v1 (JSON, camelCase, one WebSocket at `/ws`)

### Admission

Admission happens before `accept`, so a refusal closes the handshake.

| Check | Failure |
| --- | --- |
| `Origin` header is an exact match | close `4403` |
| `panel_session` cookie digest or trusted ingress address matches a configured display | close `4401` |
| The display's profile exists | close `4403` |
| Session caps (16 total, 2 per display by default) | close `1013` |

The gateway resolves identity and profile from the session cookie in token
mode. In read-only LAN mode the [runtime](../runtime/README.md) uses the
address supplied by its trusted ingress and allows six sockets per address.
The 16-socket limit still applies across all addresses.

### Client to gateway

Every message must have exactly the keys shown. IDs match
`^[A-Za-z0-9._:-]{1,64}$`. JSON with duplicate keys, `NaN` or `Infinity`, or a
top-level value that is not an object is rejected. The gateway counts the size
limit in characters and in UTF-8 bytes, up to 4096.

| Message | Shape |
| --- | --- |
| hello | `{type:"hello",version:1,viewId,requestId,build?}` (must be the first message, within 5 s). `build` is the version of the client, for the log only: `Panel connected: build 0.22.0+0a1b2c3d4e5f, control display` (or `viewer`), one line per connection, without an address or a name. A client that names none is `build not named` |
| view | `{type:"view",viewId,requestId,given?}`. `given` holds the numbers of the card commands that have not ended on the view it leaves, at most 32 (see "Leaving a view") |
| heartbeat | `{type:"heartbeat",id,available}` (echo of a gateway probe) |
| command | `{type:"command",requestId,epoch,actionId,args,heard?}`. `heard` comes with door and lock commands only: how many ms ago the display read the last heartbeat or snapshot |
| telemetry | `{type:"telemetry",metrics}` (fixed numeric allowlist below) |

### Gateway to client

| Message | Shape |
| --- | --- |
| snapshot | `{type:"snapshot",requestId,viewId,epoch,seq:0,available,model,schemaVersion:1,grants?,heard?,given?,cards?}`. `heard: true` and `given: true` come with `grants` and say that a command and a `view` may carry these fields |
| diff | `{type:"diff",epoch,seq,changes,removed}` (keys are top-level model keys) |
| heartbeat | `{type:"heartbeat",id,available}` |
| result | `{type:"result",requestId,status}` with status `accepted`, `confirmed`, `rejected` or `error` |

### Health results

The Home Health publisher can add `healthReport` to a `checker` or
`dependency` entry. It carries the local wall time `checked`, counts
`passing` and `total`, a `clipped` flag and up to 20 published `results`.
Each result has the `name`, the `state`, the `value` as the checker words it
and the local time `changed`. A missing reading or time is null. The publisher
can omit individual passing results for large groups.
A failing report also carries `since`, the epoch second its oldest failing
result began, so the panel can count the time on any clock.
The group's one `input_datetime` is the controller's heartbeat. It carries its
moment as `beat`, an epoch second, and nothing where its text is no time.
A dependency carries its `icon`, path data that is fixed here (`_SIGNS`).

Names, readings, notes and what a checker says about its repair go through
`health_words.py`. It leaves out what is not for a wall: addresses, links, full
host names, paths, IDs, tokens and the inside of an exception, with "…" in
their place. The bare name of a machine stays, and an entity ID reads as words. A name has at most 48 characters, a reading
160, repair words 240 and a note 280. Only a display that may open Health gets
them, and they are never logged. The report can include the mute state and its
end time. `history` has the newest 20 lines of all checks: transitions, mutes,
automatic repairs and notes (`time`, `name`, `note`). A note is what a person or
an agent wrote, and no filter knows every secret in a sentence. So only the two
displays with controls get its text and its author. Every other display gets
the line with **Note** and **Note hidden**. The displays with controls get that
too for a note that seems to tell a secret: one that has a word such as
password, PIN, code, token or key and, anywhere, three digits in a row or a word
of letters and digits. So a harmless note is hidden now and then. `alerts`
counts the lines the controller holds for the check.

### Health actions

With card actions on, a control display on Home can ask the controller to
check again, to mute or unmute a check and to clear the alert history.
`health_actions.py` calls only `script.health_check_relay`, with a fixed set
of commands. A check is named by its published label and the gateway turns it
into the controller's ID, only while that check is published. Mutes last one
day, seven days or until lifted. Nothing is sent while AppDaemon's heartbeat
is late. A reply is `confirmed` only once `sensor.health_check_status` shows
the result, and no command is ever repeated. Viewers get 403. The `read` with
which a sheet opens takes no turn, so one display can open Health while
another one's tap still waits for the house.

`PANEL_HEALTH_REPAIR=1` adds the repairs of the deployed card. `healthReport`
of a checker the controller can repair carries `repair`: `status`, `due` (epoch
seconds, for a pending repair), `last`, `auto`, `delay`, `min`, `max` and
`step`, and where there is something to tell `says` (how a repair goes, why it
failed, when it tries again) and `devices`, the same for each fan. The
reply to `read` names what each repair would do, for the second tap. A repair
request names the last attempt on the screen. It is refused while one is
pending or running and once a newer attempt is published. After an unanswered
one it is refused until AppDaemon's heartbeat is 15 seconds newer than the tap,
at most about 75 seconds: then AppDaemon was there and did not get
the command. No copy of a tap can cut the power twice, because every checker also
ignores a start while its repair runs. When the
controller refuses, as Z-Wave does between two restarts, the reply is
`confirmed`, `says` has the reason, and the next tap counts. That also holds
for a second refusal with the same reason, until the time it names. With
auto-repair off, `says` leaves out when the checker would try again. A gateway that
restarts in the middle forgets the tap. The published repair and the checker,
which ignores a start while one runs, still keep it to one repair. Cancel needs
a pending repair, and the reply is `started`, not `confirmed`, when the repair
began first. An auto-repair delay has to fit the published limits, or be the
one that is set. A change that can start a repair at the next check
(auto-repair turned on, or its delay shortened, while the check is not `ok`) is
refused unless the request says that the display `asked` first.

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
  10. The feature is in the display's current model and HA reports a usable
     state for the action's target: an entity HA never reported, removed, or
     reports `unavailable` or `unknown` is not controllable. Once HA reports it
     again, a diff shows it. An action with an `eligible` rule must also permit
     the latest target state for these arguments. The gateway checks this at
     intake and again just before dispatch. A rule that raises or returns
     anything other than `True` causes rejection without a service call.

  Failing checks 1–6, 8 or 10 returns `rejected`; HA being down or check 9 returns `error`. In both
  cases no service is called. A command that passes goes out at once, or waits for
  earlier ones of its session (see below, at most 8 behind the first one). At dispatch the gateway checks the
  epoch, the profile, HA availability, the upstream generation, the view's
  scope and the target again, and the upstream refuses a call bound to an earlier generation,
  to an entity whose first event it has not received, or to a target HA has not
  reported or reports unavailable, before sending it. The fixed target
  is resolved server-side. The upstream refuses any `(domain, service, entity)`
  outside the declared set before sending anything.
- **Leaving a view.** A display opens the next view at once and waits for nothing. What was
  given on the view before still ends by itself (`Session._leave`), within these limits:
  - Lamps, fans, switches, shades and speakers: a command that waited for its turn goes out up
    to 5 s after the change, and is `rejected` later. A shade's Stop has 10 s, as it only ends
    something.
  - Open, Close, Lock and Unlock never go out after it. They are `rejected` at once.
  - Commands of the cards of Home: 10 s. The display counts them, and each request that belongs
    to one names its number in the header `X-Panel-Command`. With `view` it says in `given` which
    have not ended. Only a request with one of these numbers may still name the epoch it left, one
    at a time. Once one has gone out, its number is spent. A request whose body the gateway had
    read before the change goes on, named or not.
  - A display sends `given` only if the snapshot says `given: true`. A gateway from before it,
    after a rollback, would refuse the `view` and with it the link. There a command that has not
    got through when the view changes is lost, as it was then.
  - This gives no new right. The display could give all of them until then, only a control display
    can, and every other check stays. A new command for a view that was left is refused.
  - What such a command needs of HA stays subscribed until it has ended. It ends early with the
    display's connection or a new connection to HA.
  - Each try after the change that comes to nothing leaves a line in the log, `Given before
    leaving, not done`, with the kind and the reason, and no name. So a command that found its card
    busy first, and then got through, leaves one as well.
- **Which commands wait for each other.** HA carries out calls side by side and may
  take 5 s to answer one. So one slow device holds up no other. Among the commands of
  one display (`_Queued.follows`):
  - A command for one device waits only for the answers to scenes and groups given
    before it, and to its own device's earlier command.
  - A scene or a group waits for everything before it, because it may reach any of
    those devices. A group is an entity whose attributes `entity_id`, `group_entities`
    or `group_members` list others. The gateway notes that they do, and keeps no names.
    A kind of entity that it does not know counts as a scene.
  - A movement of a shade waits for those of other shades before it. They share one hub,
    and HA gives that hub one command at a time. In this line their Stop can still pass
    them, and in HA's it could not.
  - Open, Close, Lock and Unlock wait for everything before them, and nothing waits for
    them. A movement that comes late is worse than one that does not come.
  - The rate limit stays, and with it the number of calls that HA gets. No display has
    more than 9 of them open at once, its Stops aside.
  - An answer that takes 1 s or longer is logged as `House slow`, with the kind of device
    and the time, and no name.
- **The Stop of a shade waits for no answer either.** It goes out at once, also with a
  full line and after a burst of presses. A second one for the same shade within 1 s
  counts as any other press. A movement of that shade that still waits, on any display,
  never goes out any more, and ends as `interrupted` at once. Two things given before the Stop on its display can still
  move the shade and are wanted for others: a scene, and a movement of a group or, for
  the Stop of a group, of any shade. While such a one has not left yet, the Stop waits
  until HA has answered it. If it went first, the shade would start behind it. HA starts
  the members of a group a moment after the call, so a Stop that follows on its heels
  could still pass them.
- **The Stop of a garage door waits for no other command.** HA may take 5 s to answer
  each command, and the door moves on. So this Stop takes no place in the line and
  goes out at once. Neither a full line nor the rate limit refuses it. Every other
  check above stays, at intake and just before it goes out, and each door takes one
  Stop at a time. It also goes out when the display leaves the view in the same moment.
  A motion of that door that still waits in the line of any display
  was given before the Stop. It is never sent, whatever becomes of the Stop, and ends as
  `interrupted` at once. All other commands,
  Open, Close, Lock and Unlock included, keep their place.
  A door may also not heed a Stop that HA took: HA's present report still shows it
  moving 3 s later. Then the next Stop replaces that one, which ends as `error`.
  Nothing sends a Stop again by itself. Between two there are at least 3 s, with one
  exception: a display that loses its link takes its unanswered Stop with it, and then
  another display's Stop goes out at once. This rule
  is only right for openers with a real Stop: their controller sends a Stop of its own,
  and nothing while it sees no motion. Where "stop" is a press of the wall button, a
  second press would start a door that has stopped by now.
- **Results.** The HA acknowledgement produces `accepted`. `confirmed` needs,
  within 3 s (or the action's own `confirm_timeout`: 5 s for a player's Play)
  and on the same HA connection, a state event for the target
  entity received after the call was sent (it may arrive before the ACK). When
  the call's result carries an HA context, only an event with that context
  counts. The states HA held once that event was applied, the target exactly as
  reported, must then match the action's confirmation rule. Each event stores
  one consistent copy of the allowlisted states, so a rule that reads several
  entities is never judged on a mix of that event and later values from
  another actor, of the target or of any other entity.
  HA sends compact context changes. An omitted ID keeps the last explicit ID
  for that entity in the same subscription. Replacement snapshots, removals
  and reconnects discard the old ID. A strict state command needs an actual
  state report. A level command needs its declared attribute in that update.
  A context change alone cannot prove a cached reading.
  For actions with `require_context=True`, a missing context or an ID containing
  whitespace or control characters cannot confirm. The default allows any
  post-dispatch target event to supply evidence when the ACK lacks a usable
  context. Each entity keeps its last eight events. The ACK and cached state
  alone cannot confirm. A matching event shows the state reported by HA and
  cannot establish physical movement. An HA failure or a lost connection during
  dispatch is `error`, or `rejected` for a thermostat. Commands are dropped on disconnect and never replayed.
- **A door or lock command that comes late (`timely`).** The way between display and
  gateway can stand still for some seconds with a command on it. A display that hears
  nothing for 8 s gives the link up, says "Connection lost" and takes the keys away. So
  Open, Close, Stop, Lock and Unlock are `rejected` when they may be 7 s old or more
  (`Limits.command_age`), at intake and again just before dispatch.
  - *How old a command can be.* Frames arrive in the order they were sent. A command thus
    proves that the display had read the last heartbeat it answered and the snapshot whose
    epoch the command names. The age counts from when the gateway sent the newer of the
    two. That needs no clock of the display, and it holds on a link of any speed.
  - *What the display adds.* The heartbeats are 5 s apart, so this alone notices a stall of
    2 to 7 s only when a heartbeat waits in it for more than 2 s. A door or lock command
    therefore says in `heard` how many ms before it the display had read the last heartbeat
    or snapshot. Added to when the gateway sent that frame, it gives the time of Confirm,
    or a little earlier, and the command is `rejected` 3 s after it (`Limits.press_age`).
  - *`heard` can only shorten the time.* The rule of 7 s holds with it and without it. A
    figure that is no number, negative, above 60,000 or longer than that frame is old
    refuses the command. A client from before the field sends none and keeps the 7 s. The
    client sends it only if the snapshot says `heard: true`: a gateway from before the
    field, after a rollback, would refuse every command with it.
  - *Stop keeps the 7 s.* `heard` does not count for the Stop of a garage door that a
    stall holds up on its way. A late Stop can only end a motion, never begin one, and it
    goes out only while the door reports motion. Here it waits for nothing.
  - *A slow display.* It loses no press as long as it reads and answers a heartbeat within
    2 s. After that a press is refused until it has read the next one, and the display
    says "Nothing was sent", as for every refused door or lock command. The log has
    `deny reason=late_command`.
- **What takes longer than 5 s.** HA drops a call's context after 5 s
  (`CONTEXT_RECENT_TIME_SECONDS`), so what a target reports later has a context of its
  own, and the rule above would never confirm it. `tests/fakes.py` does the same. Two
  opt-in rules (`ActionSpec.arrived`) cover it:
  - *A garage door's Open and Close (`motion`)* need the door's own report of that
    movement with the call's context. From then on its next other state answers,
    whatever the context: arrived is `confirmed`, and stopped half way, turned round or
    lost is `error`. What anybody does with the door after that changes nothing. A door
    that never starts, or starts for somebody else, is an `error` at the limit of 30 s.
    While a Stop waits for its own answer the motion waits too, and a confirmed Stop
    makes it `interrupted`.
    With `PANEL_GARAGE_STOP` a moving door also takes the way back, beside the command
    that moves it. The first command is `interrupted` once the door reports the turn, or
    that it is back, with the second call's context. If it never turns, the second is an
    `error` after 30 s and the first keeps its own answer.
  - *A lock, and a shade that does not report its movement,* have no such report. After
    the 5 s a change that shows the target where it was sent ends the command as
    `confirmed`. Nobody can tell then who moved it, and no display claims that: it shows
    where the lock or shade stands. Within the 5 s only the call's own context counts.
- **Bounded level steps (opt-in, OP1228).** Three declarations, all off by
  default, let a policy offer a fixed volume step. An arg kind `percent`
  accepts only an `int` in 0..100, never a bool. A `ServiceCall` may carry
  `volume_level` only for `media_player.volume_set`, as a float in 0.0..1.0,
  and the upstream sends it as `service_data: {"volume_level": ...}`; every
  level is its own declared call, so the allowlist stays exact and nothing a
  display sends is forwarded. An `admit` rule judges the arguments against the
  feature's latest projected value (cached state and allowlisted attributes) at
  intake and again just before dispatch, so a stale baseline, a duplicate level
  or a player that moved while the command was queued is `rejected`.
  A volume request reserves that player across sessions on the same gateway
  until the command ends or the initiating session disconnects. Another
  player may proceed independently. A subscription snapshot can mix fields
  from earlier events with a newer context, so only a change carrying the
  volume itself can confirm a step.
  `confirm_attributes` names attribute keys a confirmation reads from the
  correlated observation itself: each observation keeps only those keys of its
  target, and only when its own event reported them, so a state-only or
  unrelated-attribute event under the right context, or a matching value in the
  cache, never confirms. Legacy actions keep the state-only path, and a policy
  without these declarations keeps no attribute history. No production or
  connected policy declares them; the synthetic two-speaker policy lives in
  `tests/volume_controls.py`.
- **Climate from two walls.** A range or mode change waits for the one before it, up
  to 12 seconds in all, and is then checked against what the thermostat reports.
  A read never waits. Home Assistant takes both ends of a heat and cool range
  together, so a change to one end also carries a change to the other end that
  was sent in the last five minutes and is not reported yet. A change to a
  thermostat that Home Assistant refuses is refused, on both routes. Only one
  that it does not answer, or does not report, is unconfirmed.
- **Command errors versus protocol errors.** A malformed command with a valid
  `requestId` is answered with `rejected`, and the session stays open. Any
  other malformed message, a binary frame, a second `hello` or an unknown type
  closes the socket with `4400`. An oversized message closes it with `1009`.
  Inbound traffic is limited to 40 burst and 20 messages per second;
  exceeding that closes with `4429`.
- **Subscription scope.** The upstream subscribes only the entities of the
  views that connected displays have open and are authorised for. The scope
  moves with `hello`/`view` before the snapshot is sent, and is released when a
  display disconnects. It moves make before break: `subscribe_entities` with the
  explicit new list first, while the current subscription keeps serving; the
  first `a` event of the new one replaces the cache in one step, and only then is
  the old one dropped with `unsubscribe_events`. A view whose entities are in
  both scopes, such as another display's open view, stays initialised and
  controllable throughout. One scope worker per HA connection owns every
  `subscribe_entities` and `unsubscribe_events` on it; a display only records the
  scope it wants and waits, shielded, for the worker. So a display whose ASGI task
  is cancelled mid-move never abandons a subscription on HA: the worker finishes
  the move and converges on the scope still wanted. A move that fails or times
  out closes the HA connection, and the reconnect subscribes the wanted scope
  afresh. The worker is cancelled with its connection and never touches a later
  generation. A view is ready only once its own entities are
  subscribed and initialised, and if a ready view's scope ever stops being
  initialised while HA is available, its display gets a fresh
  `available:false` snapshot and no diffs until a ready snapshot follows. An empty scope sends no subscription at all, since HA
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

### Connected read-only policy (OP1119)

`load_policy` accepts exactly `{"version":1,"views":{...}}` with all 13 views
(`home` and `rooms/<slug>` for shed, front-yard, back-yard, driveway-garage,
entrance, kitchen-dining, living-room, study-foyer, primary, cloffice,
kids-bedrooms, bed-bath-beyond), each a non-empty list (at most 128) of exactly
`{id, entity, label, group, attributes}`. IDs match `^[a-z][a-z0-9_]{0,39}$` and are
unique across views; one entity may appear under different IDs. Entities follow
Home Assistant's entity ID rule and `kind` is the domain. Labels are plain text up
to 80 characters (punctuation, emoji, spaces) with no control, bidi-override, HTML
or URL content and never an entity ID. Groups and attribute keys come from the
fixed home, room and attribute allowlists. There is one profile, `everyday`, and
no actions, so every command is rejected and no service is ever called. Errors
carry a fixed reason only; the binding and state values never reach a log.

Each model value is `{label, group, kind, state, attributes}`. Every declared item
stays in the model: a missing, `unavailable` or `unknown` entity has `state:null`
and `attributes:{}`. An explicit unknown report in climate, garage or locks, or
from a lock in a room, adds `unknown:true` to distinguish it from missing or unavailable. A thermostat
binding may include `target_temp_low` and `target_temp_high` for dual setpoints.
Older bindings continue to show their existing readings until updated.
A thermostat's `details` carry what the display says of it, also without a reading:
`glance` on Home, `tile` in a room and `sheet` on its sheet. `climate_reading` in
`climate_facts.py` rounds the numbers and chooses the words, and the display only
draws them. `panel/client/tests/climate-words.json` holds the cases that both sides
are tested with.

Any other row carries `said`: its `value`, a line of `detail`, a `tone` (`on`, `idle` or
`na`) and, where that is not its label, a `title`. `row_words.py` writes them last, when
nothing about the row changes any more. `note` marks the short texts of lunch, schedule,
countdown and notifications, which wrap over lines; it is false for one that is missing.
A row has no `said` where the display knows more than its state: a door, a lock or a cover,
which may be moving or shown as last known, and a timer, the heartbeat or a moment in time,
whose words run with the clock. Nor has a health check, which is one plain word, or a
reading that is missing.

The list below a reading in a sheet is `facts`, made at the same place but after the
calendar's events, which have one too: every attribute that came along, in one order, as
its name and its words, such as `["Brightness", "78%"]`. A third part, `time`, marks a value
that the display turns into a time of day by its own clock. The runs of the photo fetcher
stand at its end. A row without anything to list has no `facts`.
`panel/client/tests/row-words.json` holds the cases that both sides are tested with.
Attributes are only the item's bound keys with bounded scalar
values (strings up to 255, finite numbers, booleans).

A garage door with a Stop action carries `also`, the second way it may be sent from
where it is: `open_door` when it is open below 100 percent or closing, `close_door` when
it is opening. The gateway admits a command by the same word. Without a position, or
without that action, there is no `also`.

A Home `garage` item of kind `cover` with a usable state may also carry
`attributes.last_changed`, the UTC time HA last changed its state, as
`YYYY-MM-DDTHH:MM:SSZ` (OP1043 H4p). It comes only from the top-level `lc`
of HA's compact `subscribe_entities` events, in whole epoch seconds between
2000 and 2100. Milliseconds, booleans and other values are rejected. The
gateway never reads it from `lu`, receipt time, nested HA attributes or other
entities. Changes that only update `lu`, update attributes or repeat the
current state keep the time. A replacement state without `lc`, a malformed
`lc`, `unavailable` or `unknown`, removal, a rescope or a reconnect clears it
until HA reports a new one. The time is never kept for other entities or shown
in other groups, including the same cover in a room view.

A lock in any view may carry `pending`: `locking`, `unlocking` or `error`
(`entry_locks.py`, OP1449). It says what was asked of the lock and is not done.
There are two sources. One is the request helper that Home binds beside an entry
lock (`input_select.*_lock_pending`, set by the wall dashboard). The other is a
lock command made on a panel, from the moment it is sent to Home Assistant. A
command that is still queued, or is refused first, is never shown to others. Every
admitted display and viewer gets the same value. If the two sources differ, the
failure is sent.

- It is sent only beside a `locked` or `unlocked` reading.
- A request ends when the lock arrives. After 90 s it is an `error`: the house's
  automation waits 60 s, and a failed call or a restart can end it before it
  writes one. A panel's command is an `error` at once when HA answers that it
  failed. When nobody answers, it waits 60 s like the house does. The command's own
  limit and result do not change.
- A failure ends when the lock really changes, somebody asks again, the helper is
  reset, or after 30 minutes. A return from an outage or a restart is not a change.
- A restarted gateway does not know a panel's command. It then sends only what
  the lock reports.

With an entry grant, a lock takes the command away from the state it reports. It
takes both Lock and Unlock while it is `jammed`, `open` or unknown, and while its
`pending` is `error`. Asked then for the state it already reports, it has nothing
new to report. The failure ends on every display, and the command itself stays
unconfirmed: a yes from Home Assistant does not prove where a bolt is. A command
is refused when the lock reports another state before it goes out. An unavailable
lock takes none: Home Assistant drops such a call without an error. A request
helper that is stuck at `locking` or `unlocking` blocks nothing here.

The gateway writes no helper, makes no new call and never retries. A helper that
is not bound is never read. A bound helper belongs to its lock: it is no item of
Home and no view waits for it. While any open view shows a lock, the helpers are
read in one optional subscription of their own. If HA refuses it, does not know a
helper or never answers, Home and the rooms open as usual without the wall's
requests. If a helper is not reported for a minute, the gateway logs one WARNING
with counts only. Only `expectUnlocked` needs the complete set of four.
HA's change time of a lock is never sent: it also moves when the lock returns
from an outage, so it would be wrong for every lock after each one.

The Home countdown publisher can additionally supply up to 32 visible
`countdowns` with title, remaining text, local target time and an active flag.
The display receives no publisher record IDs, file paths, prompts or raw source objects.
A title and a subtitle may be anything a person writes, such as "Party at 7 p.m." or a web
address: every reader shows them as plain text. Only text that holds a credential, an internal
ID or a device address, or control characters, is withheld. The countdown editor has the same
rule for all three texts. There such a row stays in the list, locked, and costs no other row. A
locked row can be deleted, by its key and with the usual confirmation. No other command is taken for it.
Beside a target stand its words: `day`, with the year when that is another one, and `time`, which midnight does not
have. A display puts Today or Tomorrow in place of the day by its own clock, so both stay right without a link.

The editor's reading also names its form: `fields` and `sliders` with their limits, and `fresh`, what a new countdown
starts with. After a change the gateway waits up to 2.5 seconds until the publisher shows it, and answers with the new
reading and `said`, what became of the change in words. Without `said` nothing has shown it, which is not a refusal.
A display that lost the answer with the link sends the change once more as `sent` in its next reading, with the keys
of the rows from before. That sends nothing to Home Assistant. A change that somebody else has made meanwhile is never
taken for it, unless it is the very same one.

For Home Movies, only the media dashboard status publisher supplies listings.
An `ok` or `partial` report can add `movieRows` with category, title, optional
year and runtime in minutes. Four known categories provide up to twenty visible
titles each. Filtering precedes caching. Hidden records, poster paths and raw metadata
stay out of the model. A control display's Movies sheet asks for the hidden titles itself. Errors remove all listings.
A row can also carry `details`, bounded text for the title a viewer opens: subtitle,
certification, genres, director, tagline, release date, TMDb, IMDb and Rotten Tomatoes
ratings, box office, and `showing` when a configured theater lists the film. Beside them
stand the finished words: `lines`, up to three lines as the display shows them, and
`ratings`, each score with its name and the place of its logo (`critics/91`). The display
only shows these two, the tagline, the subtitle and `showing`. A display from before them
still words the single facts itself. Only
facts already in that status list are sent. The synopsis and the showtimes themselves
are published only on the publisher's detail sensor after a `get_detail` command, which
can query TMDb. The rows never cause that command. The Movies sheet of a control display
sends it for the one film that is opened, and its answer carries the `lines` anew, made of
the row and the detail together (`movie_actions.py`).

A speaker or TV whose track has a known length carries `track`, on Home and in its
room: `of`, the length in seconds, and `from`, the second at which it would have begun
had it played through, or `at`, where a paused one stands. `from` stays the same while a
track plays, so the row changes only when somebody moves it or another one begins. The
Music card gives `at` as it is when it answers, and `set` where the speaker can be moved.

On Home, visible movie, notice and countdown rows may include an opaque `art`
revision, and an empty notifications list an `idleArt` one. It identifies an already published file on the same HA instance.
The [runtime](../runtime/README.md) serves the reduced image only while the
gateway has an active Home view and that revision is still in its projection.

For Home Board, only the Vestaboard configuration status publisher supplies a
frame. Its `current_frame` JSON string of 6 rows of 22 codes becomes `boardFrame`,
132 cells in row-major order, using the configuration card's character map
(code 0 is a space), `°` for code 62 and colour codes 63 to 70 as `a` to `h`. A code
without a tile is an empty flap; a saved frame or AI preview that holds one has no
picture, so it cannot be saved back without it. The frame appears
only while the publisher reads `ok`. Strict JSON only: a boolean or
float, the wrong shape or an oversized source drops the frame, and the card keeps
its reading. A valid report can also supply `boardStatus` with a fixed source
label, UTC expiry, sleep flag, wake time and up to 32 queue rows and 32
scheduled automation rows. The gateway derives estimates from the time
Home Assistant published the sequence. Without that timestamp it omits the
estimate. Missing or malformed lists remain distinct from empty lists.
Only these derived readings enter the cache. Raw frames, message templates,
library entries, publisher labels and automation configuration stay out.
The controller reports its intended frame even while board writes are
suppressed during sleep. So Home also reads `sensor.vestaboard_message`, what HA's
integration reads back from the board every 15 seconds: 6 lines of 22 characters
that become `boardFrame` when they are exactly one board. This one fixed entity needs
no binding. It belongs to a Home that binds the publisher, and Home never waits for it:
while it is missing or unreadable, `boardFrame` is the controller's frame. Only beside that one
does `boardStatus` say in `waits` why it does not hang there yet. Beside flaps that were read `waits` is
empty, and it goes when the board has taken the controller's frame, so a display hears of that too.

**AI and suggestions on the Board** (`board_ideas.py`). The lists are the same for every home, so the
display asks for them once per session with `ideas`. A drawing belongs to all months or to its season.
`board_drawings.json` is a copy of the drawings in the Vestaboard app's library, and
`tests/test_board_ideas.py` compares the two.

| Request to the `board` card | Answer |
| --- | --- |
| `ideas {}` | `pictures`: name, cells and a small PNG. `words`: name, text, border and outline. `ideas` for AI by kind, `picture` and `message` |
| `make {kind, idea, id}` | AI makes one. `id` is the display's own number, 6 to 32 letters and digits. `read` then shows it in `ai` |
| `stop {kind, id}` | Nobody waits for it any more |
| `keep {kind, idea, on, auto}` | Saves an idea or forgets it. `auto` lets the automation use it as well. The 25th of a kind is a `conflict`, because the app keeps 24 |

`ai` in `read` has for each kind what was `asked`, busy or with its cells or with the reason why there are none, and the
saved ideas in `kept`. A saved idea that the app itself would not take (empty, too long, no text) or that is there twice is
left out with a warning in the log, and the rest of the Board goes on. `over` says that the same idea ends the same way, and
`head` stands over a reason that is nobody's fault. `out` is there while people have no request of that kind left today. `when` is there when the screen has that automation: what to say beside a saved idea that the
automation may not use, and beside one that it may (when it writes next, or that it is off). Nothing goes from AI to the board: the display sends the cells it showed, like any others.
Without the app's desk (AppDaemon before 1.33.0) `ai` is `{off}` with one sentence. `art`, `art_clear` and
`message` are what the display asked for until then, and stay for a page that has not loaded anew. `warn` in `board` is
the one thing to know before sending: the board sleeps, or an older app gives a second frame less time. `waits` says why the
frame that the controller has chosen does not hang on the board yet: it does not answer, or it sleeps. It is empty once the board
has the frame. An AppDaemon before 1.33.1 does not tell, and then only the sleep is known. `done` is what can be said of a send that was taken.

**The Board with its own program** (`board_keeper.py`, `board_told.py`, `board_orders.py`). With `board_url` the program in
[`board/`](../../board/README.md) keeps the board, and this gateway is the only thing that talks to it, with its token. While somebody has Home open
the gateway reads the board every 10 seconds, and right after a card is due to change. After a tap the answer of the program is the new board, and
every display has it at once. After 35 seconds without an answer nobody says any more what hangs there. The flaps that Home Assistant reads back
still go before the picture of the program.

`boardStatus` then has `source`, `expires`, `sleeping` and `wake` as before, `now` for the first level, and `plan` in place of
`sequence` and `scheduled`: `why` it hangs there, `rows` of what comes, and the keys. A key is what stands on it, what it asks first, and
what it `does`: a text that only this gateway understands. A key without one is there and does nothing. The keys of `all` below the list take
theirs from `does` of the chosen row, in the same order. Cards are named by a hash, so no key of the program goes to a display. A row names
the card that comes up when somebody taps **Show it now**. Where that cannot be, the key does nothing.

Only a display with controls gets all that. Every other one, and any that the gateway is not sure of, reads `source` and the `rows` with the
names of the sources ("Weather", "Family: birthday", "A message") and their times. No title, no text of a message that waits, no reason and
nothing about the keys goes there.

While the board sleeps nothing goes up, so **Show it now** and `show` are refused with "The board sleeps until 6:00 AM." and nothing is sent. A
message is taken and comes in the morning. "Clear the queue" is one request for all that the person saw, with what goes on in the morning. The
question about school belongs to its day and to the message that hangs there: past midnight, or with another one there, nothing is done.

| Request to the `board` card | Answer |
| --- | --- |
| `read` | As before, with `stay` and `after` for the two keys beside the time, and in `autos` the quiet hours (`quiet`) and each kind of card |
| `plan {do}` | One tap on a key of the plan. If the board has changed so that it would do something else, it is a `conflict` and nothing happens |
| `send` with `wait: true` | The message comes when the present one has had its time |
| `send`, `send_saved`, `show`, `toggle`, `settings` | As before, but to the program. Live values are filled in once |
| `message`, `art`, `art_clear` | `unavailable`: they would put something on the board beside the program |

What was done is `{status: "sent", said}`, with the words of the board ("It shows at 8:00 AM."), or empty where the display has its own. What the board
refuses is `{status: "refused", said, no: true}`. So is what never went out because nobody answered before: "Not sent. The board does not
answer." A request goes out once. If its answer is lost it is `unconfirmed`, and the next reading tells. The
library and AI stay with AppDaemon, and the board works without them. The tests in `test_board_orders.py` and `test_board_line.py` and
`runtime/tests/board-plan.cjs` run the real program with a made-up day.

**Live values on the Board** (`board_readings.py`). A message from a control display can
name readings: `SHED [Shed temperature]`. The list is made from the bindings, so it is what
Home's cards and the rooms show, and nothing else has to be kept up to date. Each name stands
for one reading. Where two devices have the same label, the part of the room, the room or a
number is put to it. Lists and pictures (Lunch, Schedule, Calendar, Photos, Movies, Cameras,
the Board itself), scenes, dropdowns and moments in time have no reading.

A light's effect, a fan's speed, mode and direction, a shade's tilt and a player's source are
listed only for a device that reports them. Most lights never say which effect they show, so
an effect is listed only while there is one. A light's brightness and a player's volume are not
in the list: Home Assistant reports them as 0 to 255 and 0 to 1, and a placeholder cannot turn
those into the percent that a tile shows.

| Request to the `board` card | Answer |
| --- | --- |
| `readings {key, before, after}` | One step of the picker. An empty key: the cards and rooms. The key of one: its readings with their values now. The key of a reading: the text on both sides of the cursor with its name in it, and its value in tiles |
| `library` | `words` is what a message says and the color around it, with names in place of the placeholders. It is null for one that needs the drawing editor. A message with live values also has `live`: its values in tiles, its minutes and a line about them. Its `frame` shows it as it would hang now |
| `send`, `save`, `edit`, `saved` with `live: {text, every}` | As without it. `every` is 1 to 60 minutes, or null for a value that is filled in once, when it is sent |

A placeholder is saved with its unit or its words. A weather report that is away has no units, so the
gateway keeps the ones it was told last, for as long as it runs. When it has not been told any, `send`, `save`
and `edit` with that name are `unavailable` and write nothing. A placeholder that is in the library already stays as it is.

A value in tiles is as the controller writes it: capitals, and U+E000 for a sign that stays empty
without ending the word there. New cells without `live` are a plain message, so an `edit` with them
takes the live values out of a saved one. An `edit` without cells keeps them.

Only the gateway turns a name into the placeholder of an entity. All else in the text becomes
what the Board can show, so a typed `{` is a blank and never reaches Home Assistant, and no
answer has an entity in it. The placeholder has the panel's wording (`{sensor.made_up|0°F}`),
which needs AppDaemon 1.32.0. The controller cuts the values when they and the text have more than
132 characters. It counts every space and line end, and lays out one space between words. So the
gateway writes no more than one, the display offers no message that is still longer, and the
library shows a saved one with the values as they are cut. `tests/test_board_readings.py` runs every wording through the
controller's own code, and `tests/test_board_live.py` every layout.

A saved message can hold a placeholder that no card or room shows (`[Other reading 417]`), or one
that is written in another way (`[Shed temperature as saved]`). Such a name stands for that
placeholder for as long as a message in the library has it, so a changed copy keeps it. The
first kind has no value here (`???`). Both are sent like any other.

The values are read with `Upstream.peek`: one `subscribe_entities` for bound
entities only, which ends with its first event.

The upstream ingests compact `subscribe_entities` events: `a` replaces an entity's
state and attributes, `c` applies `+` (state, context, attribute delta) and `-`
(removed attribute keys), `r` removes. It keeps only allowlisted entities in scope
and their allowlisted attribute keys; an invalid state or attribute value drops the
cached one rather than keep it stale. A reconnect replaces both from the first `a`.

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

## Seven-day calendar feed (OP1156)

Off by default. The server enables it explicitly:

```python
from panel_gateway.calendar_feed import HttpCalendarFetcher

fetcher = HttpCalendarFetcher(config.ha_url, config.ha_token)  # same host, port and credential as /api/websocket
gateway = Gateway(config, transport=..., calendar_fetcher=fetcher)
```

- **Sources.** Only Home items with group `calendar`, a `calendar.*` entity and all
  of `message`, `start_time` and `end_time` declared (at most 8 entities). Rooms are never fed.
- **Window.** The current seven New York local dates, today included:
  `start=<today 00:00 local>` and `end=<today+7 00:00 local>` with their own UTC
  offsets, so a DST week is 167 or 169 hours. Ends are exclusive, as HA reports them.
- **Transport.** `ws` maps to `http`, `wss` to verified `https`, on the configured
  host and port. One `GET` per source, `Connection: close`, no proxy, no redirect
  (any 3xx fails), no compression or chunking; `200` JSON only, at most 256 KiB and
  10 s. No service call is made.
- **Scope and sharing.** A source is read only while some display has Home open and
  HA has sent a usable state for it on the current connection. One reader serves
  every display: a successful read is repeated every 5 minutes, a failed one after
  1 minute, and at midnight in New York. The first snapshot and readiness never
  wait for it; entries arrive as a diff.
- **Projection.** A valid reading replaces the source's item with one entry per
  active (`on`) or future (`off`) event, keyed `cal_<24 hex>` (stable, collision
  checked), each `{label, group:"calendar", kind:"calendar", state, attributes}`
  with only `start_time`, `end_time` (timed: local ISO with offset; all-day: the
  date) and `message`. A summary with markup, a URL, an entity ID or control
  characters, or over 120 characters, is dropped and the configured label stays.
  An event with an `rrule` or a `recurrence_id` also gets `recurring: true`; the
  values themselves are never sent. Other event fields are never read. An empty source keeps its own key, `off`, with
  no attributes. Repeated bindings expand once. Over 64 events per source show 63 plus one `off` entry `"N more this week"`.
- **Midnight.** Yesterday's reading stands in on an open Home until the first read of the new day answers or
  fails, 10 s at most for each source. It lacks only the last of the seven days, and shows nothing that is over.
- **Failure.** A failed or malformed read, a reconnect, an
  `unavailable`/`unknown` entity, or a reading older than 15 minutes
  drops the dated entries, and the item shows its entity state again. Nothing old
  is replayed after recovery. Leaving Home stops the reads and keeps the last reading
  of the day: the next Home has it in its first answer, whatever its age, reads again
  at once, and a failure of that read, after 10 s at most, drops it. The client keeps the last view under a stale
  warning during a disconnect. Logs carry a fixed reason only. `stop()` cancels a read in flight;
  a late result is discarded.
- **The card on Home.** The first calendar entry of Home also has `agenda` (`calendar_layout.home_card`): the days
  and rows that the card lists, with every word on them, the number of all `events`, `down` with the names of the
  calendars without a reading, and `partial` when the feed left events out. The words depend on the time, so the
  feed has Home sent anew when an event begins or ends and at midnight, to every display at once. Without the
  feed that happens within about a minute. A client from before it ignores the field and reads the entries
  itself. The client of 28 December 2026 and later needs it: without it the card lists the calendars by name.
- **The week that stands in.** The first calendar entry of Home also has `week`: the same entries as the
  calendar's own answer would have them (`calendar_layout.stand_in`), seven days from today with their `hours`,
  for a display that only looks. The calendar sheet shows it while the calendar cannot be read. A calendar
  without a reading is `available: false`; when none has one, there is no `week`. An event that is on without a time, and `"N more this week"`, stand
  under today as whole days. The line of the time now moves every quarter of an hour, so that it does not send the
  entry anew each minute. A client from before it ignores the field; one after it says that the dates could not be
  loaded when an older gateway sends none.

## Calendar browsing and editing

With LAN card actions enabled, opening Calendar requests the current New
York month in whole weeks from Sunday. The gateway fetches each eligible source on demand. A read
names a `view` (`month`, `week`, `list`, or `dates` with its `last` day), a day `at` in it, and
`go` for the one before or after. It covers 1–42 local days within 730 days of today; other
dates are answered in words, without asking Home Assistant. A read with `start` and an
exclusive `end` still works, for a display with an earlier client. A source that fails or exceeds the response limits appears unavailable.
If no source can answer the initial request, the client shows the seven days of the
Home feed, by the hour or as a list. Browsing leaves that shared feed unchanged.

Both routes require a same-origin POST from a current, connected Home
session with a matching epoch. The gateway checks the session again before
returning data and sends responses with `Cache-Control: no-store`.

- **Viewing** uses `/assets/calendar-view`. The gateway accepts only the
  calendar `read` operation for sources in both the Home feed and the
  calendar module's allowlist. Event fields are limited to a sanitized
  title, start, end and recurrence flag. Locations and notes stay empty,
  revisions are null and all write permissions are false. This route has
  a separate request limit and cannot occupy the controller's edit slot.
- **Words and places.** Every event carries what the display shows: `day`, `when` and
  `rank`, its order within a day. The answer also has the `label` of its dates and its
  `days`. Each day lists its events in order as the index of the source, the index of
  the event and the short time for that day. In a week, an event with a time also has
  its place over the `hours`, as an inset in percent beside those at the same time, and its
  share of the height. A quarter of an hour is drawn as half an hour. `hidden` names
  the calendars that take no room.
- **Controlling** uses `/assets/card-actions` and requires the LAN control
  profile. A read includes the location and the notes, with their line breaks. A line that holds a link, HTML, an
  entity ID or a hidden character is replaced by `[not shown]`. When a calendar's
  answer would exceed 100,000 bytes, its longest notes are left out first. The
  answer also holds the form's choices with their labels: the calendars that take
  a new event, the repeat units, weekdays and ends, and for a series what a
  change or a deletion covers. Create, edit and delete depend on the source's
  supported operations. Updates and deletions require an unambiguous event
  identity. The gateway checks the revision against a fresh read before writing
  and requires explicit confirmation for deletion.
- **The form** goes back as it was typed: `title`, `location`, `notes`, `allDay`,
  `start`, `end`, `from`, `to`, `repeat`, `every`, `days`, `ends` and `limit`. The
  gateway checks it and answers in words, `{"confirmed": false, "text": "..."}`
  when it cannot be saved. Notes take 8,192 characters, a title and a place 1,024. That
  is a cap of the panel; Google's API reference names no maximum. A longer text that
  exists stays whole while something else changes. Text that was not changed is written back exactly as it
  was stored, and a line that was not shown survives a change next to it. Notes
  that were only partly shown can be kept or removed, not changed.
- **A repeating event** is created with a daily, weekly, monthly or yearly rule that
  never ends, ends on a date or ends after a number of times. A rule the form cannot
  hold is `KEEP` and stays as it is. A change or a deletion names its `scope`:
  `one` date, `future` for this and all later dates, or `all`. A
  calendar without an update operation, such as Google's, is changed by adding the
  new event and then removing the old one. So is every change of more than one date.
  When a series no longer repeats, the date in the form stays and the others go.
  A calendar that has to replace events says so in `replaces`, for the form.
- **This and later** ends the series with one command and then deletes each later date
  that was changed on its own. The gateway first reads the two years after the date.
  With more than six such dates it sends nothing and refers to the calendar app. It
  answers "Deleted." only when a second read finds nothing left. Home Assistant names no
  rule for a series with a second line beside it, such as left-out dates. There most
  dates are alike and lie where their own IDs say, and the first of them ends the
  series. Up to six alike within 300 days are deleted one by one instead: they can be
  all that is left of a series that has ended, and ending it there would bring back the
  dates between. Changing such a series needs a new repeat rule and "This and later". Google's
  library ends a series 24 hours before the chosen date. On the day after the clock goes
  forward that would take the day before too, so the chosen date is deleted on its own
  and the series ends at the next one.
  A changed series that keeps its rule goes on from the place the rule gave the chosen
  date, also when that date was moved on its own. A day that the rule does not have, and
  a date that was moved past a later one, need a new rule.
  A date that somebody moved from before the chosen one to behind it stays where it is
  when this and later are changed, and the answer names it. To delete this and later
  goes by what is on view and takes it too.
  A date that was moved from behind the chosen one to before it would lie behind the new
  end of its series, which counts by the rule. A calendar may drop it there, so "This and
  later" is refused and names it, unless the few later dates can go one by one.
  Should a calendar drop a moved date all the same, the answer names that one too.
- **Known limits of a series.**
  - With seven or more later dates that were changed on their own, "This and later" is
    refused with a pointer to the calendar app.
  - A date that was moved from behind the chosen one to more than three months before it
    is not found, so it gets neither the refusal nor a word.
  - A date that was changed on its own more than two years ahead stays when "This and
    later" is changed or deleted.
  - A tap that never reached a gateway in its first 16 minutes cannot be told from one
    that did. The same form is only sent again after those 16 minutes, and until then the
    answer is "Trying again only checks."
  - When only the interval changes, the series keeps its first date. The date in the form
    may then no longer be one of its dates, as in Google's own calendar.
- **Several calendars and copies.** `into` lists the calendars for a new event, or the
  one an edited event moves to. A new event with the `source`, `revision` and dates of
  another is a copy of it, with its stored text. The new event is always added before
  the old one is removed.
- **Confirming a write.** Home Assistant syncs its copy of a Google calendar before
  it answers a write. If that sync fails or misses the change, the copy is next
  polled within 15 minutes. After the write the gateway reads the calendar until
  the change shows, for up to 10 seconds from the request, also when Home
  Assistant did not answer in time. A read of the calendar never waits for that. A
  second change does not wait either: it gets `429`.
- **An event that was not seen** is answered with `{"confirmed": false}` and
  remembered for 16 minutes. The same event from any display is then not sent
  again: the gateway only reads. Changed text is a new event. The gateway forgets an
  event once it shows up, and all of them when it restarts. So the answer also holds
  `"open": true`, and a display that sends the same event again adds `"again": true`.
  For its first 16 minutes a gateway that knows nothing of that event only looks for it.
  A deletion is remembered as long, only to recognize it: when the answer was lost with
  the link, the next tap says "Deleted." and sends nothing. A gateway that has started
  since cannot know that, and says that the event has changed or is gone.
  A deletion that was not seen can be sent again at once, which does no harm.
- **An error from Home Assistant** is answered in words. The gateway remembers that the
  event never went out, so the next tap sends it, also next to one that is still awaited
  in another calendar. Only `unknown_error`, or an error without a code, counts as no answer,
  because it can follow a finished write.

## Device history

`GET /assets/room-history/{key}/{hours}` returns what one device did lately, for
the sheet that shows it, finished: a display draws its paths and shows its words
(`history_view.py` lists the fields). It has no body, no entity ID and no range
other than 24 hours, and 3 hours for a tile that shows only the line of a number.

- A sensor with a unit has a line of 72 means, or 36 for 3 hours, with a gap where
  nothing was recorded. The gateway reads Home Assistant's own five minute
  statistics, at most 289 short rows. A sensor without a `state_class` has none, so
  its states are averaged instead.
- Any other device has a bar and a list of its changes. The words are those of its
  tile. Above 400 changes the older ones are drawn coarser: each word keeps its
  share of the time, and the newest 40 changes stay as they were. The list then has
  those 40 and says how many came before, and the count is still that of the whole day.
- A thermostat and the weather have both: the temperature, and for a thermostat its
  targets and what it did.
- Home's Board has the frames its flaps showed.

Times are the house's, in the 12-hour form of every clock text the gateway writes.

The key must belong to an item of the view that display shows, in its current
session and epoch, with current readings: any device of a room, or of Home's weather,
speaker, climate, garage, lock and Board cards. Scenes have no history in Home
Assistant.

**Who may read it.** The admitted wall displays read all of it. What people or their
presence operate also says when somebody was at home, so a viewer gets only the past of
measured values, by a list of what is allowed (`measures` in `room_history.py`): the
weather, and a sensor of temperature, humidity, air pressure or air quality whose
`state_class` is `measurement`. A target has the class of a temperature but no
`state_class`. Of a thermostat a viewer gets the temperature, without its target, its mode
and the time of its last change. Everything else is refused with 404, for example lights,
fans, shades, speakers, switches, appliances, doors, locks, motion, the Board's frames and
every kind or class the gateway does not know. A light that a presence sensor switches is a
light in this rule. A reading of power is refused too: it can belong to one appliance, and
nothing in it says whether it does. A test goes over every kind a binding may name, and a
new one fails it until somebody decides. Current readings are not affected.

The rows of a view follow the same rule, so a display decides nothing: `past: true`
stands in the row of each device of a room that this display may ask about, and on Home
in the speaker, garage and lock rows, whose sheets have a button for it. `power: true`
marks a room's reading in W or kW, whose tile draws its last three hours.

State history is read with `GET /api/history/period` on a connection of its own
(`state_history.py`), with a limit of 1 MiB and 10 seconds. A message above the
shared socket's limit would end every display's connection. Any signed-in user
may read both sources, so they need no new grant or token scope. What was read is kept
for five minutes, or until the device changes, and shared. The answer is drawn from it
anew for each request, so a display that asks every minute shows times that are right.
New reads are rate limited. A day over the limit is answered with "Too many changes to
show", which is kept for five minutes too: another read would end the same way.

## Home detail projections

The gateway derives these optional fields only from the connected policy.
A room sharing the same entity does not request Home detail. No client
supplies an entity ID, upstream URL or service name.

- A weather feature that allows temperature may receive `forecast`. The
  gateway subscribes to daily updates on the existing socket and keeps up to
  seven dates with condition, high, low and precipitation probability.
  A source that reports no probability gets `amount` in words instead, such as
  `0.6 in`. Snow gets none: sources report melted water, not depth.
  Recovery requests a fresh forecast. Unsupported sources keep current state.
  Leaving Home ends every forecast subscription, but the gateway keeps the last
  rows for up to six hours. The first answer to the next Home has them, so the
  card is whole at once. HA's own answer, a refusal, an unusable state or a lost
  connection ends them.
  Today's high and low also cover the temperatures measured since midnight at
  the house while a display had Home open. A gateway restart forgets them.
- The same weather item may carry `night` and `more`. `night` is set while
  `sun.sun` is below the horizon. The gateway reads that entity only while a
  display has Home open; it needs no binding, and without it nothing is said
  about night. `more` holds up to 24 hours ahead, the wind, the air pressure and
  the forecast's credit, all in words, from a second forecast subscription and the entity's
  own attributes. Those attributes never enter the shared projection.
- `sky` is the same weather in finished words, and what a display draws. `weather_sky.py`
  makes it last. `value`, `condition` and `detail` are the reading and `icon` its drawing.
  Each of `days` has its date and weekday, the condition with its drawing, high, low, rain
  and one line for the calendar, which names the source when there are several. A value
  that was not reported is left out. The display only adds which day is today: that day
  then takes what stands in its `dark`, so that a clear sky has a moon, and `at`, the
  temperature now. `panel/client/tests/weather-row.json` is the row both sides are tested
  with. `forecast` and `night` stay for a display that was loaded before `sky` came.
- The sun and the hours are extras with a subscription each. HA may refuse,
  omit or never answer either one: Home still goes live at once, and the
  gateway neither reconnects, asks again nor logs it. An extra never joins the entity
  subscription of a view, which names exactly that view's entities.
- `old`, such as `Updated 6 AM`, says that the source has not answered for three
  hours. met.no is read about every 57 minutes, so one missing answer stays
  silent. Its hours start with the one after the last answer, which dates it. A
  source without hours is dated by HA's last update of the entity.
- A notification sensor can carry up to 32 visible `notices` with text
  and an active flag. The active item keeps a place even past the cutoff.
  Text is bounded to 512 UTF-16 units. Links and image metadata are excluded.
  A notice whose text contains its own ID or source name is withheld, unless that
  source name is one short lowercase word, such as `garage`. With no notice to
  show, `idleArt` is an opaque name for the publisher's idle picture.
- On a control display the `notice` card action also takes `show` and `clear` with
  the `text` and `createdAt` of one notice. `show` pauses the shared rotation on
  it. `clear` dismisses it and resumes a rotation it paused. Each is refused
  when the publisher's current list no longer has exactly that notice.
  A pause that `clear` made is given back however the request ends, also when its
  display opens a room, loses its link or closes the page meanwhile. This is the one
  thing that outlives a display. A card has to declare for it what it may send
  (`RETURNS`), and it sees no view then, so HA is asked for the publisher's state first.
  Without an answer nothing is sent, and a pause that somebody set meanwhile stays:
  its resume time is another one. The next `notice` request is refused as busy until
  then, for at most 30 seconds. The reply waits for it no longer than 2 seconds. A
  pause that could not be given back, or that had not shown after about 12 s, stands
  for its 10 minutes, and the log has `nothing given back`.
- Verified kitchen timer and alarm pairs carry a numeric `timerSlot` from
  one to three. A complete, unique timer, name and alarm set is required.
  With Home controls enabled, authorized walls in rooms can receive
  `ringingSlots` over their existing socket. Only slot numbers travel with
  the room. Timer commands require the active Home session.
- `scheduleGlance` has one or two dated rows: today, and the next school day.
  A day off keeps the calendar's own note with no rotation day. For the few
  seconds after midnight before the publisher moves on, the day that is over
  is left out. A publisher that missed a whole day gets no glance.
- `schoolCard` is the Home card of each school sensor as ready text: `today`,
  `when`, `title`, `flag`, `note` and `rows`. `school_card.py` writes both
  together, so they give the same reason for a day off. A day off is the class
  calendar's own reading, or a season input that reads exactly `off`; the
  season wins over a day that is still listed. A missing or unknown season
  input, or a publisher that is lost, is a fault: `note` then says the source
  is not updating. The panel leaves out the day words once `today` is over.
  A source that cannot be worded gets no card, and Home shows its summary.
- `schoolDays` contains date, title, text and status for up to 28
  selected menu rows or seven schedule dates. Optional `menuLines` preserve
  numbered choices. A schedule date can carry its `note` and up to 32
  `classes`, repeated periods included. A date without school says why, in the
  words of Home. When the last weekday of the seven has none, the first day
  back follows as an eighth row.
- A class has `name` and `icon`, and where published `period`, `time`, `who`
  (teacher and room), `quiet` and `course` (the full name, in the rotation
  only). `period` is its row in the day, from 1: the codes of the school's
  system stay in the gateway. The publisher marks Lunch and Advisory `hidden`
  so that the card can leave them out. The sheet shows them as `quiet`.
  `private` and `hide_on_calendars` withhold a class everywhere, also under
  the same name on another day: `withhold` marks those copies before Home, its
  icons and the sheet read the publication.
- `schoolUpdated` is one line for both sheets: when the publisher last wrote,
  and for the schedule whose rotation it is and whether the calendar and
  PowerSchool answered. An error text never leaves the gateway.
- `who` and the school's name in `schoolUpdated` go only to the two displays
  with controls: together with the hours they say where a child is, and the
  original asks for a sign-in before it tells that. `hide_people` takes them
  out for every other display.
- `lunchMenus` adds the target date and up to 256 school dates across the
  published schools, keeping the dates closest to the target. A school nobody
  selected is marked `other`: it has a tab and a month in the sheet, and no
  part in the week, the warnings or Home. Past the limit its dates go first.
  A hidden or private school is not sent. An aggregate
  error marks every reported menu stale. With an otherwise healthy report,
  a school reporting a failed fetch marks only its own menus stale. Older
  publishers without school-level status use the aggregate status.
  A blank target date can leave the summary null while full menus are
  available. Home can label the next listed date without changing the
  week or the target used for browsing.
- `scheduleCycle` contains six rotation days with up to 32 visible classes
  each, and `periods`, the number of rows. A hidden date suppresses this overview. A rejected schedule field
  suppresses the reading until replaced or removed, so a fallback cannot
  reintroduce a hidden class. Selection and season inputs stay off the wire.
- `scheduleSheet` holds what the Schedule sheet says around those rows: the `days`
  with their names, the one `shown` first, the `tags` over the rotation and the
  `legend` of its icons. It is there with `schoolDays` or `scheduleCycle`. A display
  that is without a link once `today` has passed takes the days and tags in
  `after`: the same dates, none of them called today or tomorrow, and the next day
  with rows first.

A tap for another month of a menu waits up to 11 seconds in its own answer.
AppDaemon fetches one menu at a time, behind a running refresh, and reports no
failure. So a menu that is not there yet is a normal answer with `waiting` and
a line to show, and `{"op": "read", "wait": true}` is held until it is there.
Until then, or for 30 seconds, a second tap from any display gets `busy`. A
command that Home Assistant refuses is `rejected` at once. The gateway never
repeats the command. Reads that a card names in `SHARED` take no
turn, so a display that waits does not hold back the other one. For the details of a
movie that includes a Like or a Dismiss: only a second title waits, because AppDaemon has
one place for all of them.
