# Offline room control checks

The CI fixture job runs this after installing the existing gateway, client and
Chromium test dependencies. To run it from the repository root with those
dependencies installed, use the following command.

```sh
NODE_PATH="$PWD/panel/tools/node_modules" timeout 45 nice -n 19 node panel/runtime/tests/controls/check.cjs
```

Vite builds a separate test entry in memory. Chromium starts offline and
receives the compiled script and styles directly. Requests and WebSockets
fail the test. Room, access, shade and transport taps use the client session, a frame
queue, standard input and output, the gateway ASGI driver and the test HA
transport. Each control policy declares its own synthetic targets. There is no live
endpoint. No test file is copied into the runtime image.

The shade check sends a tap while the display still shows a stationary group.
The peer observes the group moving before it processes that tap. The gateway
must refuse the scene and leave the service call count unchanged. A reported
scene timestamp alone cannot prove the shades moved.

Kitchen timer taps use the client session and a separate synthetic Python
peer over standard input and output. This peer simulates observations and
relay receipts without the ASGI gateway or HA transport. Chromium checks
rendered transitions. Unit tests cover timer expiry, pause restoration and
failure handling. The peer assumes a trusted run identifier for each timer.

Thermostat taps use a second isolated Python peer. It checks the selected
zone, mode and temperature payloads and simulates observations independently
of the receipt. The test uses the request ID as a unique trusted correlation
ID. A matching temperature from a different source leaves the request pending.
The limits and whole degrees in the test belong to the synthetic devices.
The connected gateway has no thermostat command or payload binding.

Power commands stay pending until a matching state update. A service receipt
alone leaves the scene pending. The simulated clock advances past its deadline
and the button shows a fault. An undeclared action must be rejected without
another call. The connected runtime retains its empty action policy.

This checks command handling in software. Physical feedback timing, scene
effects and permission for live control require separate evidence.

The volume test mounts the same speaker selector with volume grants only.
The peer passes client frames to the ASGI gateway. The in-memory HA
transport records the speaker and normalized payload and provides separate
attribute updates. An acknowledgement alone cannot move the displayed
level. The browser checks independent speakers, a held gesture, timeout,
both ends of the scale and recovery without a retry. The five-point step and exact
integer feedback describe the synthetic players. Real speaker rounding and
context propagation require separate checks. The live service remains read-only.
