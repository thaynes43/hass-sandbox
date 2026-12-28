# Proxmox Host Checker

Watches one server of the Proxmox cluster and, when Proxmox says it is gone, takes its power away for half a minute.

A server can hang so that it still answers a ping and draws power, but has left the cluster. Everybody who waits for its disks then waits for ever. On 25 December 2026 `pve04` did that for ten hours and stalled the shared storage; switching its outlet off and on fixed it in two minutes. This checker does the same after 15 minutes, by strict rules. The only instance is `pve04`.

**Maintenance on the server? Switch auto-repair off first** (`input_boolean.pve04_health_auto_repair`, or the box on the health card). When you switch it on again, the waiting time begins again, so a server that is still booting keeps its power.

## What it looks at

One check, `Proxmox status`, from the metric `pve_up` that Prometheus collects once a minute.

| Status | When |
|--------|------|
| ok | Proxmox says online |
| critical | Proxmox says offline. The detail says for how long, and what happens next or why nothing does. After a repair that failed it stays critical until Proxmox says online, also without data |
| unknown | No data, data older than 150 seconds, the server is missing from the answer, Prometheus does not answer |

Ping, power draw and the state of the Ceph disks are deliberately not signals: they all looked fine during the ten hours.

## When the power is cut

All of this must be true, and it is read again right before the cut, from Prometheus and from Home Assistant directly:

1. Proxmox has said "offline" without a break for the whole waiting time (15 minutes, adjustable from 10 to 120). A hole of more than 150 seconds in the data starts it again.
2. Every other server of the cluster is online. One without fresh data counts as not online.
3. Ceph does not report an error, and no disk is down on another server, except disks that Ceph has already taken out.
4. The outlet is on. If it is off, it stays off: a person may have done that. It may also be left off by a power cycle whose record Home Assistant lost (see "What is left"), so the check says `the outlet is off, switched off by hand or left off by an interrupted power cycle: check it`.
5. Auto-repair is on.
6. This outage has had no attempt yet, the last one was at least 6 hours ago, and there were fewer than 2 in the last 24 hours.
7. The record of earlier attempts can be read and written.
8. The safety automation in Home Assistant is there and on (see "How the power comes back"). A deleted one is made again.

If one is not true, the check says so (`No power cycle: twin-top is offline too`), and the page goes out without waiting for a repair.

The waiting time counts from the last thing that happened: the outage, somebody switching the outlet or auto-repair on, or Cancel. In the other checkers it counts from the outage alone. A restart of Home Assistant begins it again too, because Home Assistant forgets when things last changed.

**The Repair button.** A person's press skips the waiting time, the limits of rule 6 (one attempt per outage, 6 hours between two, 2 in 24 hours) and the auto-repair switch (rule 5), but none of the safety conditions: Proxmox must say offline for at least two readings, and rules 2, 3, 4, 7 and 8 bind the press as they bind the automatic repair. That is decided (28 December 2026). It does nothing while Proxmox says online. A refused press shows as `failed` with the reason until the next check.

## How the power comes back

The outlet must never stay off. In this order:

1. Write the attempt into the record (`armed`) and read it back. If that fails, nothing is switched.
2. Start the safety script in Home Assistant and see that it runs. If AppDaemon dies, the script switches the outlet on after 5 minutes, at least 5 times and until it reports on. An error of UniFi or a missing outlet does not end it. This matters because a new AppDaemon pod needs the shared storage to start, and that may be exactly what hangs, or AppDaemon may freeze while it waits for that storage.
   A restart of Home Assistant ends a running script. So when Home Assistant has started, the safety automation starts the script again, if the record says `armed`, `cut` or `unseen` and has said so for less than 30 minutes. It waits until Home Assistant has brought the record back. Later than 30 minutes an outlet that is off may be a person's, and it stays off.
