# Panel runtime image

`Dockerfile` builds the connected Panel runtime (`panel/runtime/serve.py` with
the gateway) and the built Svelte client into one image. Pull requests build and test locally on the runner. A push to main
publishes the same image that passed the isolated smoke test in that run.

## Build

Build from the repository root. BuildKit applies the Dockerfile-specific
allowlist `Dockerfile.dockerignore`, so the context holds only the client
sources, the gateway lockfile and runtime modules, and `panel/VERSION`.

```sh
docker build -f panel/docker/Dockerfile -t panel-runtime:"$(cat panel/VERSION)" .
```

The three stages use base images pinned by version and digest.

- `node:24.22.2-bookworm-slim` (matches `panel/client/.node-version`) runs
  `npm ci` and `vite build`.
- `ghcr.io/astral-sh/uv:0.13.6` (matches Panel CI) installs the production
  dependencies from `panel/gateway/uv.lock` and the ASGI server pinned in
  `panel/runtime/requirements.txt` into a virtual environment.
- `python:3.12.13-slim-bookworm` supplies the environment, the
  runtime gateway modules, `serve.py` and two separate clients at `/app/dist` (default) and `/app/dist-controls`
  (explicit grants only).

The final image runs as UID/GID 65532, with bytecode compiled at build time and
`/app` not writable, so it runs with a read-only root filesystem. It carries
the system zone database and defaults `TZ` to `UTC`. It starts one uvicorn
worker on port 8000 with access logging off. It holds no tests, fixtures,
fixture server, bindings, configuration or credentials.

## Run

The image sets only `PANEL_DIST_DIR=/app/dist`. Supply every other setting from
`panel/runtime/README.md` at run time. Set `PANEL_ORIGIN`, `PANEL_HA_URL`,
`PANEL_HA_TOKEN`, `PANEL_BINDINGS_FILE` and `PANEL_DISPLAYS_FILE`. Mount the two
files read-only outside `/app/dist`. The factory rejects missing or invalid
origins, upstream URLs and configuration files. It reads the HA token at
connection time. A missing or refused token keeps the upstream unavailable
and `/healthz` returns 503.

```sh
docker run --read-only --cap-drop ALL --security-opt no-new-privileges \
  -v /path/to/private:/run/panel:ro \
  -e PANEL_ORIGIN=https://panel.example -e PANEL_HA_URL=wss://ha.example/api/websocket \
  -e PANEL_HA_TOKEN -e PANEL_BINDINGS_FILE=/run/panel/bindings.json \
  -e PANEL_DISPLAYS_FILE=/run/panel/displays.json \
  panel-runtime:"$(cat panel/VERSION)"
```

## CI

`.github/workflows/panel-image.yml` runs on pull requests and pushes to `main`
that touch `panel/**` or the workflow. The pull request job reads `contents` only. Each job tags the local
image from `panel/VERSION` and runs `smoke.sh`. The checks cover these cases.

- The container runs as UID 65532 with a read-only root and no external
  network. The built client is present. The image excludes test files and the
  fixture server.
- Startup without configuration fails and identifies the missing setting.
- Temporary bindings and a test display identity allow the test to load
  the authenticated index and the assets it references. Anonymous requests
  redirect to activation and private paths return 404.
- The upstream starts offline. A protocol test server on loopback then
  sends a Home snapshot and an update. The test verifies both arrive at
  the display socket and that health recovers.
- The log check rejects test credentials and tracebacks.

## Release

Only the main push job receives package write access. After the isolated
test passes it publishes `ghcr.io/thaynes43/panel-runtime` with a tag formed
from `panel/VERSION`, a hyphen and the full commit SHA. Copy the reference
including the digest from the job summary into the private service release.
A rollback uses the prior verified digest. No credentials or household
configuration belong in the image.

If GHCR reports only `unknown blob` after ordinary layer progress, the
publisher retries the same tested tag after 10 seconds and then 20 seconds.
Other errors stop the job immediately. The release requires a successful
push with one valid digest. Run `bash panel/docker/test-push.sh` to check
these paths offline.
