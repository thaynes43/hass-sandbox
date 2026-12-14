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
OpenSSL and the Chromium version pinned by the tools lockfile. Run from the
repository root after building the client.

```sh
uv sync --directory panel/gateway --locked
uv pip install --python panel/gateway/.venv/bin/python -r panel/runtime/requirements.txt
npm --prefix panel/tools ci --ignore-scripts --no-audit --no-fund
nice -n 19 panel/tools/node_modules/.bin/playwright install --only-shell chromium
NODE_PATH="$PWD/panel/tools/node_modules" timeout 80 nice -n 19 node panel/runtime/tests/connected.cjs
```

## Pair a wall display

On a trusted computer, open /activate. Use **Computer setup** once to sign
in with the provisioned manager token. Reopen /activate and choose **Create
code**. On the wall display open the panel root, enter the six digits
(including any initial zeros) and tap **Pair display**. Repeat with a new
code for each display. The manager token stays on the computer. A paired
browser cannot create codes.

To enable this option set PANEL_PAIRING_MANAGER to one existing display ID
and inject PANEL_PAIRING_KEY as a separate 32-byte random key encoded as
64 lowercase hex characters. Omit both to keep direct activation only.
Use one worker and one replica. Only the latest code is active. It expires
after five minutes, five failed guesses, successful redemption or process
restart. Codes and credentials stay out of URLs. Keep the pairing key
outside the client, logs, and plaintext configuration.

Each successful pairing issues a distinct signed read-only cookie for one
year. Restarting with the same key and manager preserves paired sessions.
Rotating either the signing key or the manager token and restarting revokes
all delegated sessions. Disabling pairing also invalidates those sessions.
Individual server-side revocation of paired sessions is unavailable in this
pilot. Clear the site's browser data to forget a session on one device.
