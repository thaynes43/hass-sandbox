# Panel runtime image

`Dockerfile` builds the connected Panel runtime (`panel/runtime/serve.py` with
the gateway) and the built Svelte client into one image. Part A of OP1029: CI
builds and smoke-tests it; nothing pushes or publishes it yet.

## Build

Build from the repository root. BuildKit applies the Dockerfile-specific
allowlist `Dockerfile.dockerignore`, so the context holds only the client
sources, the gateway lockfile and runtime modules, and `panel/VERSION`.

```sh
docker build -f panel/docker/Dockerfile -t panel-runtime:"$(cat panel/VERSION)" .
```

Stages, all pinned by version and digest:

- `node:24.22.2-bookworm-slim` (matches `panel/client/.node-version`) runs
  `npm ci` and `vite build`.
- `ghcr.io/astral-sh/uv:0.13.6` (matches Panel CI) installs the production
  dependencies from `panel/gateway/uv.lock` and the ASGI server pinned in
  `panel/runtime/requirements.txt` into a virtual environment.
- `python:3.12.13-slim-bookworm` is the final image: the environment, the
  runtime gateway modules, `serve.py` and the built client at `/app/dist`.

The final image runs as UID/GID 65532, with bytecode compiled at build time and
`/app` not writable, so it runs with a read-only root filesystem. It carries
the system zone database and defaults `TZ` to `UTC`. It starts one uvicorn
worker on port 8000 with access logging off. It holds no tests, fixtures,
fixture server, bindings, configuration or credentials.

## Run

The image sets only `PANEL_DIST_DIR=/app/dist`. Supply every other setting from
`panel/runtime/README.md` at run time: `PANEL_ORIGIN`, `PANEL_HA_URL`,
`PANEL_HA_TOKEN`, `PANEL_BINDINGS_FILE` and `PANEL_DISPLAYS_FILE`. Mount the two
files read-only outside `/app/dist`. If any is missing or invalid the factory
raises and the container exits non-zero.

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
that touch `panel/**` or the workflow. It reads `contents` only, tags the local
image from `panel/VERSION` and runs `smoke.sh`, which:

- checks the image runs as 65532 and carries the client but no test or
  fixture content;
- runs it with no settings and requires a non-zero exit naming the missing one;
- runs it with `--network none`, a read-only root and synthetic bindings,
  display digest and HA token from a temporary directory, with HA pointed at a
  closed loopback port, then requires `/healthz` to report the upstream
  unavailable, `/version.json` to carry the `panel/VERSION` release, `/` to
  redirect to `/activate`, a built asset to load and private paths to 404;
- fails if either synthetic credential or a traceback appears in the log.

## Boundaries

No registry push, login or secret; no browser; no Home Assistant, device or LAN
contact. Publishing, the haynes-ops app, the LAN address and the display and HA
identities are OP1029 part B, held until Tom approves deployment.
