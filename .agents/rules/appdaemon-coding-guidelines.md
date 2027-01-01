# AppDaemon coding guidelines

> **Applies to:** `appdaemon/**`

## Security policy

The always-applied rule `security-policy.md` defines mandatory security practices:

- No credentials in app code; use `_env` keys and `providers.secrets.resolve_secret()`
- All external HTTP calls in `appdaemon/providers/`, never in `appdaemon/apps/`
- No secret exposure to the frontend (events, state, card JS)

Before production deploy, run the security audit playbook (`.agents/playbooks/security-audit.md`).

## 1) Apps vs shared libraries

- Put **AppDaemon apps** (modules/classes referenced by `appdaemon/apps/apps-prod.yaml` or `apps-dev.yaml`) in `appdaemon/apps/`.
- Put **code that is only used by one app** alongside that app in `appdaemon/apps/`.

- Examples: `garage_door_notify`, `detection_summary_app`, `immich_fetcher`, `photo_frame_viewer`.

### Shared libraries (not apps)

- Put **shared code used by multiple apps** outside `appdaemon/apps/`.
- Prefer the consolidated `appdaemon/providers/` directory:
  - `appdaemon/providers/ai_providers/` (LLM/provider plumbing)
  - `appdaemon/providers/ha_provisioner/` (HA entity provisioning)
  - `appdaemon/providers/photo_providers/` (photo sources: Immich, etc.)
  - `appdaemon/providers/secrets.py` (env-var secret resolution)
  - `appdaemon/providers/file_worker.py` (file calls from async code, see below)
  - `appdaemon/providers/late_start.py` (file calls an app needs before it can work, see below)

Rationale:

- Makes it obvious what is an AppDaemon “app” vs a shared module.
- Avoids AppDaemon “missing app” warnings and keeps `apps/` clean.

### Importing shared modules

When a shared module lives outside `appdaemon/apps/`, ensure the AppDaemon runtime can import it:

- Preferred: use AppDaemon `import_paths` in `appdaemon.yaml` to add the config directory (or specific shared dirs) to `sys.path`.
- Acceptable fallback: in the app module, add a small guarded `sys.path` append based on `__file__` (keep it minimal and well-commented).

#### Warning: AppDaemon often only adds `appdaemon/apps` to `sys.path`

In many deployments, AppDaemon imports apps with `sys.path` containing **only** `appdaemon/apps/`.
This means imports like `import ai_providers...` will fail unless you explicitly add the AppDaemon root
directory to the import path.

- **Symptom**: `ModuleNotFoundError: No module named 'providers'` during AppDaemon startup/import.
- **Preferred fix**: set `import_paths:` in `appdaemon.yaml` to include `appdaemon/` (or `appdaemon/providers/`).
- **Fallback fix** (in the app): append the **AppDaemon root** (not `apps/`) to `sys.path`, e.g.:
  - from a file under `appdaemon/apps/<pkg>/...`: `Path(__file__).resolve().parents[2]` is typically `appdaemon/`
  - imports use `from providers.ai_providers...`, `from providers.ha_provisioner...`, etc.

### No file calls in async code

`/media` is a network share. When its server does not answer, a file call blocks and cannot be interrupted. On AppDaemon's event loop, one such call stops **every** app (twice on 25 Dec 2026).

- In an `async def`, a callback of `call_service(callback=...)` and every sync function they call: no `open`, `os.path.exists`, `getmtime`, `makedirs` and so on. Use `await self._files.run(...)` with a `FileWorker` from `providers/file_worker.py`, and catch `StorageStuck`.
- A sync callback runs in the app's own thread. There a file call is fine, because it stops that app only.
- The `share` fixture in `appdaemon/tests/conftest.py` records the file calls that ran on the event loop.

### No file calls in `initialize()`

AppDaemon starts its apps one after the other and waits for each `initialize()` without a time limit. One file call there on a `/media` that does not answer keeps every app after it from starting. So `initialize()` hands its file calls to `LateStart` from `providers/late_start.py`:

