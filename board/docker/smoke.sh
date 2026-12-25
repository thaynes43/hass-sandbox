#!/usr/bin/env bash
# The image as it will run: no network, nothing to write but its own folder, no rights. usage: smoke.sh IMAGE
set -euo pipefail

image=${1:?usage: smoke.sh IMAGE}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
name="boardkeeper-smoke-$$"
data=$(mktemp -d)
chmod 0777 "$data"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
export BOARD_TOKEN="made-up-board-token-$$" HA_TOKEN="made-up-home-token-$$"

start() {
  docker run -d --name "$name" --network none --read-only --cap-drop ALL --security-opt no-new-privileges --memory 128m \
    -v "$here/../example.toml:/run/board/plan.toml:ro" -v "$data:/data" \
    -e BOARD_PLAN=/run/board/plan.toml -e BOARD_FILE=/data/board.db -e BOARD_TOKEN -e HA_TOKEN "$image" >/dev/null
}

ask() {
  docker exec -i "$name" python - "$1" <<'PY'
import http.client, json, os, sys, time

def ask(path, token=os.environ["BOARD_TOKEN"], **told):
    line = http.client.HTTPConnection("127.0.0.1", 8000, timeout=5)
    line.request("POST" if told else "GET", path, json.dumps(told) if told else None, {"Authorization": f"Bearer {token}"} if token else {})
    answer = line.getresponse()
    return answer.status, json.loads(answer.read())

# Nobody answers in here, so it says so, and the board goes on all the same.
NOBODY = {"read weather", "read family", "old"}
end = time.monotonic() + 60
while True:
    try:
        told = ask("/v1/board")[1]
        if NOBODY <= told["faults"].keys() and ask("/v1/history?day=" + told["now"][:10])[1]["hung"]:
            break
    except OSError:
        pass
    if time.monotonic() > end:
        raise SystemExit("it is not there after a minute")
    time.sleep(0.5)

assert ask("/healthz", None) == (200, {"alive": True})
assert ask("/v1/board", None)[0] == 401
assert "store" not in told["faults"], told["faults"]
if sys.argv[1] == "first":
    assert ask("/v1/shelf/put", key="a", words="Be kind", was=None)[0] == 200
    told = ask("/v1/quiet", was=told["quiet"], **{"is": None})[1]  # or at night nobody would see here that it can draw
assert told["awake"] and told["shown"], "nothing is on the board"
assert [thing["title"] for thing in ask("/v1/shelf")[1]["things"]] == ["Be kind"], "it has forgotten something"
assert os.getuid() == 65532
for place in ("/app/boardkeeper/x", "/x"):
    try:
        open(place, "w")
    except OSError:
        continue
    raise SystemExit(f"{place} can be written")
print("ok:", told["why"])
PY
}

start
ask first
docker stop -t 20 "$name" >/dev/null
[[ $(docker inspect -f '{{.State.ExitCode}}' "$name") == 0 ]] || { echo "::error::it does not stop in order"; exit 1; }
docker logs "$name" >"$data/log" 2>&1
docker rm "$name" >/dev/null
start # and it knows what it knew
ask again
docker logs "$name" >>"$data/log" 2>&1
if grep -qF -e "$BOARD_TOKEN" -e "$HA_TOKEN" -e Traceback "$data/log"; then
  echo "::error::a token or an error in the log"
  exit 1
fi
echo "ok: $(docker image inspect "$image" --format '{{.Size}}') bytes"
