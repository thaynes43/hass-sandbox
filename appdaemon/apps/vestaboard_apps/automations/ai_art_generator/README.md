# AI Art Generator

Vestaboard automation that draws pictures for the board: for a wish somebody typed, for a saved one, or for a topic from a list. It draws when somebody asks, and at random times when it is enabled.

## How it works

1. `initialize()` registers with the controller by event, and again whenever `vestaboard_controller_ready` says that the controller restarted. The timer starts when the controller sends the stored settings back.
2. When the timer fires, the app picks one topic at random: an entry of `art_prompt_bundles_path`, or a saved idea that somebody has switched to run by itself. Without either it leaves the choice to the model.
3. A topic with entities gets their values at that moment.
4. The result goes to the controller as `push_automation_frame`, and the next time is scheduled.

The model writes a picture as six rows of 22 letters (`.ROYGBVW`), because it can line up letters and never could line up number codes. What it is told is in `vestaboard_apps/_shared/ai_pictures.py`: a flap is 1.7 times as tall as wide, one large subject, silhouette first, and four of the hand-made drawings as examples. It designs three pictures in one answer. They are rendered the way the board shows them (`providers/vestaboard/render.py`), and a second, small request looks at that image, puts the best first and drops those a child would not know. When that request fails, the first picture is used.

## A request

`AiMaker` (`vestaboard_apps/_shared/ai_maker.py`) runs it for both AI apps, the cheapest way first:

1. **A drawing from the library** (`art_from_library/art_library.json`), when it is all of what was asked for: "a cat" or "draw me a kitty", but not "a cat on a boat". Asking again within half an hour means another one, so the AI draws it. The schedule shows such a drawing once for each topic.
2. **What is left** of an earlier answer about the same topic, on the same day. A paid answer brings up to three pictures, so "another one" is mostly free and immediate. Results made from readings of the home are never kept.
3. **A paid request**, when today's limit allows it. The typed topic goes through OpenAI's moderation (free) before, and it reaches the model as data in its own role, never among the instructions. The answer has to follow a JSON schema. The app takes a picture only when it has six rows of 22 of the letters, uses at least four rows, and is not one color or mere stripes (a flag may be). A model that miscounts a row is done before its 22nd letter and fills it up, sometimes with colors: up to three flaps alone at the right edge, behind a row that has as much dark on its right as on its left. They are left out, and the log says so. In the two upper rows, where a sun or a moon hangs, and beside other lone flaps, such as snow or stars, they stay. A ball in a lower row would go if it lay at exactly that distance. When nothing in it can be used, the app asks once more and says what was wrong, if the rest of the 5 cents covers it.

Two requests for the same topic never pay at the same time: the second waits, and mostly finds something left of the first answer.

Nothing stands in for a result that did not come. The request ends with one of these reasons, and the board stays as it is:

| Reason | Meaning |
|---|---|
| `limit` | Today's limit is used up, in requests or in money. There is a new one at midnight |
| `unsuitable` | Moderation or the model refused the topic, or every result |
| `unfit` | Two answers held nothing that fits the board |
| `down` | No answer from the AI, or from the files on `/media` within 10 seconds |
| `off` | No AI is set up, its key is missing, its provider has no moderation (only OpenAI has), the model is too dear, or what is spent cannot be saved |
| `busy` | Two other requests are under way |

A request usually takes 10 seconds and 0.7 cents (measured with 12 wishes on 24 December 2026), and 70 seconds at most. AppDaemon goes on working meanwhile, because the calls run in a worker thread.

### When OpenAI refuses the model

If OpenAI answers 400, 403 or 404 (it does not know the model, or does not take the schema or another parameter), the same request goes on with `ai_fallback_conf`: the model from before, asked for plain JSON with the schema in words, both to draw and to look at the pictures. The log has one `ERROR` line for it, "The AI refuses ...". The refusal is free, and the 5 cents hold for the fallback too. The next request tries the chosen model again, so nothing has to be reset once the setting is right. Without `ai_fallback_conf`, such a request ends with `down`. A wrong key (401) and too many requests (429) end with `down` as well, because they would stop both models.

### Who can ask

| From | Command | Result |
|---|---|---|
| The wall panel | `ai_make`, `ai_stop`, `ai_keep_idea`, `ai_forget_idea` | Waits in `ai_studio` until somebody sends it. See the controller's README |
| The Lovelace card | `generate_art` | Waits in `ai_art_preview`. When there is no picture, the preview says why in words |
| The schedule | none | Goes to the board. Counts toward the automation's own share |

### Cost

