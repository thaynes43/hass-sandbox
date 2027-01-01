# Runbook: `zwave` — Z-Wave Network Protocol Checker

Monitors the Z-Wave stack. Checks: `Integration Status`
(`sensor.800_series_long_range_gpio_module_status`, healthy = `ready`),
`Radio Ping` (`tubeszb-zwave01.haynesnetwork`), and `Web UI`
(`https://zwave.haynesops.com`). `check_interval_s: 180`.
`supports_repair: yes` — auto-repair defaults **on**: an ESPHome **software**
restart of the TubesZB board, and beside it pings of a range extender while the
controller reads `jammed`. Root dependency (`zwave_batteries` depends on it).

> 🚫 **HARD STOP — never power-cycle this board.** Not through UniFi PoE port
> cycling, not through any switch or plug, not "just once". The previous
> TubesZB dongle was destroyed by repeated PoE restarts. The **only**
> sanctioned restart is `button.restart_the_esp32_device_2` (the ESPHome
> software restart), and you should reach it through `start_repair` rather
> than pressing it directly, so the rate limits and recovery verification
> apply.

## First question: does it say `jammed`?

Read `Integration Status`. The words `Controller is jammed since …` (before
v1.37.0: `got 'jammed'`) mean a different fault from the rest of this page, and
the board is not the cause:

- **What happens.** After a short radio jam the driver (zwave-js 15.34.2) can
  wait for itself: the message it wants to repeat sits in a queue that sends
  nothing while the controller counts as jammed, and it counts as jammed until
  something was sent. Devices still report, no command goes out. A restart of
  the ESP32 does not change that: the driver keeps its queue and its status.
- **What ends it.** Any ordinary message. The checker pings a range extender
  after 60 s, up to three of them 30 s apart. This is not a restart and costs no
  budget. On 2026-12-29 a ping ended a 15-minute jam within 60 ms. Only `ready`
  is a recovery. An accepted press, `unknown`, `unavailable` or `unresponsive`
  is not.
- **What you do.** Wait for the pings. When the outage began with the jam, they
  are over 150 s after that, before the checker restarts anything and before any
  page. They delay neither. When auto-repair is switched on again during a jam, a
  ping can go out seconds before the restart. Do not send `start_repair`: it
  restarts the board, which does not end a jam and costs one of three restarts.
  If the detail says `Auto-repair is off, so no ping goes out`, escalate with the
  button it names.
- **All pings without success** (`Pinged without success: …`): the ladder below
  applies. Say in the escalation which nodes were pinged. A person can still
  look for a device that sends without a pause in the driver log (haynes-ops
  `.agents/runbooks/zwave-jammed-controller.md`).
- **`limit of 6 pings an hour`**: the controller leaves `jammed` and jams again,
  over and over. Something disturbs the radio. Escalate with that sentence.

## Why this checker pages at all

Z-Wave reaches its radio over TCP (`zwave-js-ui` →
`tcp://tubeszb-zwave01:6638`), and that ESP32 stream server accepts one client
and never notices when it dies. The signature outage is therefore a **partial**
failure: `Integration Status` red while `Radio Ping` and `Web UI` stay green.
Normally `apply_cross_check` downgrades that to `warning` — which is why the
2026-09-09 outage ran 4h20m silently. The checker forces `critical` itself in
exactly two cases, and both mean auto-repair is done and a human is needed:

- **the 24h restart budget is spent** — `repair_attempts_24h >= repair_max_per_24h`
  (3). Detail reads `auto-repair cap reached (…), manual action needed`.
- **the radio is unreachable** — `Radio Ping` red too. Detail reads
  `radio unreachable, board is offline — manual action needed`. A software
  restart cannot reach an offline board, so the checker deliberately does not
  attempt one.

So if you are looking at a `zwave` critical, auto-repair has **already given
up** or was never applicable. Do not expect to fix it with another restart.

## Symptoms

