# Offline room control checks

The CI fixture job runs this after installing the existing gateway, client and
Chromium test dependencies. To run it from the repository root with those
dependencies installed, use the following command.

```sh
NODE_PATH="$PWD/panel/tools/node_modules" timeout 45 nice -n 19 node panel/runtime/tests/controls/check.cjs
```

Vite builds a separate test entry in memory. Chromium starts offline and
receives the compiled script and styles directly. Requests and WebSockets
fail the test. Each non-timer tap goes through the client session, an in-memory frame
queue, standard input and output, the gateway ASGI driver and the test HA
transport. The control policy knows four synthetic targets. It has no live
endpoint. No test file is copied into the runtime image.

Kitchen timer taps use the client session and a separate synthetic Python
peer over standard input and output. This peer simulates observations and
relay receipts without the ASGI gateway or HA transport. Chromium checks
rendered transitions. Unit tests cover timer expiry, pause restoration and
failure handling. The peer assumes a trusted run identifier for each timer.

Power commands stay pending until a matching state update. A service receipt
alone leaves the scene pending. The simulated clock advances past its deadline
and the button shows a fault. An undeclared action must be rejected without
another call. The connected runtime retains its empty action policy.

This checks command handling in software. Physical feedback timing, scene
effects and permission for live control require separate evidence.
