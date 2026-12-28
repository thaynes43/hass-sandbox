# Connected Panel runtime

Build the connected client in `panel/client`. Use Python 3.12, the locked
production gateway dependencies from `panel/gateway/uv.lock`, and the ASGI
server pinned in `requirements.txt`. Install the ASGI server into the same
environment as the gateway. Run from the repository root with that environment.

```sh
PYTHONPATH=panel/gateway python -m uvicorn panel.runtime.serve:create_app \
  --factory --host 0.0.0.0 --port 8000 --workers 1 \
  --ws websockets-sansio --ws-max-size 4096 --no-access-log
```

Set these values explicitly in the deployment environment.

| Variable | Value |
| --- | --- |
| `PANEL_ORIGIN` | The browser's exact HTTPS origin, without a trailing slash or an explicit default port. |
| `PANEL_HA_URL` | HA's `ws://` or `wss://` URI ending in `/api/websocket`. |
| `PANEL_HA_TOKEN` | HA credential injected privately. The gateway reads it at upstream connection time. |
| `PANEL_BINDINGS_FILE` | Absolute path to the private connected-policy bindings JSON. |
| `PANEL_ADMISSION` | `token` (default) or `lan` (read-only by default). |
| `PANEL_DISPLAYS_FILE` | Absolute path to a private JSON object mapping each token digest or LAN address to a unique display ID. By default all displays use the read-only `everyday` profile. |
| `PANEL_MUSIC_ORIGIN` | Optional separate HTTPS origin of the Music Assistant player. Requires card actions. Only control displays receive that frame permission and launcher. The player loads after a tap, keeps its own authentication and stays open until someone returns to the panel. If a new version of the panel is waiting, the page reloads two hours after the player was opened at the latest. Its sign-in is kept by the browser for this origin and is shared with a Home Assistant dashboard that frames the same player, when all three hosts are under one registrable domain. “Sign in with Home Assistant” cannot open inside the panel, because Home Assistant refuses to be framed by another origin: use a Music Assistant name and password. A display says so above the player until someone taps “Got it” there. Omit to disable. |
| `PANEL_CARD_ACTIONS` | Set to `1` for Home card actions. Requires LAN controls and the current display session on Home. A speaker and a thermostat of these cards may also be asked from the sheet in their own room: by a control display, while it shows that room, and only where the room itself may change that speaker's `volume` or that thermostat's `temperature`. |
| `PANEL_BOARD_URL` | Optional: `http://host:port` of the program in [`board/`](../../board/README.md) that keeps the Vestaboard. With it Home's Board asks and tells that program, and nothing more goes to the controller of AppDaemon; only the library and AI stay there. Without it everything is as before. Requires `PANEL_CARD_ACTIONS`. |
| `PANEL_BOARD_TOKEN` | The `BOARD_TOKEN` of that program, injected privately. Required with `PANEL_BOARD_URL`. No display gets it. |
| `PANEL_TIME_VIEWS` | Set to `1` to log how long each view change took: waiting, in the house, and on the display. Also logs the close code when a page leaves, and once a minute the display's own figures (tap, long tasks, memory, reconnects). Numbers only: no room, name or address. |
| `PANEL_CHIME_TRACKER` | The device tracker of the kitchen display, such as `device_tracker.kitchen_display`. The control display at the address in its `ip` attribute chimes for a kitchen timer without anyone turning the sound on. Requires `PANEL_CARD_ACTIONS`, and an entry for that address in `PANEL_DISPLAYS_FILE`: a display at an unknown address is not admitted at all. |
| `PANEL_CHIME_ADDRESSES` | The LAN addresses, with commas between them, of control displays that chime as well, also while the tracker reports nothing. Requires `PANEL_CARD_ACTIONS`. The start of the log says how many of them are control displays. |
| `PANEL_GARAGE_STOP` | Set to `1` to include confirmed Stop actions for the two mapped garage covers. Requires existing entry controls. |
| `PANEL_ROOM_DETAILS` | Set to `1` to add color, position, tilt, track and TV commands to room devices that already have the matching grant. Off by default. See below. |
| `PANEL_HEALTH_REPAIR` | Set to `1` to add Repair, Cancel and auto-repair to the Health sheet of a control display. A repair cuts the power of real equipment, so it is off by default. Requires `PANEL_CARD_ACTIONS`. |
| `PANEL_PHOTO_SETTINGS` | Optional. Set to `1` only for the controls build and its admitted display addresses. |
| `PANEL_CONTROLS_FILE` | Optional absolute path to the private grants file for the LAN controls client. |
| `PANEL_DIST_DIR` | Absolute path to the built client directory containing `index.html`, `version.json`, and `assets/`. |
| `PANEL_CAMERA_STILLS` | Unset or `0` by default. `1` enables stills in LAN mode with valid Home camera bindings. |
| `PANEL_CAMERA_VIDEO` | Unset or `0` by default. `1` enables selected live video in LAN mode with stills enabled. |
| `PANEL_CAMERA_WALL` | Defaults off. `1` adds automatic wall and focus playback. Requires video and nine Home cameras. |

