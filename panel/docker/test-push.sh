#!/usr/bin/env bash
# Offline regression tests; Docker and retry delays are shell-function fakes.
# Run from any directory: bash panel/docker/test-push.sh
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export TEST_IMAGE=ghcr.io/example/panel-runtime:0.2.0-abc
export TEST_DIGEST="sha256:$(printf 'a%.0s' {1..64})"
export TEST_STALE_DIGEST="sha256:$(printf 'b%.0s' {1..64})"

docker() {
  if [[ $# != 2 || $1 != push || $2 != "$TEST_IMAGE" ]]; then
    printf 'unexpected Docker invocation\n' >&2
    return 90
  fi
  local attempt
  attempt=$(<"$TEST_CASE_DIR/attempts")
  attempt=$((attempt + 1))
  printf '%s\n' "$attempt" >"$TEST_CASE_DIR/attempts"
  # A broken retry loop must never reach a real Docker executable.
  if (( attempt > 3 )); then
    printf 'test retry limit exceeded\n' >&2
    return 91
  fi
  case "$TEST_SCENARIO" in
    success) ;;
    transient)
      if (( attempt == 1 )); then
        printf 'The push refers to repository [ghcr.io/example/panel-runtime]\nabc: Preparing\nabc: Pushed\n'
        printf 'unknown blob\n' >&2
        return 1
      fi
      ;;
    persistent)
      printf 'unknown blob\n' >&2
      return 1
      ;;
    denied)
      printf 'denied: requested access to the resource is denied\n' >&2
      return 1
      ;;
    unrelated)
      printf 'net/http: TLS handshake timeout\n' >&2
      return 1
      ;;
    embedded)
      printf 'unexpected unknown blob metadata response\n' >&2
      return 1
      ;;
    malformed)
      printf 'abc: digest: sha256:not-a-digest size: 123\n'
      return 0
      ;;
    short)
      printf 'abc: digest: sha256:%s size: 123\n' "${TEST_DIGEST:7:63}"
      return 0
      ;;
    uppercase)
      printf 'abc: digest: sha256:%s size: 123\n' "$(printf 'A%.0s' {1..64})"
      return 0
      ;;
    stale)
      printf 'abc: digest: %s size: 123\n' "$TEST_STALE_DIGEST"
      printf 'unknown blob\n' >&2
      return 1
      ;;
    mixed)
      printf 'denied: permission denied\nunknown blob\n' >&2
      return 1
      ;;
    missing)
      printf 'abc: Pushed\n'
      return 0
      ;;
    duplicate)
      printf 'abc: digest: %s size: 123\n' "$TEST_STALE_DIGEST"
      ;;
    *) printf 'unknown test scenario\n' >&2; return 92 ;;
  esac
  printf 'layer: Pushed\nabc: digest: %s size: 123\n' "$TEST_DIGEST"
}
sleep() { :; }
export -f docker sleep

fail() { printf 'FAIL: %s: %s\n' "$TEST_SCENARIO" "$1" >&2; exit 1; }

run_case() {
  export TEST_SCENARIO=$1 TEST_CASE_DIR="$work/$1"
  local expected_status=$2 expected_attempts=$3 status=0 output attempts
  mkdir -- "$TEST_CASE_DIR"
  printf '0\n' >"$TEST_CASE_DIR/attempts"
  export RUNNER_TEMP="$TEST_CASE_DIR"
  # timeout also bounds failures in the retry implementation itself.
  timeout 10 bash "$script_dir/push.sh" "$TEST_IMAGE" \
    >"$TEST_CASE_DIR/stdout" 2>"$TEST_CASE_DIR/stderr" || status=$?
  [[ $status != 124 ]] || fail 'test timed out'
  attempts=$(<"$TEST_CASE_DIR/attempts")
  [[ $attempts == "$expected_attempts" ]] || fail "expected $expected_attempts attempts, got $attempts"
  output=$(<"$TEST_CASE_DIR/stdout")
  if [[ $expected_status == success ]]; then
    (( status == 0 )) || fail "expected success, got exit $status"
    [[ $output == "$TEST_DIGEST" ]] || fail 'stdout must contain only the final digest'
  else
    (( status != 0 )) || fail 'expected failure'
    [[ -z $output ]] || fail 'failed push must not publish a digest'
  fi
  printf 'ok: %s\n' "$TEST_SCENARIO"
}

run_case success success 1
run_case transient success 2
run_case persistent failure 3
run_case denied failure 1
run_case unrelated failure 1
run_case embedded failure 1
run_case malformed failure 1
run_case short failure 1
run_case uppercase failure 1
run_case stale failure 1
run_case mixed failure 1
run_case missing failure 1
run_case duplicate failure 1
