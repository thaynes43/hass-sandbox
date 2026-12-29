# Home Assistant Automation Project

> **Applies to:** the entire repo — always applies.

This project is a subset of Home Assistant scripts and automations as well as AppDaemon apps. It is important to know that Home Assistant and App Daemon are running in seperate docker containers but share a /media nfs mount so we can easily pass files between the two. 

The home-assistant YAML has been copy pasted from the Home Assistant web based YAML editor into text files here to make them eaiser to edit as well as provide context when creating new automations what existing ones will be doing. The AppDeamon python has been written in this repo from the beginning. 

The repository also has the wall panel (`panel/`) and the new Vestaboard program (`board/`). `AGENTS.md` has the map of all parts, and `dashboards.md` says how the dashboards depend on AppDaemon.

The inovelli folder contains automations mainly driving inovelli smart presence detecting switches. The parameters for these switches may be found at https://help.inovelli.com/en/articles/12820312-blue-series-mmwave-presence-dimmer-switch-parameters.

## Development Environment

Linux is the primary dev environment: use the `.venv` virtual environment at the repo root. On Windows you may use WSL with `.venv-wsl`. Full test commands and cross-platform details are in `.agents/rules/appdaemon-dev-environment.md`. If you find yourself repeatedly running failed commands you may ask the user to provide additional tools. 

## MCP Server