Mount the client build and the two configuration files read-only, with both
private files outside the client directory. Serve this app through the LAN HTTPS
ingress at the configured origin, including the WebSocket upgrade at `/ws`.
Keep the ASGI listener private and route probes to `/healthz`. Use one worker so
the runtime owns one HA connection. Restart to apply binding or display map
changes. The HA credential stays on the server.

Both modes allow 16 simultaneous WebSockets across the gateway. Each open
dashboard tab uses one. At capacity the page can load while its socket is
refused. Close unused tabs to free a slot. The panel retries automatically.

### LAN access

With `PANEL_ADMISSION=lan`, key the display map by individual private IPv4
addresses and use a policy with no actions. Only the trusted ingress may
reach the listener. It must overwrite `X-Forwarded-For` with the single
client address. Browsers at the same address share six connections and
open `/` directly without activation or cookies.

### LAN controls

OP1355 is a separate opt-in. Set `PANEL_DIST_DIR=/app/dist-controls` and
`PANEL_CONTROLS_FILE` together. Mount a private JSON document outside the client
directory, supplied through encrypted deployment configuration. The gateway
requires the controls build marker, LAN admission, `enabled` equal to true,
a nonempty list of already admitted `display_addresses` and at least one grant.
Keep the two display addresses reserved. A browser at either address gets
that display's rights. Do not use a shared NAT address. Other addresses keep
the everyday profile, media access and read-only behavior.

Each row binds one `view`, opaque `key` and exact `entity` from the read policy.
Supply `power_grants` and `level_grants` arrays for lights and fans, which
can be empty. Optional `device_grants` rows add an explicit `actions` array
for switches, listed shades and scenes, media playback and volume, or a
single Fahrenheit setpoint between 60 and 80 in heat or cool mode. Optional
`entry_grants` rows allow both directions for a named lock or garage door. A lock
that is jammed or unknown, or whose last request failed, takes either one.
The browser requires a second tap within ten seconds for each entry action.
The gateway rechecks the active view, grant, freshness and current state and
requires a matching Home Assistant observation. An unconfirmed response is
never retried. Check actual state before trying again. A newer reading takes
the question back, except for a garage door's Stop. The door reports its position
about twice a second, so that question stays open, within the ten seconds, while
the same door still reports opening or closing on the same connection. After a
question that ended by itself, or a report that changed the keys, the browser
ignores taps on Open, Close, Lock and Unlock until 1.5 seconds pass without one.

A shade's Stop is the one exception. Many shades report `open` or `closed`
while they still move, so nothing shows that they stopped. There the answer
means only that Home Assistant accepted the Stop. Stop also works while a move
from the panel is still waiting, and it ends that move's command.

The optional `refresh_room_sources: true` setting requires the three exact
Study shade scene rows and Back Yard spa transport row. It selects the current
Office scenes and spa source before validating grants. Missing, ambiguous or
unexpected source rows prevent startup. Scene activation confirms a reported
activation time. It does not prove physical travel.

`PANEL_ROOM_DETAILS=1` adds commands to room devices that the controls file
already grants. It needs no new grant, and only the control displays get them:

| Existing room grant | Added commands |
| --- | --- |
| Light `level` | `warmth` (color temperature in 50 K steps), `color` and `key_effect` |
| Fan `level` | `key_mode` (such as Breeze) and `key_direction` |
| Known shade open and close, both | `position` and `tilt`, whole percents; `key_tilt_open` and `key_tilt_close` where the shade reports both |
| Speaker or TV `volume` | `key_next`, `key_previous`, `key_mute`, `key_shuffle`, `key_repeat` and `key_source`; for a TV also `key_off`, and `key_louder` and `key_quieter` where it takes no level |
| TV `volume`, `play` and `pause`, all three | `key_toggle`, Play or Pause in one key while it only says that it is on |

