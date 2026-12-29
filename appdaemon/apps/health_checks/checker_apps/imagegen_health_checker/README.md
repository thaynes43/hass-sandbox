# ImageGen Health Checker

Page-only watchdog for the ComfyUI image-generation service. ComfyUI going down — or its queue freezing mid-job — is the canonical symptom of the GPU falling off the PCI bus on the Proxmox host, a failure only a **host reboot** fixes. There is nothing safe to automate, so this checker has no repair support: it detects, escalates, and pages.

## Checks

Both checks come from a single lightweight poll of ComfyUI's `GET /prompt` endpoint (`exec_info.queue_remaining`) via `ComfyUIStatusClient`:

| Check | Method | Healthy When |
|-------|--------|-------------|
| API Reachable | HTTP GET `{comfyui_url}/prompt` | Endpoint responds with a valid payload |
| Queue Progress | Track `queue_remaining` across polls | Queue empty, or a job completed (counter decreased) within `queue_stuck_after_s` |

### API Reachable

- **ok** — endpoint responding (detail includes current `queue_remaining`)
- **warning** — unreachable, but for less than `unreachable_after_s` (default 15m); brief restarts and pod reschedules don't page
- **critical** — unreachable beyond the threshold — likely GPU/host failure; needs human attention

While the endpoint is unreachable, Queue Progress reports **unknown** (no data to judge).

### Queue Progress

The wedge signature is a non-zero `queue_remaining` with **no job completing**. Only a *decrease* (a job finished) or an empty queue counts as progress — increases are producer activity, and during a GPU wedge the detection pipeline keeps submitting, so the counter *climbs* while nothing executes. Treating any change as progress would mask exactly the failure this checker exists to catch.

- **ok** — queue empty, or a job completed (counter decreased) within `queue_stuck_after_s`
- **critical** — non-zero queue with no completion for more than `queue_stuck_after_s` (default 30m), counter flat *or climbing*

### Cold-start nuance

The first generation after a ComfyUI restart takes ~10.5 minutes (model load from NFS) — far longer than a normal job, but it *completes*, so the queue counter moves inside the 30-minute threshold. The stuck detector therefore cannot false-positive on cold starts; don't be tempted to lower `queue_stuck_after_s` below the cold-start time plus a healthy margin.

The submitting side has to survive the same cold start. The ComfyUI provider's render budget is now per workflow profile (900–1200 s) rather than the old flat 300 s, which was shorter than a cold start and guaranteed the first job after a restart failed — see [`providers/ai_providers/comfyui/README.md`](../../../../providers/ai_providers/comfyui/README.md).

### In-memory queue semantics

ComfyUI's queue is held in memory only. A ComfyUI restart resets `queue_remaining` to 0, which this checker simply reads as healthy — queued jobs that were lost in the restart are the *submitters'* problem (providers time out and retry), not a health-check signal. The flip side: a stuck queue observed here is real back-pressure on the live process, not stale persisted state.

### Restart seeding

Detection clocks live in memory, but image deploys roll the AppDaemon pod hands-off. On startup the checker reads its own previous state from `sensor.health_check_status` (which survives the restart): a pre-restart `warning`/`critical` API check re-seeds the unreachable clock, and a pre-restart stuck-queue critical re-arms the stuck clock (clearing only on a genuine decrease or an empty queue). Without this, a restart mid-outage would stop re-posting the firing alert — a false `[RESOLVED]` after Alertmanager's `resolve_timeout` — and restart the 15/30-minute clocks from zero.

## Why No Auto-Heal

When the GPU drops off the PCI bus, QEMU asserts on the passthrough device — restarting the ComfyUI pod or even the VM does not recover it; only a Proxmox **host** reboot does. An automated "repair" would either do nothing (pod restart) or be far too destructive to automate (host reboot, taking every guest down). The checker registers with `supports_repair: false` and relies on the page.

## Self-Provisioned Entities

None — with no auto-repair there are no helpers to provision, and no HA token is required (`ha_url_env`/`ha_token_env` are not used).

## Configuration Reference

