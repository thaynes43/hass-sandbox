# Immich Fetcher

Periodically fetches photos from an [Immich](https://immich.app/) photo library and writes preview JPEGs to disk. Supports dynamic filter configuration from a dashboard card with persistent storage across restarts.

## How it works

1. On startup, provisions a relay script and a status sensor in HA.
2. Connects to the Immich API, caches people and album metadata.
3. Runs a fetch cycle on a configurable interval (default 60 min).
4. Each cycle applies the active filter (all_photos, search, or album), downloads photos, and writes them to `output_dir`. New photos get temporary names (`.photo_0000.jpg.tmp`) until all of them are written, and only then replace those of the last cycle. If none can be downloaded, the old ones stay and the status is `error`.
5. Rotates through configured filters automatically; skips empty filters gracefully. Filters can be paused from the card (`paused: true`) — the rotation skips them until resumed, so a collection of filters can be kept configured with only some enabled. An explicit per-filter "fetch now" still works on a paused filter. If every filter is paused, the cycle idles without fetching. When a config save pauses the filter currently on display (or resumes one while the display sits on a paused filter), the app immediately fetches the next unpaused filter instead of waiting for the timer.
6. Publishes status (last fetch, next fetch, active filter, people/albums available) via a virtual sensor.

`output_dir` is on a network share. Photos are written outside AppDaemon's event loop, for two minutes at the most. When the share does not answer by then, the app logs one warning, publishes the status `error` and keeps the filter's turn. No other fetch starts until that write has come back. The first fetch after that works as usual. If the share stops after the last photo is written, while they replace the old ones, the new photos still appear when it answers, but `immich_fetcher_batch_ready` comes only with the next fetch.

When the share does not answer at a restart of AppDaemon, the app logs one warning, waits, and starts by itself with the saved config when it answers. Until then it publishes no sensor. A config saved from the card in that time is stored afterwards. A "fetch now" or a switch to another filter is carried out only when it is younger than two minutes. A config file that is there and cannot be understood is kept as `config.json.damaged`, and the app starts with the defaults from `apps.yaml`.

## Dependencies

- `providers.photo_providers.ImmichDataProvider` — photo source abstraction
- `providers.ha_provisioner.HAProvisioner` — HA entity provisioning
- `providers.secrets.resolve_secret()` — credential resolution
- `providers.file_worker.FileWorker` — writes the photos off AppDaemon's event loop, with a time limit
- `providers.late_start.LateStart` — reads the saved config without holding up the other apps

## Self-provisioned entities

| Entity | Type | Purpose |
|--------|------|---------|
| `sensor.immich_fetcher_status` | Virtual sensor | Fetch status, filters, people/albums metadata |
| `script.immich_fetcher_relay` | Script | Card-to-AppDaemon relay for dashboard commands |

## Associated card

`immich-fetcher-card.js` — Lovelace card for filter editing (including per-filter pause/resume), manual refresh, metadata viewing.

### Birthdays and holidays across years

Choose **All Photos**, add the person under **People**, then add a range under **On these days · every year**. Choose the birthday's month and day and leave **Through** empty for a single day. A search query is optional only when using All Photos; **Search** requires a query and can also be combined with people and recurring dates.

Add more ranges to include several holidays. December 24 through December 25 includes Christmas Eve and Christmas Day. Ranges include both endpoints, may cross New Year, and match any year. February 29 matches photos taken on leap day. Existing **Taken After / Before** limits remain optional and further restrict the years/dates that can match.

```json
{
  "name": "Holiday memories",
  "selection": "all_photos",
  "people": ["A person from Immich"],
  "recurring_date_ranges": [
    {"start": "12-24", "end": "12-25"},
    {"start": "07-04"}
  ]
}
```

Recurring dates use the photo's local capture date from Immich, falling back to its creation date when unavailable. Date-only Taken After / Before limits include the entire local day; saved limits that include a time retain their exact timestamp. Matching happens before the batch is sampled, so rare dates are not lost by filtering a small random batch. People, location, favorites, and date criteria also apply to album selections.

The card disables Save for invalid filters and shows the reason beside the filter. It keeps edits until AppDaemon confirms that validation and persistence succeeded. Backend failures leave the previous configuration active and the edits available to correct or retry. Fetching an individual filter requires saving its edits first.

Save replies are published on `sensor.immich_fetcher_status` as `config_save_status` (`idle`, `saved`, `error`), `config_save_error`, and `config_save_request_id`. The card sends a unique `request_id` with `update_config` and only treats the corresponding successful reply as a completed save.

## Config (apps.yaml)

### Required

```yaml
immich_fetcher:
  module: immich_fetcher.immich_fetcher_app
  class: ImmichFetcherApp
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  immich_url_env: IMMICH_URL
  immich_api_key_env: IMMICH_API_KEY
```

### Optional (with defaults)

| Key | Default | Description |
|-----|---------|-------------|
| `output_dir` | `/media/immich-photos` | Directory for downloaded photos |
| `config_file` | `/media/immich-fetcher/config.json` | Persisted config JSON path |
| `update_interval_minutes` | `60` | Fetch frequency |
| `num_photos` | `10` | Photos per fetch |
| `download_quality` | `preview` | `preview`, `fullsize`, or `original` |
| `default_filters` | `[]` | Array of PhotoFilter objects |

## Manual setup

- Immich server must be accessible from the AppDaemon pod/host.
- `IMMICH_API_KEY` env var must be set (Kubernetes ExternalSecret or `.env`).

## Downstream consumers

- `photo_frame_viewer` reads photos from `output_dir` to display on dashboards.