Most shades tilt only with the cloth down, and a tilt sent to an open one could
run it all the way down. So `tilt` is refused unless the shade reports position
0, or a tilt above 0 while it is neither opening nor closing. The keys Tilt Open
and Tilt Close are HA's own two services, as on the original dashboard: they
work at any height, and a shade that is up may come down first. The tile then
says "Coming down to tilt…" until the shade reports another place.

The gateway describes these keys itself, in `details.keys`: their words, order,
drawings, arguments, what can be pressed now and, where it matters, a second
line that says what a press will do. A display draws the list and
sends a pressed key back. A `key_` command is admitted only while the list offers
exactly that key with those arguments, so a new key needs no new client code.
A source, an effect and a fan's mode are names from the device's own list. The
key sends the place in that list and a mark of the name, and the gateway puts the
name in as the call goes out. A list that changed in between is refused. Most
lights never report their effect, so there "confirmed" means that Home Assistant
accepted the call.

Home's Music sheet draws the same kind of rows, under its own switch: source,
shuffle, repeat, and Group, the other speakers that play along. A speaker joins
the one that leads the other's group, never a member. If music plays there and
not here, this speaker goes to it; otherwise the other one comes, and Music
Assistant takes it out of its old group first, as after the original's dialog.
Its key says so beforehand: "Stops its own music", "Leaves its group". One that
leads a group with music cannot be taken away, because Music Assistant would
leave it where it is and report no error. Its key is grey and says "Leads its
group's music". A silent group ends when its leader goes: "Ends its group". A
press goes out only while its key still says the same. A speaker leaves by the
same key. The one that leads stays, and pressed there, this one leaves. "Others"
stands for members without a card. If one of them leads, nobody can join from
here, and the keys say "Another speaker leads". With the same switch the group
row and the line below are also in the speaker's sheet in its room.

A line shows how far a track is and how long it is, on every display. It runs on
by itself between two reports. Where the speaker can do it, a control display
moves it: one command when the finger lifts, meant for the song that was playing
when it came down. Radio and other streams have no length and no line. A TV with
a known length has one that nobody can move.

A command exists only while the device reports that it supports it, and only
inside the range it reports. Locks, garage doors, thermostats, scenes, switches
and Home get nothing. A cover that reports itself as a garage, door or gate is
refused. Room items also carry a `details` field with these readings for every
display. To turn it off, unset it or set `0` and restart: the policy is then the
same as without the feature, and the room sheets hide these controls.

Set it only after every control display runs a client from the same release or a
later one. An older client refuses a room's whole list of grants when it finds a
command it does not know, so that room would show no controls at all.

To disable control, unset `PANEL_MUSIC_ORIGIN`, `PANEL_CARD_ACTIONS`, `PANEL_GARAGE_STOP`, `PANEL_HEALTH_REPAIR`, `PANEL_ROOM_DETAILS` and `PANEL_PHOTO_SETTINGS`, remove the controls file setting and select `/app/dist`
in the same rollout. The original display map and Home Assistant credential
remain unchanged. Verify zero actions and check the live read-only views.

At startup the runtime logs one line of counts, for example
`Home locks: 4 bound, 4 with a pending helper`. It is a WARNING when either
number is below four: a lock without its bound `input_select.*_lock_pending`
helper reads Locked while an unlock is pending or has failed. The line has no
names or states.

OP1378 adds a separate, default-off Photos editor. It requires the LAN controls
profile and the two existing Home publishers. Route GET and POST for
`/assets/photo-settings` to the application without caching. The browser sends
its current Home epoch. The gateway checks the ingress address, profile,
active session, view and upstream generation on every request. Only the wall
displays receive filter content, person and album names, favorites or aliases.
Keep request and response bodies out of logs. The public Home model is unchanged.

AppDaemon remains the only writer. The gateway maps typed operations to the
two existing relay scripts, with no client-selected service or entity. Explicit
fetch can use a paused filter once. Pause uses the existing toggle and checks
the reported target state. The UI does not automatically retry commands, except
while the frame is busy with another display.