Agents working in this repo are configured to use [ha-mcp](https://github.com/homeassistant-ai/ha-mcp), registered in MCP settings as `home-assistant`. If it is unavalable ask the user to toggle the config to reload the tools. You may make tool calls using this to access what is running in the production smart home environment which we are developing new capabilites for.  

If you don't know the exact name of an entity or attribute make sure to use the tool calls to search what exists.

Try to keep calls to the MCP server at a minimum. Much of the context you will need is avalable in this repository as it serves as a mirror of many of the items present on the server. You will mainly use the MCP server to look up the exact names of entities and to create cards / scripts / automations / and helpers on the server. You may also use it to triage issues reported by the user. You should not go doing loopup after loopup to pull context off the server, stick to searching the repository for that.

## AppDaemon

AddDaemon has it's own rules that apply to the folders. It is recommended agents are familiar with it's documentation from [here](https://appdaemon.readthedocs.io/en/latest/) before programming the apps as they are not stadard python programs but plug-in to the AppDaemon docker which manages their execution. AppDaemon is also setup to run in the .venv or .venv-wsl directories of this repositories so we can test new apps and features before deploying them to the production server. Production the image build is automatic and the rollout is a haynes-ops `tag:` bump done in the same session via Docker image builds — merging to `main` triggers a GitHub Actions workflow that builds and pushes the image to GHCR, and the agent bumps the haynes-ops HelmRelease tag and reconciles Flux (Flux does not track new tags on its own).

## Rule files (`.agents/rules/`)

The rulesets in `.agents/rules/` each declare their scope in an "Applies to" line at the top, since you do not need the same rules for AppDaemon development as you do Home Assistant. Sometimes you will be doing both at the same time and you should load the rules for each. Agents will often fail to load the rules even if they are editing files in scope, so check before executing a prompt where the files will be and read the matching rules before making any changes. 

## YAML formatting guidelines (repo)

### Dashboard cards (`home-assistant/cards/**`)

- **One file = one paste unit**: each file should contain exactly one **root card config** (a single YAML mapping that starts with `type:`).
  - The root card can be a container card like `vertical-stack`, `horizontal-stack`, `grid`, etc. (it may include many nested cards under `cards:`).
  - Popups are still “cards” in this sense: e.g. a `vertical-stack` that contains the `custom:bubble-card` `pop-up` (and its related controls) is a single paste unit.
- **Never multiple roots**: do not include multiple top-level `type:` blocks in a single file.
- **Goal**: any file in `home-assistant/cards/**` should be directly copy/pasteable into the **Manual** card editor as-is.

### Dashboards (live HA UI)

- **Take extreme caution when editing dashboards** (Lovelace storage dashboards) and do not delete entire cards unless the USER explicitly asks you or you ask and receive confirmation. 
  - Default: treat `home-assistant/cards/**` as repo-side, portable snippets; the USER should always be able to copy/paste them into dashboards. Agents can use them to reference cards from other dashboards when building new ones.
  - When the USER asks for dashboard edits, prefer surgical, minimal changes and avoid unrelated sections/cards. Allow the user to position cards on the dashboard and just modify cards relative to the users prompt.

### Automations / scripts / blueprints (`home-assistant/automations/**`, `home-assistant/scripts/**`, `home-assistant/blueprints/**`)

- **One file = one automation/script/blueprint** (single YAML document per file).
- Keep formatting so the full file can be copy/pasted into the appropriate HA YAML editor for that object.

### Config files (`home-assistant/custom_sentences/**`, `home-assistant/packages/**`)

- Mirrors of files under `/config/custom_sentences/` and `/config/packages/` in the HA pod, byte for byte (copied in
  with kubectl exec, not pasted into a UI editor). Custom sentences reload with `conversation.reload`; a package
  for an integration that is already loaded reloads with that integration's reload service. Loading a new YAML
  integration needs an HA restart, so ask before adding one. First use: the kitchen timers (#266,
  `agent-docs/kitchen-connect-display.md`).

### Helpers

- **Do not** add new helper definitions/snippets under `home-assistant/helpers/**` (treat it as legacy reference only).
- **Do** create/update helpers using the Home Assistant MCP server so entity_ids exist immediately and stay authoritative in HA.

## Critical Information

Some domain knowledge will be difficult to pick up from the files in this repo alone. This section will be used for that which is critical. 

### Frontend must work without admin access

- **Desktop** (admin account): Used for configuration, creating helpers/automations, editing dashboards.
- **Tablets / phones / wall displays**: Each has a **non-admin** device-specific account for a purpose-driven experience.
- **Admin-only WebSocket/REST calls** (`fire_event`, `POST /api/events/`, etc.) **will silently fail** on these devices.
- **`hass.callService()`** works for any authenticated user (respects entity-level permissions).
- **Rule**: Any Lovelace card action that a non-admin user might trigger (buttons, controls, interactions) **must** use `callService` on helpers (e.g. `input_button.press`, `input_text.set_value`) — never `fire_event`.
- Admin-only operations (config save, structural changes) may still use `fire_event` but should be clearly documented as such and should degrade gracefully (console warning, no broken UI).

### HA and AppDaemon container separation

- HA and AppDaemon run in **separate Kubernetes pods** (separate containers).
- They share a **`/media` NFS mount** for passing files between them. AppDaemon maps this via `media_fs_root` config.
- **`/config/www/`** is HA's local served directory. AppDaemon **cannot** access it directly. To operate on files there, AppDaemon must call HA `shell_command` services (which execute inside the HA container).
- `/config/www/` should remain lightweight -- if you need to store many or large files, stage them in `/media/` and copy only what the dashboard needs to display into `/config/www/` via a `shell_command`.
- **Known exception / tech debt**: `/config/www/immich-album/` is a single-folder NFS mount shared between the `hass-immich-addon` pod and HA's pod. This predates the `/media` convention and should eventually be migrated so the Immich addon writes to `/media/` instead. See `agent-docs/image-view-roadmap.md` for the migration note.

### Inovelli hold LED colors are state

- **Reserved colors**: Any LED bar color used to indicate “hold” must be treated as state and must be reserved for that single purpose (do not reuse for other notifications).
- **Manual vs automation holds**: Use different, fixed colors to distinguish sources.
  - Manual hold: `input_text.inovelli_manual_hold`
  - Cleaners-mode/automation hold: `input_text.inovelli_auto_hold`
- **Clearing behavior**: Automations that clear holds must only clear holds matching the automation hold color, so manual holds are preserved.

