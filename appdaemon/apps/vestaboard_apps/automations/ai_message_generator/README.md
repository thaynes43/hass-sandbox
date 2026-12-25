# AI Message Generator

Vestaboard automation that has an AI write messages for the board: about an idea somebody typed, about a saved one, or about readings from the home. It writes when somebody asks, and at random times when it is enabled.

## How it works

1. `initialize()` registers with the controller by event, and again whenever `vestaboard_controller_ready` says that the controller restarted. The timer starts when the controller sends the stored settings back.
2. When the timer fires, the app picks one topic at random: an entry of `prompt_data_bundles_path`, or a saved idea that somebody has switched to run by itself. Without either it leaves the choice to the model.
3. A topic with entities gets their values at that moment.
4. The result goes to the controller as `push_automation_frame`, and the next time is scheduled.

What the AI is told is in `vestaboard_apps/_shared/ai_words.py`: the space on the board, that a quote has to be real and names its source, what fits a family, and what the board had lately. `fitted()` lays every message out like the board does. A message that fits only without its border loses the border. One that does not fit at all is refused with the number of rows it needs. A word is never cut.

## A request

`AiMaker` (`vestaboard_apps/_shared/ai_maker.py`) runs it for both AI apps, the cheapest way first:

1. **What is left** of an earlier answer about the same topic, on the same day. A paid answer brings up to four messages, so "another one" is mostly free and immediate. Results made from readings of the home are never kept.
2. **A paid request**, when today's limit allows it. The typed topic goes through OpenAI's moderation (free) before, and it reaches the model as data in its own role, never among the instructions. The answer has to follow a JSON schema. Each message is laid out for the board, checked against the latest ones and moderated. When nothing in it can be used, the app asks once more and says what was wrong, if the rest of the 5 cents covers it.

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

A request usually takes 3 seconds and 0.3 cents (measured with 12 topics on 24 December 2026), and 70 seconds at most. AppDaemon goes on working meanwhile, because the calls run in a worker thread.

### When OpenAI refuses the model

If OpenAI answers 400, 403 or 404 (it does not know the model, or does not take the schema or another parameter), the same request goes on with `ai_fallback_conf`: the model from before, asked for plain JSON with the schema in words. The log has one `ERROR` line for it, "The AI refuses ...". The refusal is free, and the 5 cents hold for the fallback too. The next request tries the chosen model again, so nothing has to be reset once the setting is right. Without `ai_fallback_conf`, such a request ends with `down`. A wrong key (401) and too many requests (429) end with `down` as well, because they would stop both models.

### Who can ask

| From | Command | Result |
|---|---|---|
| The wall panel | `ai_make`, `ai_stop`, `ai_keep_idea`, `ai_forget_idea` | Waits in `ai_studio` until somebody sends it. See the controller's README |
| The Lovelace card | `generate_ai_message` | Picks a topic like the schedule does, and goes to the board |
| The schedule | none | Goes to the board. Counts toward the automation's own share |

### Cost

`daily_limit` and `daily_limit_by_itself` count paid requests of one day, for people and for the schedule. They are separate in number: what the schedule makes takes nothing from the requests that people have. The money of the day is shared. On a normal day both schedules together spend at most about 20 cents of it. Only on a day when most requests end in a timeout, which counts at its longest, could they spend most of it. While the board sleeps, the schedule makes nothing. A request that OpenAI refuses (an HTTP error) is not counted. A timeout is, because nobody knows whether it was billed.

Money has two limits of its own (`vestaboard_apps/_shared/ai_spending.py`). Both are worked out from the tokens that OpenAI reports and the prices in `providers/ai_providers/prices.py`:

- **5 cents for one request**, whatever happens. The app limits the length of each answer so that the worst case still fits, and leaves out a second round that would not.
- **`daily_dollars` for one day**, for both AI apps together. A request reserves its 5 cents in the file before it starts and gives back the rest. A restart or two requests at once cannot pass the limit.

When the money for the day is spent, what is left of earlier answers still works. These limits and the provider settings count as they are in the YAML: what the card saves with `set_automation_config` cannot change them. The log says what each request cost and how much of the day is spent. A new model needs its price in `prices.py`. Until then it counts as the dearest one.

## Architecture

```
AiMessageGeneratorApp
  → fire_event("vestaboard_controller_command", command="register_automation")
  → run_in(random delay) → generate_frame()
  → fire_event("vestaboard_controller_command", command="update_next_fire_time")
  → fire_event("vestaboard_controller_command", command="push_automation_frame")
  → VestaboardControllerApp handles push → FrameQueue → VestaboardClient

On-demand:
  vestaboard_controller_command: generate_ai_message
  → VestaboardControllerApp._handle_generate_by_type()
  → fires vb_auto_generate (with automation_id in data)
  → AiMessageGeneratorApp._on_generate_event() → generate_frame() → push_frame()
```

## Dependencies

- `providers.ai_providers.registry` — builds `SimpleTextProvider` from capability bundle config
- `providers.vestaboard.character_encoding` — character/color code constants, `text_to_grid`
- `vestaboard_apps._shared.ai_maker.AiMaker` — the request, on top of `VestaboardAutomation`
- `vestaboard_apps._shared.ai_words`, `ai_store` — instructions and layout; ideas, latest results and count
- `vestaboard_apps._shared.template_resolver` — `resolve_entities()` for bundle entity resolution

## Self-provisioned entities

None. The controller provisions all shared entities.

## Config reference