The same flag enables previous, pause and next on Home. These need the photo
frame alone, not a readable fetcher configuration, and answer with an empty
object. `show` names one of the few photos the display already has beside the
current one, pauses the frame if it plays and selects that photo. A repeated
request changes nothing. `next` and `previous` also pause first. They serve a
display that has no names for the neighbors.

Home photos come from `/assets/frame/<name>-<width>x<height>`. The name is the
opaque revision of the current photo or of one up to three places away. The
order comes from the options of the frame's own picker,
`input_select.wall_display_photo_frame_image`, when Home binds it. Otherwise the
gateway follows the file numbers up to the count of the latest fetch, and a step
of one photo is the frame's own Next or Previous, which skips a photo that
failed to download. Each JPEG
has exactly the requested size, at most 800,000 pixels, and a byte limit of
0.184 per pixel: 44,000 for the picture on a 1920 by 1080 display, and never more than
96,000. A larger or denser display asks for the largest size of the same shape and enlarges it.

Saves require the current revision, a complete valid configuration and a
matching AppDaemon save acknowledgment and readback. An independent writer
can still race after the revision check. Reload after conflicts or uncertain
outcomes. Unset the flag to remove settings access without changing the frame.

The [browser test](tests/connected-controls.md) uses a simulated upstream.

### Token access

With `PANEL_ADMISSION=token`, each display can open two connections. Use
lowercase SHA-256 token digests as display map keys.

Generate a unique `secrets.token_urlsafe(32)` token for each display in the
operator's trusted environment. Store only its SHA-256 digest in the display
file and deliver the token through a private operator channel. Open `/` on
that display. New displays go to `/activate`. Use the form to enter the token,
or use trusted provisioning to set its
host-only `panel_session` cookie. Activation submits the token in a same-origin
POST and sets a Secure, HttpOnly, SameSite=Strict cookie valid for one year.
To revoke a token, remove its digest and restart the runtime. Keep body and
header logging disabled on the activation route at the ingress.

### Home cameras

The connected runtime mounts camera routes only when enabled. Stills require
`PANEL_ADMISSION=lan` and one to nine distinct cameras in the private Home
bindings. Enable `PANEL_CAMERA_STILLS=1` for previews and also set
`PANEL_CAMERA_VIDEO=1` for live playback. The runtime refuses invalid flag
values and unsupported combinations at startup.

The Cameras view and Garage popup post their current Home epoch and opaque camera
keys to `POST /media/cameras`. Still reads use `GET /media/cameras/{key}`.
The optional live reader uses `GET /media/cameras/{key}/live`. Reads carry
`X-Panel-Epoch`. Requests require same-origin fetch metadata. Demand also
requires the configured `Origin`, and reads check it when present. The
gateway checks the admitted LAN address, active Home WebSocket epoch and
policy. Each read also requires current demand for the key.
The gateway rechecks demand on view or upstream changes. The browser
releases it when it hides or closes the detail. The gateway also expires
inactive demand after 150 seconds if the release did not arrive. A still read
renews it, and so does a live stream with each part the display takes. A picture can
therefore stay on screen for hours, and a display that is gone lets its demand lapse.

Stills are JPEG responses of at most 300,000 bytes with
`Cache-Control: no-store`. The gateway serializes upstream still reads and
shares concurrent requests for the same camera. A gateway process serves up to
four live outputs at a time with no limit on their length, and answers 503 beyond that.
Every wall on screen shares one composite and one encoder. Playback
requires Media Source Extensions and the reported codec. A focused view
receives the original H.264 fragmented MP4 with optional AAC. The player starts
muted, and only a tap turns the sound on. Garage requests just its marked camera and starts video automatically
when granted, including with the wall disabled. It falls back to snapshots
while no live output is available and keeps trying. Video trails the door sensors by a few
seconds. `X-Panel-Skip` tells the player how many seconds at the start of a stream are
already old. Camera URLs, entity IDs and credentials stay on the server.

When the wall is enabled, the demand response advertises
`X-Panel-Camera-Wall: 1`. Only the admitted Home session can request
`GET /media/cameras/wall/mosaic`. It supplies all nine opaque keys in ASCII
order in one comma-separated `X-Panel-Keys` header. The gateway derives that
order independently and keeps all nine grants under review. Revoking any
grant ends delivery. A camera that Home Assistant reports unavailable does not: the
other eight play on, its tile says so, and nobody asks for it until it is reported
again. Then it starts at once. With all nine unavailable there is no wall.

