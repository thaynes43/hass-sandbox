# Runbook: `pve04` — the Proxmox server pve04

`ProxmoxHostChecker`. One check, `Proxmox status`: what Proxmox says about the
node, read from Prometheus (`pve_up{id="node/pve04"}`) every 60 s.
`supports_repair: yes`: it cuts the power at the UniFi PDU outlet
`switch.usp_pdu_pro_pve04` for 30 s. **Auto-repair defaults ON**, 15 min
waiting time. Alert name `Pve04Offline`.

**This server holds copies of our data. The Shepherd never presses this repair
and never touches the outlet, in any state.** The checker does it by itself
when it is safe. When it does not, it has a reason, and a person must look.

The rules, the record and the safety script are described in
`appdaemon/apps/health_checks/checker_apps/proxmox_host_checker/README.md`.

## Domain facts

- A hung pve04 can still answer a ping, draw normal power and have its Ceph
  disks "up". None of that means it is healthy (25 Dec 2026, ten hours).
- While it hangs, the shared storage (`/media`, everything on `gasha01`) can
  stall. Other alerts at the same time are then symptoms of this one.
- The cluster rule `PVENodeDown` pages after 5 min, independent of this checker.
- `osd.12` (on twin-top) is down and out for good. That is normal.

## Diagnosis

Read `checkers.pve04` from `sensor.health_check_status`: `checks[0].detail` and
`repair_state`.

| `repair_state.status` | Meaning | Do |
|---|---|---|
| `pending` | waiting time runs, `auto_repair_deadline` says until when | wait |
| `in_progress` | power is off, or on again and the server is starting (15 min) | wait |
| `success` | online again | nothing |
| `idle` with `No power cycle: …` | a rule forbids it. The text names every reason | escalate with the text |
| `failed`, `… did not turn back on … Still trying` | **the server has no power** and the outlet does not answer | escalate at once |
| `failed`, `pve04 is not online 15 min after …` | the power cycle did not help. There is no second one | escalate |
| the same with `it may be off: check it` | Home Assistant never saw the outlet change. **The server may have no power** | escalate at once: somebody has to look at the outlet in the UniFi app |
| `failed`, `The outlet was switched off by hand …` | a person is working on it | escalate, change nothing |
| `idle`, `the outlet is off, switched off by hand or left off by an interrupted power cycle: check it` | **the server may have no power**: a person switched it off, or a power cycle was cut short when Home Assistant crashed | escalate at once: somebody has to decide whether it should be off |
| `idle`, `the safety automation in Home Assistant is missing or off` | no power cycle without it | escalate: it must be on |

Status `unknown` means there is no fresh data from Proxmox. Look at the exporter
(`prometheus-pve-exporter` in `observability`) and at Prometheus, whose own disk
is on the storage that pve04 is part of. Without data there is never a repair. After a repair that failed the status stays
critical, also without data.

Logs: `{namespace="home-automation", app="appdaemon"} |= "pve04"`, last 1 h.

## Remediation

None by the Shepherd. No `start_repair`, no switch, no `script.pve04_health_power_back_on`, no change to `automation.pve04_health_power_back_on_after_restart`.
`force_recheck` cannot shorten the waiting time. It can only start a repair that is
due anyway a few seconds earlier.

## Verify

`Proxmox status` ok and `repair_state.status` `success`, then `idle`.

## Escalate

Pass on: the check's detail, the repair status and detail, since when it is
offline, whether other nodes or Ceph disks are down, and the outlet's state.

- **The outlet is off and nobody did that**: switch it on in the UniFi app
  (USP PDU Pro, outlet "pve04") or in Home Assistant.
- **`No power cycle: …`**: solve that reason first. The Repair button on the
  health card skips only the waiting time, the auto-repair switch and the limits.
- **It does not come back after the power cycle**: look at the server's console.