```yaml
imagegen_health_checker:
  module: health_checks.checker_apps.imagegen_health_checker.imagegen_health_checker
  class: ImageGenHealthChecker
  checker_id: imagegen                                     # Unique ID (default: imagegen)
  checker_name: Image Gen                                  # Display name on cards (default: Image Gen)
  comfyui_url_env: COMFYUI_URL                              # Required environment variable name
  check_interval_s: 120                                    # Poll frequency (default: 120)
  request_timeout_s: 10                                    # Per-request HTTP timeout (default: 10)
  queue_stuck_after_s: 1800                                # Stuck-queue threshold (default: 1800 = 30m)
  unreachable_after_s: 900                                 # Unreachable warning→critical escalation (default: 900 = 15m)
  alerting:
    alertname: ImageGenQueueStuck                          # Default would be ImageGenUnhealthy
    check_alertnames:
      API Reachable: ImageGenUnreachable                   # The unreachable failure gets its own name
    labels:
      namespace: ai                                        # The ComfyUI workload's namespace
```

Set `COMFYUI_URL` to the existing ComfyUI service base URL. The provider resolves
its value at runtime. App configuration contains only the variable name.

If the ComfyUI URL is missing, API Reachable reports **critical** (`comfyui_url not configured`) and Queue Progress reports **unknown**.

## Alerting

The `alerting` block is passed through to the controller at registration and consumed by its Alertmanager bridge (`shared/alertmanager_bridge.py`). The two failures are two different alerts, so the automated responder never treats one as a repeat of the other (on 25 Dec 2026 an unreachable ComfyUI arrived under the stuck-queue name and fell inside that alert's cooldown):

| Failure | Check | Alert name | Severity |
|---------|-------|------------|----------|
| Queue stuck: jobs queued, none finishing for `queue_stuck_after_s` | Queue Progress | `ImageGenQueueStuck` | `critical` |
| API unreachable, for less than `unreachable_after_s` | API Reachable | `ImageGenUnreachable` | `warning` |
| API unreachable past `unreachable_after_s`, or `comfyui_url` not configured | API Reachable | `ImageGenUnreachable` | `critical` |

- Both alerts carry the bridge's four labels (`alertname`, `severity`, `source=appdaemon-health-check`, `checker=imagegen`) plus `namespace=ai`.
- **critical** pages the phone (the cluster's Alertmanager routes only critical to Pushover). **warning** is visible in Alertmanager/Grafana only.
- Each name has its own for-gate, warning→critical escalation gate and improvement hold, with the same production values as every other checker. The cluster's inhibit rule (`equal: [alertname, namespace]`, critical over warning) still lets a critical `ImageGenUnreachable` inhibit its own warning.
- The two checks cannot fail together: while the API is unreachable, Queue Progress reports `unknown`. The two alerts can still overlap during a recovery hold. If ComfyUI goes from a stuck queue to unreachable, the `ImageGenUnreachable` warning fires while `ImageGenQueueStuck` is still held firing; the production-timeline test in `tests/test_imagegen_alert_identity.py` shows it. In that transition, `ImageGenQueueStuck` resolves after the improvement hold and `ImageGenUnreachable` raises after its own gate; the reverse works the same way. Each change of name is one `[RESOLVED]` and one new `[FIRING]`, never a stuck alert. The two streams are not coupled. With the production gates the stuck alert resolves about 16 minutes after ComfyUI becomes unreachable (the 15-minute improvement hold, rounded up to the next poll), and the unreachable page arrives about 22 minutes after it (`unreachable_after_s` plus the 5-minute critical gate). For roughly six minutes in between, no critical alert is firing, while the `ImageGenUnreachable` warning is up.
- On recovery the bridge posts `endsAt=now` for an immediate `[RESOLVED]` notification.

The `check_alertnames` key is the check's display name, `API Reachable`. If that check is ever renamed, the bridge warns once and sends its failures as `ImageGenQueueStuck` again; it never drops them. `test_imagegen_alert_identity.py` fails if the configured name and the checker's check name drift apart.

## Dependencies

- `providers/secrets` resolves the endpoint with `optional_health_url()` and removes endpoint details from diagnostics with `redact_url()`.

- `providers/ai_providers/comfyui` — `ComfyUIStatusClient` for the `GET /prompt` queue poll (read-only; independent of the image-generation provider)
- `health_check_controller` — registration/status via HA events (never `get_app`); Alertmanager mirroring lives in the controller, not here
