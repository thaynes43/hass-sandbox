# Dashboard Notify

AI-generated notification carousel for wall displays. Shows scheduled notifications with AI-generated images, detection summary events, and an idle placeholder — all in an auto-advancing carousel with pause auto-resume managed by AppDaemon.

## How It Works

1. **Scheduled notifications** — YAML config defines notifications with time windows, text, and prompt hints. When a schedule is active, the app generates an AI image and adds it to the carousel.
2. **Detection summary hook** — Listens for `detection_summary/run_published` events and adds detection images as notifications.
3. **Placeholder** — When no notifications are active, generates a calming AI placeholder image.
4. **Carousel** — Auto-advances through active notifications. Card supports swipe, pause, dismiss, and backend-managed pause auto-resume.

## Architecture

```
dashboard_notify_app.py      # Main AppDaemon app (lifecycle, scheduling, generation)
notification_manager.py      # Notification pool (add/remove/prune/priority)
prompt_builder.py            # Prompt construction with style variants
dashboard-notify-card.js     # Custom Lovelace carousel card
```

State is published to `sensor.dashboard_notify_status`. The card reads from this sensor and sends commands via `script.dashboard_notify_relay`. The backend now also publishes `pause_auto_resume_s` and the active resume deadline so clients can reflect the current pause behavior.

Each entry in `notifications` includes a `dismiss_key`. To dismiss the notice a person saw, send `dismiss_if_current` to the existing relay with `{"key":"<dismiss_key>"}` as an object or JSON text of at most 128 characters. The publisher checks that the same notice is still selected, unexpired and paused, and that the pause deadline has not passed. A failed check leaves the queue unchanged. If the key is missing, keep dismissal disabled. The original `dismiss` command continues to act on the current index for older clients.

## Dependencies

| Provider | Usage |
|----------|-------|
| `ha_provisioner` | Creates relay script and status sensor on startup |
| `ai_providers` (image capability) | Generates notification and placeholder images via `edit_image` with no input images. Production uses the local ComfyUI text-to-image workflow `qwen-image-2.1-2609-25step-t2i-gpu1` (same Qwen-Image-2.1 model as the detection summaries); see [Image provider](#image-provider) |

## Upstream/downstream dependencies

| Direction | App | Relationship |
|-----------|-----|--------------|
| Upstream | `detection_summary_app` | Listens for `detection_summary/run_published` events; copies the generated image from the bundle into the notification carousel |

## Self-Provisioned Entities

- `script.dashboard_notify_relay` — Card-to-AppDaemon relay script

## Runtime Behavior Notes

- `pause_auto_resume_s` is enforced in AppDaemon even though this PR did not add a separate settings UI for `dashboard-notify-card.js`.
- The current dashboard notify frontend still exposes pause, dismiss, and navigation controls only.
- Frontend configuration work for dashboard-managed carousel settings is tracked separately in [#31](https://github.com/thaynes43/hass-sandbox/issues/31) and should be coordinated with [#18](https://github.com/thaynes43/hass-sandbox/issues/18).

## Manual Setup Required

### 1. Shell Command (`configuration.yaml`)

```yaml
shell_command:
  dashboard_notify_stage: >-
    /bin/sh -c 'set -e;
    dest="/config/www/dashboard-notify";
    src="/media/dashboard-notify/staged";
    mkdir -p "$dest";
    for f in "$dest"/*.png; do
      [ -f "$f" ] || continue;
      bn=$(basename "$f");
      [ -f "$src/$bn" ] || rm -f "$f";
    done;
    [ -n "$(ls -A "$src" 2>/dev/null)" ] && cp -f "$src"/* "$dest/"'
```

The shell command syncs `/config/www/` to match `/media/<app>/staged/` — it removes `.png` files from www that are no longer in staged, then copies current staged files. This keeps `/config/www/` lean (only actively displayed images + the card JS).

### 2. Lovelace Resource

```yaml
url: /local/dashboard-notify/dashboard-notify-card.js?v=1
type: module
```

### 3. Media Directory

Ensure `/media/dashboard-notify/` exists (the app creates subdirectories automatically).

### 4. Card YAML

```yaml
type: custom:dashboard-notify-card
status_entity: sensor.dashboard_notify_status
relay_script: dashboard_notify_relay
```

## Image provider

Production config:

```yaml
ai_provider_conf:
  image: comfyui-qwen-edit
  image_workflow: qwen-image-2.1-2609-25step-t2i-gpu1
```

The bundle supplies the ComfyUI URL; `image_workflow` swaps the camera edit graph
for the text-to-image one, which shares its loaded model, so a render takes about
35 s and costs nothing per image. Until 2026-10-30 this app used `gemini-default`.
Gemini's prepaid credits ran out on 2026-10-16 (HTTP 402), every render failed from
then on, and the idle card went black after each AppDaemon restart.

Qwen-Image letters any quoted words into the picture, and the card already prints
the message below the image, so the prompt builder leaves the message text out when a
`prompt_hint` is set and otherwise asks for the theme as pictures only.

### Failure handling

- **Idle placeholder:** a failed render is retried after `generation_retry_s`,
  doubling per consecutive failure up to `no_notification_refresh_s`. On startup the
  newest `no_notifications_*.png` already on disk is shown until a fresh one renders,
  so a restart never blanks the card.
- **Scheduled notifications:** a failed render is retried every `generation_retry_s`
  while its schedule window is still open. A render that finishes after the window
  closed is discarded rather than shown for a full TTL.
- **Provider check:** every render here passes no input image, so a provider that
  cannot render from a prompt alone (a ComfyUI bundle without `image_workflow`) is
  refused at startup with an ERROR instead of failing every render.
- **Retention:** `generated/` keeps every render, so files older than
  `generated_retention_days` are deleted at startup and daily. Images on screen are kept.

- **Share away:** when `/media` does not answer at a restart of AppDaemon, the app logs one
  warning, waits, and starts by itself when it answers. The card keeps what it shows. A detection
  from that time becomes a notification only when it is younger than two minutes. A tap on the card
  has no effect until then, because it means the notice shown at that moment.

## Notification Classes

| Class | Priority | Use Case |
|-------|----------|----------|
| `UrgentImage` | 100 | Time-sensitive alerts |
| `BasicTextImage` | 50 | Standard scheduled notifications |
| `FunPictureImage` | 25 | Playful/humorous reminders |
| `PreexistingImage` | 10 | Detection summary events |

## Configuration

See `apps-prod.yaml` for full config. Key settings:

- `media_fs_root` or `media_fs_root_env` — Local filesystem root mapping to HA's `/media` (default: `/media`; override in dev to e.g. `/mnt/cephfs-hdd/misc/hass-media`)
- `carousel_interval_s` — Auto-advance interval (default: 10s)
- `pause_auto_resume_s` — Automatically resume after this many paused seconds (default: 600; `0` disables it)
- `default_ttl_s` — Default notification TTL (default: 1hr)
- `no_notification_refresh_s` — Placeholder refresh interval (default: 1hr)
- `generation_retry_s` — Delay before retrying a failed render (default: 300s, minimum 60s); the placeholder backs off from here to `no_notification_refresh_s`
- `generated_retention_days` — Delete renders in `generated/` older than this (default: 14; `0` keeps everything)
- `ai_provider_conf` — Image bundle and, for ComfyUI, `image_workflow` (see [Image provider](#image-provider))
- `notification_text_target_chars` — Maximum notification body length before truncation (default: 180)
- `notification_text_truncate_suffix` — Suffix appended when text is truncated to the fixed width (default: `...`)
- `notifications` — List of scheduled notification configs
- `detection_summary_hook` — Detection event integration settings
