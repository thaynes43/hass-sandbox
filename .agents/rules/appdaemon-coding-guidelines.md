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