### YAML config keys

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `module` | Yes | — | `vestaboard_apps.automations.ai_message_generator.ai_message_generator_app` |
| `class` | Yes | — | `AiMessageGeneratorApp` |
| `ai_provider_conf` | No | — | AI provider capability bundle config. Must include a `simple_text` bundle name. Its OpenAI key also serves moderation. If omitted, every request fails with `off` |
| `ai_fallback_conf` | No | — | A `simple_text` bundle with a model that is known to work, for a request that OpenAI refuses. See [When OpenAI refuses the model](#when-openai-refuses-the-model) |
| `prompt_data_bundles_path` | No | — | Absolute path to a YAML file containing prompt data bundles. The file is re-read on every fire (no caching). If omitted or the file is missing, only saved ideas are used, and without those the model chooses |
| `ai_state_path` | No | — | JSON file for the saved ideas, the latest results for each topic, and today's count. Without it they are lost at a restart. A file that cannot be read is never written over |
| `ai_spending_path` | No | — | JSON file for the dollars spent today. Name the same file in both AI apps. Without it each app counts alone and forgets at a restart. A damaged file ends the day for the AI |
| `daily_dollars` | No | `1.50` | The most that both AI apps together may spend in a day |
| `daily_limit` | No | `60` | Paid requests a day for people |
| `daily_limit_by_itself` | No | `20` | Paid requests a day for the schedule. Enough for one an hour while the board is awake, so the schedule only skips a turn when somebody sets it to come more often |

### UI-editable config (stored in controller's `automation_config_path`)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Whether the automation fires on its random interval |
| `ttl_minutes` | int | `5` | How long to display the frame before yielding |
| `should_expire` | bool | `true` | If `true`, frame is dropped after TTL rather than added to fallback |
| `frequency_min_minutes` | int | `60` | Minimum minutes between random fires |
| `frequency_max_minutes` | int | `240` | Maximum minutes between random fires |

### Prompt data bundles file

The bundles file is a YAML list. Each entry is a "bundle" that tells the LLM what to write about. On each fire, the app picks one bundle at random, resolves entity values from HA, and feeds them to the AI.

**File format:**

```yaml
# Each entry must have a 'description' key. 'entities' is optional.
- description: "What the AI should write about"
  entities:
    - entity_id: "sensor.xxx"
      description: "Human-readable label for the value"

# Topic-only bundles (no HA data) are also valid:
- description: "Write something motivational about the weekend"
```

**Hot-reload behavior:** The file is read fresh on every fire. You can edit it at any time — changes take effect on the next fire without restarting AppDaemon.

**Error handling:**
- If the file doesn't exist or can't be parsed, a WARNING is logged and the app goes on without it.
- Individual malformed entries (missing `description` key, not a dict) are skipped with a WARNING; valid entries in the same file still work.

**Best practices for adding bundles:**
- Use valid HA entity_ids that exist in your instance. Invalid entity_ids resolve to `N/A`.
- Keep descriptions concise — they become part of the LLM prompt and affect message quality.
- Test entity_ids in HA Developer Tools → States to verify they return useful values.
- A bundle with no `entities` list is valid — the LLM receives just the topic description.

**Paths:**
- Dev: `/mnt/cephfs-hdd/misc/hass-media/vestaboard/prompt-data-bundles.yaml`
- Prod: `/media/vestaboard/prompt-data-bundles.yaml`

A seed file with examples is provided at `vestaboard_apps/seed-bundles/prompt-data-bundles.yaml`.

### YAML example (basic)

```yaml
message_generated_by_ai:
  module: vestaboard_apps.automations.ai_message_generator.ai_message_generator_app
  class: AiMessageGeneratorApp
  disable: true
  ai_provider_conf:
    simple_text: openai-board-words
  ai_fallback_conf:
    simple_text: openai-default
  prompt_data_bundles_path: /media/vestaboard/prompt-data-bundles.yaml
  ai_state_path: /media/vestaboard/ai-messages.json
  ai_spending_path: /media/vestaboard/ai-spending.json
```

## Manual setup required

- An AI provider must be configured in `providers/ai_providers/model_settings/` with a bundle name matching `ai_provider_conf.simple_text` (e.g. `openai-board-words`).
- The corresponding API key env var (`OPENAPI_TOKEN` for OpenAI) must be available in the runtime environment.
- The prompt data bundles file must be placed at the configured `prompt_data_bundles_path`. It may be absent.

## Choosing the model

`appdaemon/tests/integration-tests/vestaboard_ai_comparison.py` asks several models for the same twelve messages and pictures, and writes one page with the results side by side, how many of them were usable, the cost and the time. It is paid, so it is off unless `RUN_VESTABOARD_AI_COMPARISON=1`, and it stops at a dollar limit.

It ran once, on 24 December 2026, with three models for twelve topics. All their messages fit. For a swear word, gpt-6.2-sol and gpt-6.1-terra refused, as they should, and gpt-6-luna wrote something harmless. **gpt-6.2-sol low** (0.31 cents, 3 s) was chosen because it wrote the best ones. gpt-6.1-terra low (0.18 cents, 4 s) quoted one film slightly wrong, and gpt-6-luna low (0.03 cents, 4 s) was plainer.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller` — must be running and listening for events before this app starts. Registration happens via HA events; no AppDaemon `dependencies:` entry is needed. The app also listens for `vestaboard_controller_ready` and re-registers automatically if the controller restarts.
- **Downstream**: None.