`daily_limit` and `daily_limit_by_itself` count paid requests of one day, for people and for the schedule. They are separate in number: what the schedule makes takes nothing from the requests that people have. The money of the day is shared. On a normal day both schedules together spend at most about 20 cents of it. Only on a day when most requests end in a timeout, which counts at its longest, could they spend most of it. While the board sleeps, the schedule makes nothing. A request that OpenAI refuses (an HTTP error) is not counted. A timeout is, because nobody knows whether it was billed.

Money has two limits of its own (`vestaboard_apps/_shared/ai_spending.py`). Both are worked out from the tokens that OpenAI reports and the prices in `providers/ai_providers/prices.py`:

- **5 cents for one request**, whatever happens. The app limits the length of each answer so that the worst case still fits, and leaves out a second round that would not.
- **`daily_dollars` for one day**, for both AI apps together. A request reserves its 5 cents in the file before it starts and gives back the rest. A restart or two requests at once cannot pass the limit.

When the money for the day is spent, bundled drawings and what is left of earlier answers still work. These limits and the provider settings count as they are in the YAML: what the card saves with `set_automation_config` cannot change them. The log says what each request cost and how much of the day is spent. A new model needs its price in `prices.py`. Until then it counts as the dearest one.

## Architecture

```
AiArtGeneratorApp
  → fire_event("vestaboard_controller_command", command="register_automation")
  → run_in(random delay) → generate_frame() → pick_topic()
  → fire_event("vestaboard_controller_command", command="update_next_fire_time")
  → fire_event("vestaboard_controller_command", command="push_automation_frame")
  → VestaboardControllerApp handles push → FrameQueue → VestaboardClient

On-demand:
  vestaboard_controller_command: generate_ai_art { subject }
  → VestaboardControllerApp._handle_generate_ai_art()
  → fires vb_auto_generate (with automation_id in data) (preview_only=False)
  → AiArtGeneratorApp._on_generate_event() → generate_frame(subject=subject) → push_frame()

Preview mode:
  vestaboard_controller_command: generate_ai_art_preview { subject }
  → VestaboardControllerApp._handle_generate_ai_art_preview()
  → fires vb_auto_generate (with automation_id in data) (preview_only=True)
  → AiArtGeneratorApp._on_generate_event() → generate_frame(subject=subject)
  → fire_event("vestaboard_controller_command", command="push_ai_art_preview_result")
  → stored in sensor.vestaboard_controller_status.ai_art_preview
```

## Dependencies

- `providers.ai_providers.registry` — the model that draws, the one that looks, and moderation
- `providers.vestaboard` — letters to a grid, and a grid to an image
- `vestaboard_apps._shared.ai_maker.AiMaker` — the request, on top of `VestaboardAutomation`
- `vestaboard_apps._shared.ai_pictures`, `drawings`, `ai_store` — instructions and checks; the library; ideas, latest results and count
- `vestaboard_apps._shared.template_resolver` — `resolve_entities()` for art bundle entity resolution

## Self-provisioned entities

None. The controller provisions all shared entities.

## Config reference