> If the alert is `alertname=HealthCheckerNotRegistered`, stop here. The
> Z-Wave *checker app* never started (this is the 2026-10-03 failure, a
> start-up exception), and nothing on this page applies. Follow precondition 0
> in [README.md](README.md#universal-preconditions-check-before-any-remediation).

- Alert `checker=zwave`, severity critical.
- Every Z-Wave entity in HA reads `unavailable` — locks, Z-Wave motion
  sensors, and the door/motion automations that depend on them do nothing.
- `zwave-js-ui` logs `Failed to open the serial port` on a ~26s loop.

## Diagnosis

0. `Integration Status` says `jammed` → the section above, not this one.
1. Read `checkers.zwave.checks[]`:
   - `Integration Status` red, `Radio Ping` **green** → the stale-client wedge.
     The board is alive and holding a dead TCP session.
   - `Radio Ping` red as well → the board is off the network. This is a
     power/Wi-Fi/switch-port problem, not a serial one. **Unless** its detail
     reads `cannot resolve tubeszb-zwave01.haynesnetwork` (since v1.24.0; it
     used to say `timeout`): then the name did not resolve and the board may be
     fine — check DNS first (do the other `*.haynesnetwork` pings, e.g. zigbee's,
     fail the same way?), ping the board's reserved IP 192.168.50.65 directly,
     and do not treat it as an offline board.
2. Read `checkers.zwave.repair_state`: `repair_attempts_24h` vs
   `repair_max_per_24h` tells you whether the budget is spent, and
   `last_repair_attempt` when it was last tried. `status: failed` with a
   `Cap reached:` detail means auto-repair has stopped.
3. `binary_sensor.tubeszb_zw_serial_connected_2` — `on` while the integration
   is down is the stale-client fingerprint. After several failed restarts it
   may read `off`; that does **not** mean the outage got smaller.
4. Loki: `{namespace="home-automation", app="appdaemon"} |= "Z-Wave"` last 1h
   for the repair ladder, and
   `{namespace="home-automation", app="zwave"}` for the serial-port errors.

## Remediation ladder

1. `record_note` — start the audit trail:
   `{"checker_id":"zwave","note":"triage start: <which check failed>","source":"shepherd"}`.
2. `force_recheck` (payload `{}`) — confirm the fault is still live. Note the
   global caveat in the README: this evaluates auto-repair on **every**
   checker, not just this one.
3. **If `Radio Ping` is red → stop and page a human.** The board is off the
   network; nothing in the sanctioned action set can help. Do not attempt a
   restart, do not touch the PoE port. A human needs to look at the physical
   device or its switch port.
4. **If the budget is spent (`repair_attempts_24h >= 3`) → stop and page a
   human.** Three software restarts have already failed. A fourth is refused
   by the rate limits, and forcing one is exactly the repeated-restart pattern
   that killed the previous board. Escalate.
5. Only if the budget is **not** spent and `repair_state.status` is `idle`
   (which usually means auto-repair was switched off, since it defaults on):
   `start_repair` `{"checker_id":"zwave"}`. This presses the ESPHome software
   restart and polls `Integration Status` for recovery for up to
   `repair_recovery_wait_s` (300s of wall clock). It skips the dwell but **not** the rate
   limits — a refusal will come back as `Cap reached` / `Rate limited`.
6. If `repair_state.status` is `pending` or `in_progress`, **wait** — do not
   stack a manual repair on top. Recovery is normally ~17s after the press.

## What "fixed" looks like

`Integration Status` back to `ready` and Z-Wave entities available again. A
successful repair reports `repair_state.status: success` for one cycle before
returning to `idle`. Note that restarting the `zwave` **pod** does not fix the
stale-client wedge — our side of the old socket sits in `FIN_WAIT2` and the
board never acks the close — so a rollout restart is not a remediation step
here.

## Verify

- After `start_repair`, allow up to `repair_recovery_wait_s` (300s, wall clock) plus one
  `check_interval_s` (180s) ≈ **8 min** budget. A working restart normally
  recovers in well under a minute — the board reboots, the stale client drops,
  and the waiting `zwave-js-ui` reconnect succeeds (~17s, measured 2026-09-09).
- Recovery = `Integration Status` back to `ready`, Z-Wave entities available,
  and `repair_state.status == success` for one cycle before it returns to
  `idle`. The bridge posts `[RESOLVED]` automatically.
- Confirm the budget you spent: `repair_attempts_24h` should have gone up by
  exactly one. If it did not, the restart was refused by a rate limit and the
  detail says so — do not read that as a repair.

## Escalate

If not recovered within budget, or `repair_state.status == failed`, let the
page through and `record_note` a summary:

- which checks are red, and specifically whether `Radio Ping` is up (board
  alive, serial wedged) or down (board off the network — a different problem);
- `repair_attempts_24h` / `repair_max_per_24h`, so the human knows how much
  budget is left and that no further automatic restart is coming;
- that the sanctioned software restart was attempted and its outcome.

State plainly in the note that **the board must not be power-cycled** to
recover this, and that restarting the `zwave` pod does not clear the wedge.
The human fix, if the software restart truly will not take, is to look at the
board physically. Attach the Alertmanager link and the Loki queries above.
