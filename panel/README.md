# Wall panel

Start with the [architecture decision](docs/architecture.md). It defines the
client, gateway, feature and rollout contracts for the adjustable Home MVP
(OP1097), under the Panel platform epic (OP1021) and saga OP547.

Tom approved **Everyday** on 13 December 2026 as the MVP starting layout.
Each display can reorder its own layout and reset to that default. The MVP
feature list is provisional pending OP1013 Q02. OP1022
delivers the decision record. OP1023 supplies the workspace and CI skeleton
that precede platform implementation.

The static fixture trial proceeds through OP1106, approved LAN hosting
(OP1108) and the approved second-display trial (OP1110). The authenticated
deployment and pilot follow their own approvals under OP1029 and OP1076.

## Local CI checks

Run each block from the repository root. Use the Node and Python releases
specified in `client/.node-version` and `gateway/.python-version`. The Node
release includes npm. Use uv `0.13.6` for the gateway.

```sh
cd panel/client
npm ci --no-audit --no-fund
npm run lint
npm run check
npm test
npm run build
npm run check:bundle
```

```sh
cd panel/gateway
uv sync --locked
uv run --locked ruff check .
uv run --locked mypy panel_gateway tests
uv run --locked pytest
```

The client builds an empty Svelte entry point for Chromium 134. The gzip
check counts the entire build output against the provisional limits. OP1027
owns first-load measurement and device-specific budget checks. The gateway
smoke tests use an in-process FastAPI client. The Dockerfile is a placeholder
for the OP1029 image.