The gateway opens one HLS reader per authorized tile on demand. It reads the parts of about
one second that Home Assistant publishes while a segment is still being filmed (`ll_hls`, on
by default), and complete segments when there are none. A camera that nobody watched shows its
first picture as soon as Home Assistant has the first part of it. The gateway decodes them in memory on one
worker and emits a silent 1920×1080 H.264 stream at ten frames per second on another, 640×360
for each camera. All displays share it. The pictures keep the color format of the cameras from
the decoder to the encoder, so nothing converts them on the way. Expect
the length of a part, or of a complete segment, plus output buffering. Each tile plays its
pictures by the clock of its camera, keeps at most sixty-four of them, and skips ahead when it has
fallen behind. A camera without parts sends ten seconds at once, and then plays at five frames per
second. A camera whose stream is still opening shows its last still for up to ten seconds, and the part of
its stream that is already old when it opens is not shown. A lost input
gets an offline mark and is opened
again after 5, 10, 20 and then every 30 seconds. A display that falls behind loses
its own stream only. When the stream fails, the display labels the fallback snapshots. Hiding or closing
the view releases media. Set the wall flag to zero to retain the still grid
and manual single-camera playback.

### Card artwork

The client requests `GET /assets/art/{revision}` with `X-Panel-Frame: 1`
using the same admission checks as the Immich frame. The gateway only reads
existing local files from the media dashboard, dashboard notifications and
countdown publishers. AppDaemon remains the sole producer. No browser calls
a poster vendor, ComfyUI or an HA media URL. A failed image leaves its text
in place. The poster of a dismissed film is on no card. Only the Movies sheet of a
control display is told its revision, and only while the publisher lists the film.

`GET /assets/rating/{source}/{score}` answers an admitted display with the logo beside
a film's rating, a fixed picture of the build. A Rotten Tomatoes score of 60 % and more
gets the fresh one.

A single gateway shares its latest JPEGs across displays (a notice is at most 960 by
600 and 180,000 bytes, a countdown 64,000 and a poster or cover 48,000 bytes), coalesces reads for the same revision and rechecks
the publication before returning bytes. Closing Home or losing the upstream
connection makes the images unavailable. The browser discards object URLs
when it hides or removes the image.

Run the runtime tests from the repository root with the gateway development
environment active. The tests create temporary synthetic configuration and
use a fake HA WebSocket on loopback.

```sh
PYTHONPATH=panel/gateway nice -n 19 python -m pytest -q panel/runtime/tests
```

The connected browser test starts two loopback servers with temporary test
identities and a short-lived TLS certificate. It drives the built client
through activation, all routes, a changed reading, lost upstream connectivity
during layout editing, recovery, layout persistence and sign-out. It uses
OpenSSL and the Chromium version pinned by the tools lockfile. A separate
LAN context simulates address forwarding, opens Home and room details, then
checks that switching to an unlisted address denies access.

On LAN Home the test enforces R1, R2 and R4 at provisional 6× throttling.
It measures served gzip script and stylesheet sizes from cold HTTP responses.
The observer tracks requests from navigation through the cold 60-second idle
window and a final HTTP settle. It rejects on-demand assets fetched anywhere
in that window, including imports started after the first quiet period.
Each settle requires 500 ms of HTTP quiet within five seconds. The transfer
estimate adds decoded incoming WebSocket bytes to HTTP Resource Timing
transfer bytes. It excludes outgoing messages, socket framing and TLS.
The test counts HTTP requests plus one socket per load and checks cache
misses on reload. It observes cold idle long tasks for R4, and reports a
single diagnostic JS heap sample.
The two-hour CI soak (below), hardware checks and signed parity remain separate.

The connected camera browser fixture uses synthetic LAN sessions and stills.
It exercises the default-off path and enabled preview demand through the
runtime. Camera playback and compatibility need separate device evidence.