### YAML config keys

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `module` | Yes | — | `vestaboard_apps.automations.ai_art_generator.ai_art_generator_app` |
| `class` | Yes | — | `AiArtGeneratorApp` |
| `ai_provider_conf` | Yes | — | AI provider capability bundle config. `simple_text` draws, `multimodal` looks at the pictures. Its OpenAI key also serves moderation |
| `ai_fallback_conf` | No | — | The same two capabilities with a model that is known to work, for a request that OpenAI refuses. See [When OpenAI refuses the model](#when-openai-refuses-the-model) |
| `art_prompt_bundles_path` | No | — | Absolute path to a YAML file containing art prompt bundles. The file is re-read on every fire (no caching). If omitted or the file is missing, only saved ideas are used, and without those the model chooses |
| `ai_state_path` | No | — | JSON file for the saved ideas, the latest results for each topic, and today's count. Without it they are lost at a restart. A file that cannot be read is never written over |
| `ai_spending_path` | No | — | JSON file for the dollars spent today. Name the same file in both AI apps. Without it each app counts alone and forgets at a restart. A damaged file ends the day for the AI |
| `daily_dollars` | No | `1.50` | The most that both AI apps together may spend in a day |
| `daily_limit` | No | `30` | Paid requests a day for people |
| `daily_limit_by_itself` | No | `20` | Paid requests a day for the schedule. Enough for one an hour while the board is awake, so the schedule only skips a turn when somebody sets it to come more often |

### UI-editable config (stored in controller's `automation_config_path`)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Whether the automation fires on its random interval |
| `ttl_minutes` | int | `10` | How long to display the frame before yielding |
| `should_expire` | bool | `true` | If `true`, frame is dropped after TTL rather than added to fallback |
| `frequency_min_minutes` | int | `120` | Minimum minutes between random fires |
| `frequency_max_minutes` | int | `480` | Maximum minutes between random fires |

### Art prompt bundles file

The bundles file is a YAML list. Each entry is a "bundle" that provides a subject for pixel art generation. On each random fire, the app picks one bundle at random.

**File format:**

```yaml
# Simple subject-only bundles:
- subject: "a sunset over the ocean"
- subject: "a cat sleeping on a keyboard"

# Bundle with HA entity context for data-driven art:
- subject: "weather-inspired pixel art"
  entities:
    - entity_id: "weather.forecast_home"
      description: "current weather condition and temperature"
```

**Hot-reload behavior:** The file is read fresh on every fire. You can edit it at any time — changes take effect on the next fire without restarting AppDaemon.

**Error handling:**
- If the file doesn't exist or can't be parsed, a WARNING is logged and the app goes on without it.
- Individual malformed entries (missing `subject` key, not a dict) are skipped with a WARNING; valid entries in the same file still work.

**How entity context works:** When a bundle has `entities`, the app resolves their current HA state values and hands them to the model beside the topic. The LLM then uses this context to create more relevant art (e.g., sunny weather → warm colors, rainy → cool colors).

**Paths:**
- Dev: `/mnt/cephfs-hdd/misc/hass-media/vestaboard/art-prompt-bundles.yaml`
- Prod: `/media/vestaboard/art-prompt-bundles.yaml`

A seed file with examples is provided at `vestaboard_apps/seed-bundles/art-prompt-bundles.yaml`.

### YAML example

```yaml
art_generated_by_ai:
  module: vestaboard_apps.automations.ai_art_generator.ai_art_generator_app
  class: AiArtGeneratorApp
  disable: true
  ai_provider_conf:
    simple_text: openai-board-pictures
    multimodal: openai-board-pictures
  ai_fallback_conf:
    simple_text: openai-default
    multimodal: openai-default
  art_prompt_bundles_path: /media/vestaboard/art-prompt-bundles.yaml
  ai_state_path: /media/vestaboard/ai-pictures.json
  ai_spending_path: /media/vestaboard/ai-spending.json
```

## Manual setup required

- An AI provider must be configured in `providers/ai_providers/model_settings/` with a bundle name matching `ai_provider_conf.simple_text` (e.g. `openai-board-pictures`).
- The corresponding API key env var (`OPENAPI_TOKEN` for OpenAI) must be available in the runtime environment.
- The art prompt bundles file must be placed at the configured `art_prompt_bundles_path`. It may be absent.

## Choosing the model

`appdaemon/tests/integration-tests/vestaboard_ai_comparison.py` asks several models for the same twelve messages and pictures, and writes one page with the results side by side, how many of them were usable, the cost and the time. It is paid, so it is off unless `RUN_VESTABOARD_AI_COMPARISON=1`, and it stops at a dollar limit.

It ran once, on 24 December 2026, with three models in six settings for twelve wishes. Each drew something usable for every wish. "Known at once" is what the second look said.

| Model | Cost of one | Usual time | Known at once |
|---|---|---|---|
| gpt-6.1-terra high | 1.58 cents | 42 s | 12 of 12 |
| gpt-6.2-sol medium | 1.29 cents | 16 s | 11 of 11 |
| gpt-6.1-terra medium | 0.94 cents | 24 s | 10 of 12 |
| **gpt-6.2-sol low** (chosen) | 0.74 cents | 10 s | 12 of 12 |
| gpt-6.1-terra low | 0.56 cents | 13 s | 10 of 12 |
| gpt-image-2.6-flare, its image reduced to flaps | 2.10 cents | 4 s | not asked; pizza, horse and soccer player were hard to recognize |

Tall animals were the weak spot of all of them: a horse looked like a dachshund, and an elephant had no clear trunk. The instructions got two sentences for them. A check on the same day with a horse, an elephant, a giraffe, a cow, a soccer player and a fire truck gave six pictures that were known at once, for 0.76 cents and 10 s each.

That check is `VESTABOARD_AI_CHECK=1`. It asks only the installed model for those six, for about 5 cents. Use it after a change of the instructions.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller` — must be running and listening for events before this app starts. Registration happens via HA events; no AppDaemon `dependencies:` entry is needed. The app also listens for `vestaboard_controller_ready` and re-registers automatically if the controller restarts.
- **Downstream**: None.
