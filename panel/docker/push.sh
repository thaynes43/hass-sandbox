#!/usr/bin/env bash
# Push the same local image on every attempt. Only the digest goes to stdout.
set -euo pipefail

target=${1:?usage: push.sh TAGGED_IMAGE}
log=$(mktemp "${RUNNER_TEMP:?}/panel-push.XXXXXXXX")
trap 'rm -f -- "$log"' EXIT

for attempt in 1 2 3; do
  if docker push "$target" >"$log" 2>&1; then
    cat "$log" >&2
    digest=$(sed -nE 's/^.*digest: (sha256:[0-9a-f]{64}) .*$/\1/p' "$log")
    [[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || {
      echo 'Expected one image digest from docker push' >&2
      exit 1
    }
    echo "$digest"
    exit 0
  fi

  cat "$log" >&2
  # GHCR sometimes loses a layer during upload. Only tolerate that exact
  # failure after normal progress lines. Never retry a refusal or a mixed error.
  if (( attempt == 3 )) || [[ $(tail -n 1 "$log") != 'unknown blob' ]] ||
    grep -Evq '^(The push refers to repository \[.*\]|[a-f0-9]+: (Preparing|Waiting|Layer already exists|Pushed)|unknown blob)$' "$log"; then
    exit 1
  fi
  echo "Registry reported unknown blob. Retrying the tested image ($((attempt + 1))/3)." >&2
  sleep "$((attempt * 10))"
done
