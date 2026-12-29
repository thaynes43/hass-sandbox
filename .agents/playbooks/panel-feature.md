# Wall panel: build a feature and bring it to the wall

### When to use this

You add or change something on the wall panel (`panel/`): a value on a card, a sheet, a button, a room device, a look. Read
`.agents/rules/dashboards.md` first. It says which app or entity is behind each card.

### Critical rule: find out where the thing comes from before you write a view

Most cards show what an AppDaemon app publishes, and the Lovelace card of the same name shows it too. A fault in the value is
repaired in the app. If you repair it in the panel, the other dashboards stay wrong. The original card is also the measure: the panel does
all that it does. Read its JS and the README of its app before you plan. Cards are not built in `panel/features/`: that is a template and a
comparison tool without any effect on the running panel.

### What you may not do

- No service call, relay command or write to the live house as a test. Reading is fine. The browser tests bring a pretended Home
  Assistant. **Only the owner tries real locks and garage doors**, also their Stop.
- Do not raise a size limit, change the browser target, skip a failing case or take a function away to get a check green.
- Nothing private in this repository (`dashboards.md` §6).

### Workflow

**Step 1. Sort the change.**

| Kind | Needs |
|---|---|
| Another look or other words for a value the panel has | client, or the gateway module that writes the words |
| A published attribute the panel does not read yet | gateway module and view |
| A value nobody publishes | first the AppDaemon app, installed (`dashboards.md` §4) |
| A new command to an app | first the relay command in the app, installed. Then the `*_actions.py` module and the view |
| An entity the panel does not know, or a new right to control | also the private files in haynes-ops, see step 6. Clear this **first** |

**Step 2. Gateway (`panel/gateway/panel_gateway/`).**

- Name a new attribute where the gateway asks for it, otherwise it never arrives. `dashboards.md` §3 has the three places. Limit its length and
  number, and leave out what has the wrong form. Never pass a raw attribute on.
- Decide and word things here. The displays are slow and their code is counted in bytes, so the gateway sends finished words, places
  and flags, and the view draws them.
- Never send an entity ID, a URL, a path or a file name to a display. Give it an opaque key, as the neighbouring modules do.
- A new file goes into **both** lists: `panel/docker/Dockerfile` and `panel/docker/Dockerfile.dockerignore`. For a module
  `tests/test_image_modules.py` checks that. Nothing checks a data file such as `board_drawings.json`: `build-and-smoke` runs without card
  actions, so a missing one fails only on the wall. Look at both lists yourself.

**Step 3. A button.** Three ways exist. Take the one that the card already has.

| For | Way | Code |
|---|---|---|
| a card or its sheet | `POST /assets/card-actions` with `{name, body}` | one `*_actions.py` module with `SERVICES`, `TARGETS`, `FIELDS` and `handle`, in the list in `panel/runtime/serve.py`. Client: `src/core/card-actions.ts` |
| a device: light, shade, lock, door | `command` on the WebSocket with a granted action | `room_power.py`, `room_levels.py`, `device_controls.py`, `access_commands.py`. Client: `src/core/commands.ts` |
| Photos: stepping, pause and settings | `POST /assets/photo-settings` | `photo_settings.py`, `photo_http.py`, and the list of commands in `photo_relay` in `upstream.py`. Client: `src/core/photo-play.ts`, `photo-settings.ts` |

- The request says what a person wants, never a service, a command or an entity. The gateway chooses these from fixed tables.
- It names what the person saw (a key, a revision). If that has changed, answer `conflict` and send nothing.
- A successful call is not a success. Say it is done only when the published state shows it. Otherwise say so in other words: "nothing
  was sent" and "not confirmed" are two different things.
- Send once. Never repeat a command by yourself, and never after a lost link.
- Only the two wall displays control. Every other browser gets no button and a refusal.
- If you add a wait or a queue, ask whether a garage door's Stop is in it. It may never wait.

**Step 4. Client (`panel/client/src/`).**

- `core/` has the logic without Svelte and is tested under Node. `views/` draws. A sheet is loaded on the first tap. What Home imports,
  each start pays for, so put sheet code into files that only the sheet imports (`panel/client/README.md`, "Keeping details out of Home").
- Colors come from the roles in `styles/app.css` (`--surface`, `--ink`, `--ok`, `--critical` …), never as a fixed color. Look at every
  palette in light and dark.
- Touch: `--tap` (64 px) is the size of a key. Nothing may move under a finger, and a double tap must not press what appears next.
- Say what is true when something is missing: loading, no answer, nothing there. Keep the last value and say that it is old.
- No blur, no animation that changes the layout, no fast timers. The hardware is slow.

**Step 5. Check.** Commands are in `panel/README.md` ("Local CI checks"). Both builds count, the one for viewers and the one with controls:

| Limit (gzip bytes) | |
|---|---|
| Home, and each tap after it | 60,000 JS, 15,000 CSS, 150,000 in all |
| Whole package | 190,000 for viewers, 246,000 with controls |

On 29 December 2026 the controls package had about 35 bytes left. A feature has to make its own room first. Taking the old Board queue
out at the switch to `board/` gives about 1,200.

Then use it in a browser against the pretended house, at 1920 x 1080:

- controls: `panel/runtime/tests/connected-controls.md`
- every view and every sheet: `panel/runtime/tests/connected.cjs views` and `sheets` (`panel/runtime/README.md`)

A new sheet or button needs its scene there. Run one suite at a time, with `nice -n 19`.

**Step 6. Private files, only if needed.** Three encrypted files belong to the panel, in haynes-ops
`kubernetes/main/apps/flux-system/panel-private-config/app/`:

| File | Says |
|---|---|
| `display.sops.yaml` | which entity stands in which view (`panel/bindings/README.md`) |
| `controls.sops.yaml` | what the wall displays may control (`panel/runtime/README.md`, "LAN controls") |
| `addresses.sops.yaml` | which address is which display |

A session can encrypt but has no key to read them, and may not read the Secrets in the cluster. So a change here needs the whole new content
from the owner's side. A grant that fits no binding stops the gateway at start, and every change here starts the gateway anew, so point 3 of
step 8 holds as well.

Example, a dimmer for one more light in a room: no code. In `controls.sops.yaml` it gets a row in `level_grants` with `view`, `key` and `entity`,
where the key is `item_key(view, entity)` from `room_power.py`. Only if the panel does not show the light in that view yet, it also goes into
`display.sops.yaml`, in the group `lights` (a fan in `fans`). `panel/bindings/compile.py` adds `brightness` or `percentage` by itself. Prepare the
exact entries for the owner.

**Step 7. Pull request.** One side only, title `Panel: …`. Wait for `panel`, `gateway`, `client`, the three `fixture` jobs and `build-and-smoke`.
GitHub does not require them on `main`, so look yourself. Have it read by an agent that did not write it.

**Step 8. Rollout.** Merging installs nothing.

1. The run "Panel Image" on `main` publishes `ghcr.io/thaynes43/panel-runtime:<panel/VERSION>-<commit>` and names the digest in its summary.
   The commit identifies the release. Leave `panel/VERSION` at 0.2.0. Another number also needs `gatus.yaml` beside the helmrelease, which
   checks for it.
2. Pull request in haynes-ops that changes only the `tag:` line, with commit and digest, in
   `kubernetes/main/apps/home-automation/panel-gateway/app/helmrelease.yaml`.
3. Before the merge make sure that no garage door is moving and no kitchen timer runs: both displays reload. Read it with
   `ha_eval_template`. Announce it with `declare-activity`.
4. After the merge:

   ```bash
   flux reconcile source git haynes-ops -n flux-system
   flux reconcile kustomization panel-gateway -n home-automation
   kubectl rollout status deploy/panel-gateway -n home-automation --timeout=160s
   ```

5. Verify: the pod has the digest, 0 restarts, `/healthz` answers 200, no `WARNING`, `ERROR` or `Traceback` in the log, and within about five
   minutes two lines `Panel connected: build <new build>, control display`.

**Way back:** the previous tag and digest in the same line.

### Common pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| `test_the_image_lists_every_module_the_server_imports` fails | a new module is missing in the image | both lists of step 2 |
| A card works in the tests and fails on the wall | a data file is missing in the image | both lists of step 2 |
| `test_the_table_matches_the_production_app_configuration` fails, and you did not touch it | a health checker was added or renamed in AppDaemon | `dashboards.md` §5, first point |
| `check:controls` is over by a few bytes | the package is full | find what is there twice, or move words into the gateway. Not the limit |
| The value is right in Home Assistant and missing on the panel | the attribute is not asked for, has a form or a value the gateway refuses, or the entity is not bound in that view | step 2, the reader of that card, then step 6 |
| A picture is missing on the panel only | the app writes it to another path than `art_reference.py` or `photo_reference.py` allows | allow the new exact shape |
| The button says "not confirmed" though it worked | the app published nothing new | let the app publish the result |
| Works in a normal browser, sticks on the wall | hardware, or a request per tap | measure as in `panel/runtime/README.md` and send less |

### After it runs on the wall

- Correct what `panel/client/README.md` or `panel/gateway/README.md` says about the card in the same pull request as the code. Both are over 1,000
  lines: search them for the name of the card or module.
- If a source, a sensor, a relay script or a card file changed: the tables in `.agents/rules/dashboards.md` §3.
- Record source, tested, installed and accepted separately in the tracker. Only the owner accepts.
