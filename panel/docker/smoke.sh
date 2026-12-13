#!/usr/bin/env bash
# Isolated smoke test for the Panel runtime image. Runs the image with no
# network (loopback only), a read-only root filesystem and synthetic inputs
# created in a temporary directory. It never contacts Home Assistant or a
# device and never pushes the image.
#   usage: panel/docker/smoke.sh IMAGE
set -euo pipefail

image=${1:?usage: smoke.sh IMAGE}
release=$(<"$(dirname "$0")/../VERSION")
name="panel-smoke-$$"
work=$(mktemp -d)
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT

isolated=(--network none --read-only --cap-drop ALL --security-opt no-new-privileges)

echo "== image contents"
docker run -i --rm "${isolated[@]}" --entrypoint python "$image" - <<'PY'
import os, pathlib
assert os.getuid() == 65532 and os.getgid() == 65532, "image must run as 65532:65532"
app = pathlib.Path("/app")
names = {p.name for p in app.rglob("*")}
for banned in ("fixture.py", "server.py", "tests", "fixtures", "mockups", "node_modules"):
    assert banned not in names, f"unexpected {banned} in image"
assert (app / "dist/index.html").is_file() and (app / "dist/version.json").is_file()
print("ok: nonroot, client dist present, no test or fixture content")
PY

echo "== negative: no private runtime inputs"
if docker run --rm "${isolated[@]}" "$image" >"$work/missing.log" 2>&1; then
  echo "::error::runtime started without configuration"; exit 1
fi
grep -q 'PANEL_ORIGIN is required' "$work/missing.log"
echo "ok: exits non-zero and names the missing setting"

echo "== positive: synthetic inputs, loopback only"
inputs="$work/inputs"
mkdir "$inputs"
token=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
ha_token=$(python3 -c 'import secrets; print("smoke-" + secrets.token_hex(16))')
TOKEN="$token" python3 - "$inputs" <<'PY'
import hashlib, json, os, pathlib, sys
out = pathlib.Path(sys.argv[1])
views = ["home"] + [f"rooms/{r}" for r in (
    "shed", "front-yard", "back-yard", "driveway-garage", "entrance", "kitchen-dining",
    "living-room", "study-foyer", "primary", "cloffice", "kids-bedrooms", "bed-bath-beyond")]
bindings = {"version": 1, "views": {v: [{
    "id": f"item_{i:03}", "entity": "sensor.synthetic_temperature", "label": "Temperature",
    "group": "weather" if v == "home" else "sensors", "attributes": ["unit_of_measurement"],
}] for i, v in enumerate(views)}}
(out / "bindings.json").write_text(json.dumps(bindings))
digest = hashlib.sha256(os.environ["TOKEN"].encode()).hexdigest()
(out / "displays.json").write_text(json.dumps({digest: "smoke-display"}))
PY
chmod 755 "$inputs"; chmod 644 "$inputs"/*.json

docker run -d --name "$name" "${isolated[@]}" \
  -v "$inputs:/run/panel:ro" \
  -e PANEL_ORIGIN=https://panel.smoke.test \
  -e PANEL_HA_URL=ws://127.0.0.1:9/api/websocket \
  -e PANEL_HA_TOKEN="$ha_token" \
  -e PANEL_BINDINGS_FILE=/run/panel/bindings.json \
  -e PANEL_DISPLAYS_FILE=/run/panel/displays.json \
  "$image" >/dev/null

docker exec -i -e RELEASE="$release" "$name" python - <<'PY'
import http.client, json, os, re, time

def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=3)
    conn.request("GET", path)
    resp = conn.getresponse()
    return resp.status, resp.getheader("Location"), resp.read()

deadline = time.monotonic() + 30
while True:
    try:
        status, _, body = get("/healthz")
        break
    except OSError:
        if time.monotonic() > deadline:
            raise SystemExit("runtime did not listen within 30 s")
        time.sleep(0.5)
# No Home Assistant is reachable, so the runtime must report itself degraded.
assert status == 503 and json.loads(body)["upstream"] == "unavailable", (status, body)

status, _, body = get("/version.json")
version = json.loads(body)["version"]
assert status == 200 and version.startswith(os.environ["RELEASE"] + "+"), (status, version)

status, location, _ = get("/")
assert status == 303 and location == "/activate", (status, location)
status, _, body = get("/activate")
assert status == 200 and b"Activate panel" in body, status

# The built index is served only to an activated display; check the bundle directly.
assets = [n for n in os.listdir("/app/dist/assets") if n.endswith(".js")]
assert assets, "no built JavaScript"
status, _, _ = get(f"/assets/{assets[0]}")
assert status == 200, status
for private in ("/bindings.json", "/displays.json", "/index.html"):
    assert get(private)[0] == 404, private
print(f"ok: serves built client {version}, degraded without HA, private inputs not served")
PY

docker logs "$name" >"$work/run.log" 2>&1
if grep -qF "$ha_token" "$work/run.log" || grep -qF "$token" "$work/run.log"; then
  echo "::error::a credential appeared in the runtime log"; exit 1
fi
if grep -q 'Traceback' "$work/run.log"; then
  cat "$work/run.log"; exit 1
fi
echo "ok: no credential or traceback in the log"
