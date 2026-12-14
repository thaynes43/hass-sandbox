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
| `PANEL_DISPLAYS_FILE` | Absolute path to a private JSON object mapping each lowercase SHA-256 token digest to a unique display ID. All displays use the `everyday` profile. |
| `PANEL_DIST_DIR` | Absolute path to the built client directory containing `index.html`, `version.json`, and `assets/`. |

Mount the client build and the two configuration files read-only, with both
private files outside the client directory. Serve this app through the LAN HTTPS
ingress at the configured origin, including the WebSocket upgrade at `/ws`.
Keep the ASGI listener private and route probes to `/healthz`. Use one worker so
the runtime owns one HA connection. Restart to apply bindings or display digest
changes. The HA credential stays on the server.

Generate a unique `secrets.token_urlsafe(32)` token for each display in the
operator's trusted environment. Store only its SHA-256 digest in the display
file and deliver the token through a private operator channel. Open `/` on
that display. New displays go to `/activate`. Use the form to enter the token,
or use trusted provisioning to set its
host-only `panel_session` cookie. Activation submits the token in a same-origin
POST and sets a Secure, HttpOnly, SameSite=Strict cookie valid for one year.
To revoke a token, remove its digest and restart the runtime. Keep body and
header logging disabled on the activation route at the ingress.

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
It counts HTTP requests plus one socket per load, checks cache misses on
reload, and adds all decoded incoming socket messages to HTTP Resource
Timing transfer bytes through 500 ms of HTTP quiet after Home and the version
check are ready. Startup must settle within five seconds. This incoming byte
estimate excludes outgoing messages, socket framing and TLS.
Gzip totals conservatively include all built JS and CSS. It then observes
long tasks for a full idle minute. The single JS heap sample is diagnostic.
The two-hour CI soak, hardware checks and signed parity remain separate.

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
NODE_PATH="$PWD/panel/tools/node_modules" timeout 250 nice -n 19 node panel/runtime/tests/connected.cjs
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