```python
def initialize(self) -> None:
    ...  # arguments and defaults, no file call
    self._late = LateStart(self)
    self.listen_event(self._late.holds(self._on_command, settings={"set_interval"}), "my_app_command")
    self._late.when_read(self._read_settings, self._use_settings, self._async_startup)  # the last line
```

- `_read_settings` makes the file calls (folders too). It runs in a thread of its own and is tried again after 5, 10, 20, 40 and then every 60 seconds until it raises no `OSError`, so an app starts at most about a minute after the share answers. It can run twice when the first call comes back late, but never twice at the same time. The app logs one warning that it waits and one line when it goes on. AppDaemon starts all apps again after each lost connection to Home Assistant; an app that still waits then goes on with the thread it has.
- `_use_settings(saved)` runs after that in the app's own thread, then the async `_async_startup`. Both are optional. What needs the settings (timers, sensors, listeners that act) belongs there.
- **Only `FileNotFoundError` means that nothing was saved.** Every other `OSError` means that the share does not answer yet, and has to reach `LateStart`. `os.path.exists` answers "no" to both, so do not use it to decide on defaults. `read_saved` does this, and keeps a damaged file as `<path>.damaged` before the app saves over it. When nothing can be written there (read-only, no permission, full), the app starts too, but `write_saved` refuses to save (`LateStart.may_save` checks it, for an app that writes in its own way). `write_saved` never leaves half a file.
- Write nothing before the saved file was read once.
- `holds(...)` keeps the events that come in between. Commands in `settings` only change what is saved: all of them are carried out, however old, so one that was sent twice is carried out twice. `when_old` takes out of an old one what nobody wants any more, such as a picture that costs money. Of the others only the last one per `target` is, and only when it is younger than two minutes. `still_true` drops one that says something false by then, such as a count of seconds. Leave an event out when it means something only at that moment (a motion, a tap on what is shown now).
- An app that has not finished its start after 10 minutes, or gives up, is named by the health check `app_start`. Nothing has to be done for that.
- `holds` takes a sync callback, not an `async def`.
- `appdaemon/tests/test_late_start.py` starts every app of `apps-prod.yaml` with a share that does not answer. A new app that reads a file first gets a `Case` there. In other tests, `start_app(app)` from `conftest.py` takes the place of `app.initialize()`.

## 2) Key tenet: offload AI work from Home Assistant

Home Assistant runs critical real-time workloads (device I/O, state machine, UI, recorder). AI + images are:

- network-heavy
- CPU-heavy
- latency-variable
- prone to rate limits and retries

**Guideline:** Prefer doing AI work in AppDaemon (or other external services), not inside Home Assistant.

### What this means in practice

- Avoid `ai_task.generate_data` for workflows that involve:
  - multiple images
  - retries/timeouts
  - any kind of queueing or batching
- Instead, use `appdaemon/providers/ai_providers/` to call providers directly (OpenAI now; Ollama/ComfyUI later).
- Keep HA’s role focused on:
  - capturing snapshots (`camera.snapshot`)
  - exposing images for UI/notifications (e.g., `local_file` cameras, `/api/camera_proxy/...`)
  - executing device actions and simple automations

### Storage coupling

If AppDaemon must read/write the same images HA captures, prefer using **`/media`** and mount it into both HA and AppDaemon.
This keeps AI processing off HA while still sharing artifacts reliably.

## 3) Dev vs prod app naming

- **`apps-dev.yaml`**: App keys must end with `_dev` (e.g. `immich_fetcher_dev`, `photo_frame_viewer_wall_display_dev`). Use dev paths (e.g. `/mnt/cephfs-hdd/misc/hass-media/...`).
- **`apps-prod.yaml`**: App keys use the production name **without** the `_dev` suffix (e.g. `immich_fetcher`, `photo_frame_viewer_wall_display`). Use prod paths (e.g. `/media/...`). Every entry has `disable: true`.
- When adding a new app: define it in `apps-dev.yaml` with the `_dev` suffix. When promoting to prod, manually add the entry to `apps-prod.yaml` without the `_dev` suffix and with `disable: true`. The Docker build strips `disable` automatically.