3. Look at all the rules once more.
4. Write "the off goes out now" into the record (`cut`) and read it back. Only then comes the off, so a run that is stopped before this point has switched nothing, and the next run knows it.
5. Off, 30 seconds, on, and confirm it with `shared/switch_power_cycle.py`.
6. If the outlet does not report on: the repair is `failed` at once, so the page goes out, and the checker keeps trying. Each try goes to Home Assistant directly and, if that fails, over AppDaemon's own connection. When Home Assistant has lost the outlet, the checker reloads its integration, at most 3 times and 10 minutes apart. It also starts the safety script again if a restart of Home Assistant has ended it.
7. An "on" only counts if the outlet has changed since the cut. If Home Assistant still shows the "on" from before, it may have missed everything. Then the checker switches on again every minute while the server has time to start, and the safety script stays. If the outlet turns out to be off, that is still our own "off".
8. For 3 more minutes an outlet that goes off is switched on again: that was our own "off", done late. After that an "off" is a person.

The safety script is stopped only when the record has been read and the outlet was seen on.

When AppDaemon starts and the record says `cut` (a cycle is running), it switches the outlet on before anything else. When AppDaemon is stopped in the middle of a cycle, it switches the outlet on before it goes. An app that is being stopped does not begin to cut.

When AppDaemon starts and the record says `armed`, the last run was stopped (AppDaemon cancels an app's tasks after `terminate()`) or died after it wrote its attempt down and before its off. If the outlet reads on, that attempt does not count, and the outage starts over by the normal rules. If the outlet reads anything else, it is not sure what happened: it switches the outlet on, and the attempt counts.

What is left:

- If AppDaemon **and** Home Assistant both go within the one or two minutes of a cycle, and Home Assistant crashes, it comes back with the record as it last saved it (every 15 minutes and when it stops properly), which can be from before the cut. Then the outlet stays off, because nothing tells this off from a person's. The check is critical, the page goes out at once and says `the outlet is off, switched off by hand or left off by an interrupted power cycle: check it`. A second sign that we cut it was looked for and not found at no cost: AppDaemon has no storage of its own that survives a new pod (`/conf` is an `emptyDir`), and a file on the node would end "no file at all", which is what keeps this working while the storage hangs. `/media` is that storage.
- If AppDaemon is stopped in the moment between writing `cut` and sending the off (one answer of Home Assistant), the next run cannot tell whether the off went out. It switches the outlet on, and the attempt counts.
- If Home Assistant restarts within 30 minutes of a cycle while AppDaemon is away, it switches on an outlet that the record says may be off because of us, also when a person switched it off in that time. Without AppDaemon nothing can tell the two apart.
- If Home Assistant shows "on" for the whole 15 minutes without ever seeing a change, nobody can tell whether the outlet is on. The repair is then `failed`, and the page says `it may be off: check it`.
- If Home Assistant shows "on" for an outlet that a person has switched off, the checker cannot know that. Switch auto-repair off before you work on the server.

After that the server has 15 minutes to be online in Proxmox. If it is not, the repair is `failed`, the outlet stays on, and there is no second attempt in this outage. From then on the checker does not switch the outlet any more.

## The record

`input_text.pve04_health_repair_record` holds the times of the last attempts, where the current outage stands and the last Cancel, as one line of JSON (`repair_record.py`).

It lives in Home Assistant because that survives a restart of the AppDaemon pod, and because Home Assistant keeps its own data on the storage inside the Kubernetes cluster, not on the storage that `pve04` is part of. Nothing is written to `/media` or to any other file. While AppDaemon runs, its own copy counts, and it writes the record again if Home Assistant has lost it. So changing the helper by hand has no effect; use the Repair button.

Where the outage stands: `armed` (the attempt is written down, nothing switched yet), `cut` (the outlet may be off), `unseen`, `wait`, `failed`, or nothing. A record that cannot be read blocks the automatic repair. When the server is online again, a new record begins as if two attempts had just been made, so the automatic repair pauses for 24 hours.

## Alerts

The alert is named `Pve04Offline`. It waits while a repair is planned or running, for 30 minutes at most (the controller's `alert_repair_hold_cap_s`), and goes out at once when the repair is refused or has failed. The cluster also has its own rule, `PVENodeDown`, which pages after 5 minutes whatever this checker does.

A full repair with the default times takes about 32 minutes from the outage to "failed", so the page can come about two minutes before the final verdict.

## Self-provisioned entities

| Entity | Purpose |
|--------|---------|
| `input_boolean.<checker_id>_health_auto_repair` | Auto-repair, and the maintenance pause. On by default |
| `input_number.<checker_id>_health_auto_repair_delay` | Waiting time in minutes, 10 to 120 in steps of 5, default 15 |
| `input_text.<checker_id>_health_repair_record` | The record |
| `script.<checker_id>_health_power_back_on` | The safety script. Never start it by hand |
| `automation.<checker_id>_health_power_back_on_after_restart` | The safety automation: starts the script again when Home Assistant has started during a power cycle. Never change or disable it; switched off, it holds every repair |

The script and the automation are only created, never changed. If `repair_switch` changes, delete both; the checker makes them again.

## Configuration

```yaml
pve04_health_checker:
  module: health_checks.checker_apps.proxmox_host_checker.proxmox_host_checker
  class: ProxmoxHostChecker
  ha_url_env: HA_URL
  ha_token_env: TOKEN                       # an admin token, for the script and the reload
  prometheus_url_env: PROMETHEUS_HEALTH_URL
  checker_id: pve04
  checker_name: pve04 Server
  node: pve04                               # required
  other_nodes: [twin-top, ...]              # required: every other node of the cluster
  ceph_cluster: external-pve-ceph           # required: label storage_cluster of the metrics
  ceph_osds_on_node: [osd.6, osd.7]         # required: the disks in this server
  repair_switch: switch.usp_pdu_pro_pve04   # required
  repair_off_duration_s: 30                 # default
  repair_recovery_wait_s: 900               # default
  repair_min_interval_s: 21600              # default
  repair_max_per_24h: 2                     # default
  check_interval_s: 60                      # default
  auto_repair_enabled_default: true         # default
  auto_repair_delay_min_default: 15         # default
  alerting:
    alertname: Pve04Offline
```

If a required key is missing there is no repair at all, not even by hand. **When a disk moves to another server, change `ceph_osds_on_node`.**

## Manual setup

- `PROMETHEUS_HEALTH_URL` in the environment of the AppDaemon pod (haynes-ops).
- The new `health-check-detail-card.js` for the maintenance hint on the card, with `?v=N` raised. The checker works without it.
- The wall panel shows a checker only when its gateway knows it (`panel/gateway/panel_gateway/checker_rows.py`, and `health_actions.py` for the button).

## Files

| File | What is in it |
|------|---------------|
| `rules.py` | When the power may be cut. Pure functions over the samples |
| `repair_record.py` | The record and its text form |
| `proxmox_host_checker.py` | The app: reading, deciding, the power cycle |

## Dependencies

- `providers/prometheus`: the samples
- `providers/secrets`: `error_text()`, so that no error puts the token or an address into the log or the check
- `providers/ha_provisioner`: `HaDirectClient` for fresh states and calls, `HAProvisioner` for the helpers, the script and the automation, `HaAdminClient` for the reload
- `shared/auto_repair_config`, `shared/switch_power_cycle`
- The `health_check_controller`, over events only. No other app depends on this one.

Tests: `tests/test_proxmox_host_checker.py` plays outages in a simulated house and lets AppDaemon or Home Assistant fail at every single step of a power cycle. At every step it also stops AppDaemon properly (`terminate()`, then the app's tasks are cancelled, as AppDaemon 4.5 does it) and restarts or crashes Home Assistant (helpers as it last saved them, every `last_changed` new, entities unavailable for a while, its start automations run). **Never test this repair on the real outlet.**