Both contexts also measure R3 before their final audit. The synthetic upstream
records every subscription the real gateway sends, and `measureScope` in
`panel/tools/budget.mjs` checks them. Each must name a nonempty,
duplicate-free set of entity IDs that is exactly one authorized view. The
first and final active scope must be Home. Before starting the gateway,
the fixture sends authenticated requests with missing and empty entity
filters. Both must be rejected. Any such request from the gateway fails
the test even if the fixture rejects it. The log line `lan Home R3`
reports the Home subscription size, unlisted entities, negative probes checked and
unfiltered frames accepted. These are synthetic bindings, so they are not a
production Home measurement. Full performance acceptance remains separate.

After the R3 audit, the LAN run measures R10 with synthetic faults on the
loopback links, then checks denial. Three faults run in order:

1. The Home Assistant fixture closes with code 1012, refuses for one second
   and returns with a changed reading. The measurement runs from the moment
   it accepts again until the browser shows the new reading. The limit is 10 s.
2. The ingress severs the display's app link and refuses each retry with a
   WebSocket close or HTTP 503 for 60 s. The upstream reading changes
   meanwhile. It measures the stale warning from the cut (limit 10 s), the
   continuous window (at least 60 s, with retries but no admission) and the
   new reading from restore (limit 5 s). There is no reload or manual
   reconnect.
3. CDP pauses page JavaScript at a breakpoint for 5 s, then resumes it
   and dispatches a synthetic persisted pageshow. Both debugger events and a
   delayed page timer confirm the pause. The first navigation tap to a room must show its
   reading within 2 s, including the resume and pageshow before the tap.

Every boundary is a Linux `CLOCK_MONOTONIC` reading. Python's
`time.monotonic_ns()` takes the server side and Node's `process.hrtime` the
browser side. Starts are taken at the fault server's boundary or before requesting
JavaScript resumption. Ends are taken after Playwright sees the result, so polling can only
lengthen a reading. `measureRecovery` in `panel/tools/budget.mjs` rejects
missing, mislabelled, out-of-order or unchanged evidence and any limit crossed.
The log line `LAN R10` reports the five metrics. These faults are desktop
Chromium 134 simulations at 6x throttling. They are not physical sleep,
WiFi loss, real Home Assistant restarts or a soak, and they do not satisfy
the full integrated report.

Run from the repository root after building the client.

```sh
uv sync --directory panel/gateway --locked
uv pip install --python panel/gateway/.venv/bin/python -r panel/runtime/requirements.txt
npm --prefix panel/tools ci --ignore-scripts --no-audit --no-fund
nice -n 19 panel/tools/node_modules/.bin/playwright install --only-shell chromium
NODE_PATH="$PWD/panel/tools/node_modules" timeout 330 nice -n 19 node panel/runtime/tests/connected.cjs measured
NODE_PATH="$PWD/panel/tools/node_modules" timeout 270 nice -n 19 node panel/runtime/tests/connected.cjs sheets
NODE_PATH="$PWD/panel/tools/node_modules" timeout 270 nice -n 19 node panel/runtime/tests/connected.cjs views
NODE_PATH="$PWD/panel/tools/node_modules" timeout 120 nice -n 19 node panel/runtime/tests/connected.cjs files
```

CI runs `measured`, `sheets` and `views` at the same time on separate runners.
`measured` holds the timed LAN checks, so nothing competes with them. `files` follows it
on the same runner: files that fail, come late or never come, and every sheet of Home
left open past the ten seconds after which a missing file is told. It runs four pages at
a time and shortens the ten seconds where they need not be real. `sheets` opens every
sheet of Home and of the rooms and closes them in every way. The parts `home`, `cards` and `taps`
of the [controls test](tests/connected-controls.md) follow it on the same runner. `views`
holds all other checks, two at a time. Without a part, the script runs all four in turn.

A new check of `views` or `files` is an entry in `VIEWS` or `FILES`: each has a gateway
and a display of its own, and a free worker takes the next one. The log has the seconds
of each, so put a long one near the top. A check of `views` that compares times goes in
`VIEWS_ALONE`: it runs after the others, with nothing beside it.

## R8 first usable tap

After the connected browser test exits, Panel CI runs a separate LAN loopback
check against the built client and synthetic upstream in Chromium 134 at 6× CPU
throttling. It opens Home in a fresh browser context, then reloads the same page
with the cache intact and confirms a cached asset was used. Both loads must
return HTTP 200 and render the live weather reading on Home with the detail
closed. One touchscreen tap must open the Weather detail and show its specific
reading with no stale banner. The Home subscription must be the only active
scope, with zero writes, page errors or off-origin requests.

Each duration starts on the host's monotonic clock before navigation or reload
and ends once Playwright sees the usable detail. The cold limit is 3000 ms and
the warm limit is 1500 ms. Both limits are inclusive, with one measurement per
load and no retry. The `LAN R8` summary reports only `coldMs` and `warmMs`. These
are desktop fixture timings. Hardware, installation and owner acceptance have
separate gates.

Run from the repository root after the setup above.

```sh
NODE_PATH="$PWD/panel/tools/node_modules" timeout 35 nice -n 19 node panel/runtime/tests/first-tap.cjs 2>/dev/null
```

## R9 two-hour soak (hosted CI only)

`panel/runtime/tests/soak.cjs soak` measures R9 in the manually dispatched
`Panel soak` workflow (`.github/workflows/panel-soak.yml`). It runs only on
`main`, has a 145-minute job limit and is never scheduled or run on pull
requests. The harness refuses `soak` outside a manual run on a GitHub-hosted runner on main. Never run the
soak in a pod or on a workstation.

It uses the LAN loopback harness from `connected.cjs`: the real built client
and gateway, the synthetic upstream and one LAN display in Chromium 134 at
6x CPU throttling. It loads Home once and stays there for 125 minutes, waiting
passively between steps. After a 10-minute warmup it takes seven heap samples
at even spacing (CDP forced GC, then `Runtime.getHeapUsage`). A burst runs
during warmup and halfway between each pair of samples, seven in all. Each burst sends 500
unique, increasing weather readings at 50 changes/s on an absolute schedule
through the upstream subscription that the gateway holds. A page
`MutationObserver` records each distinct reading shown.

`measureSoak` in `panel/tools/budget.mjs` validates the report. It fails if
any of these is missing, mislabelled or out of order:

- The run must last at least 2 h by `CLOCK_MONOTONIC`, and the wall-clock
  elapsed time must agree with it.
- There must be at least 5 min of warmup, then at least 3 samples. Each
  sample is post-GC, taken on Home and ordered, with gaps within 20 % of
  their mean, and the samples must span at least 1 h.
- The highest sample must be at most 50 MB. Growth, the least-squares slope
  scaled to a day, must be at most 5 MB/day.
- At least one burst must run and every burst must deliver. Delivery needs
  50 changes/s ±10 %, with every change reaching the gateway's subscription
  and Home shown. The page must show at least three intermediate readings,
  with one generated and observed in each third of the burst. The rate
  check covers both the entire burst and every 50 consecutive intervals. Readings must come only from that
  burst and never go backwards. The final reading must appear within 5 s of
  the last send.
- There must be zero reloads, crashes and page errors, Home must be the only
  active scope and no command may be sent.

The final reading alone never counts as delivery. The workflow passes
only on a zero exit status plus the `LAN R9 {metrics}` and `LAN R9 PASS` lines.
It then sets the job output `r9=pass`. The step summary holds only those
aggregate lines. This is a desktop simulation on a hosted runner. It is not
hardware, WiFi, a real Home Assistant or the seven-day display soak.
Installation and owner acceptance are separate.

For a brief, non-certifying functional check of one 2-second burst on
loopback, run the setup above and then:

```sh
NODE_PATH="$PWD/panel/tools/node_modules" timeout 120 nice -n 19 node panel/runtime/tests/soak.cjs burst-smoke
```

## Reserved-address admission

Set PANEL_ADMISSION=lan only behind an isolated internal ingress that
preserves client addresses and replaces untrusted X-Forwarded-For headers.
Enforce that ingress as the sole network path. Keep the ASGI listener, pod
and Service inaccessible to clients directly. Use a private display file
mapping individual reserved RFC 1918 IPv4 addresses to unique display IDs.
There is no subnet, cookie, code or expiry in this mode. The root URL goes
directly to Home. Each reload and WebSocket upgrade checks the current
address. Upgrades also require the configured browser origin.

A reservation associates an address with a device for DHCP. Anyone able
to take over the address has the same read access. Remove the mapping
and roll the gateway before retiring or reassigning a reservation. If an
intermediate proxy hides a display address, keep access denied and correct
the network path. Never permit a shared proxy address. Only the version
and dependency health probes are available to other internal clients.
