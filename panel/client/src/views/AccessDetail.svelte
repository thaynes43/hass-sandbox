<script lang="ts">
  import type { Snippet } from 'svelte'
  import { cameraDemand, garageCamera } from '../core/camera-demand.ts'
  import { session, themeOpen, view } from '../shell/runtime.ts'
  import EntryControls from './EntryControls.svelte'
  import Facts from './Facts.svelte'
  import Icon from '../shell/Icon.svelte'
  import { accessView, type AccessTile } from '../core/access-view.ts'
  import type { Entry } from '../core/view-model.ts'

  // The status of each lock, garage door and door sensor, and every other entry as reported.
  let { entries, now, group, epoch, adjustments }: { entries: readonly Entry[]; now: number; group: 'garage' | 'locks'; epoch?: number | null; adjustments?: Snippet<[Entry]> } = $props()

  const live = session.state
  const camera = $derived(group === 'garage' && epoch && $view.viewId === 'home'
    ? garageCamera($view.byGroup.cameras ?? []) : undefined)
  const access = $derived(accessView(entries, now))

  function symbol({ entry, status }: AccessTile): string {
    if (status === 'unavailable') return 'access-unavailable'
    if (status === 'unknown') return 'access-unknown'
    if (status === 'jammed') return 'alert'
    if (status === 'moving') {
      if (entry.kind === 'lock') return 'lock-moving'
      if (entry.attributes.device_class !== 'garage') return 'covers'
      return entry.state === 'opening' ? 'garage-opening' : 'garage-closing'
    }
    if (status === 'locked' || status === 'unlocked') return status === 'locked' ? 'locks' : 'lock-open'
    if (status === null) return 'access-note'
    const garage = ['garage', 'garage_door'].includes(String(entry.attributes.device_class))
    if (garage) return status === 'closed' ? 'garage' : 'garage-open'
    return status === 'closed' ? 'doors' : 'door-open'
  }

  // Keep sensor types and lock messages. A garage position already has a
  // labelled fact row, and Home identifies the lock or garage in the heading.
  function supporting(tile: AccessTile) {
    if (tile.entry.kind === 'lock') return tile.lines.filter(line => line !== 'Lock')
    if (tile.entry.kind !== 'cover' || tile.entry.attributes.device_class !== 'garage') return tile.lines
    const position = tile.rows.find(([name]) => name === 'Position')?.[1]
    return tile.lines.filter(line => line !== 'Garage door' && line !== position)
  }
</script>

<div class="sheets access-sheets" class:single={entries.length < 2} data-testid="access-detail" data-group={group}>
  {#if access.counts.length > 0}
    <p class="row empty" data-testid="access-summary">
      {#each access.counts as count (count.status)}
        <span class={count.flag ? `tag ${count.flag}` : 'title'} data-status={count.status}>{count.text}</span>
      {/each}
    </p>
  {/if}
  {#each access.tiles as tile (tile.entry.key)}
    <article
      class="card fact access-card {tile.flag}"
      data-testid="detail-{tile.entry.key}"
      data-tone={tile.tone}
      data-status={tile.status}
    >
      <div class="access-heading">
        <span class="access-symbol" aria-hidden="true">
          <Icon name={symbol(tile)} />
        </span>
        <h2>{tile.entry.label}</h2>
      </div>
      {#if tile.note}<p class="muted">Reported note</p>{/if}
      <p class={tile.note ? 'full' : 'big'}>{tile.value}</p>
      {#each supporting(tile) as line (line)}
        <p class:muted={!tile.flag}>{line}</p>
      {/each}
      <Facts rows={tile.entry.kind === 'cover' && tile.entry.attributes.device_class === 'garage'
        ? tile.rows.filter(([key]) => key !== 'Type') : tile.rows} muted={!tile.flag} />
      {@render adjustments?.(tile.entry)}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (tile.entry.kind === 'lock' || tile.entry.kind === 'cover')}
        <EntryControls entry={tile.entry} />
      {/if}
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
  {#if camera && epoch}
    <div class="garage-camera" data-testid="garage-camera">
      {#await import('./CameraDetail.svelte')}
        <p role="status">Opening camera…</p>
      {:then { default: CameraDetail }}
        <CameraDetail inline entries={[camera]} {epoch} demand={cameraDemand([camera], $live, epoch, !$themeOpen)} />
      {:catch}
        <p role="status">Preview unavailable</p>
      {/await}
    </div>
  {/if}
</div>

<style>
  .access-sheets { grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); align-items: stretch; }
  .garage-camera {
    grid-column: 1 / -1;
    display: flex;
    justify-content: center;
    align-items: center;
    min-height: 140px;
    border-radius: var(--card);
    overflow: hidden;
    background: var(--canvas);
    color: white;
  }
  .access-sheets.single { grid-template-columns: 1fr; }
  .access-sheets:has(> article:nth-last-of-type(2)):not(:has(> article:nth-last-of-type(3))) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  @media (max-width: 1450px) {
    .access-sheets:has(> article:nth-last-of-type(4)):not(:has(> article:nth-last-of-type(5))) {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .access-sheets:not(.single) .access-card { padding: 15px 18px; gap: 4px; }
    .access-sheets:not(.single) .access-heading { margin-bottom: 2px; }
    .access-sheets:not(.single) .access-symbol { width: 46px; height: 46px; }
    .access-sheets:not(.single) .access-card > .big { font-size: 32px; }
  }
  .access-sheets.single .access-card { padding: 18px 22px; gap: 6px; }
  .single .access-heading { margin-bottom: 0; }
  .single .access-symbol { width: 52px; height: 52px; }
  .access-sheets > .empty { flex-wrap: wrap; }
  .access-card {
    --access-accent: var(--muted);
    padding: clamp(18px, 2vw, 28px);
    background: var(--surface);
    color: var(--ink);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 45%, transparent);
  }
  .access-card[data-status='locked'], .access-card[data-status='closed'] { --access-accent: var(--primary); }
  .access-card.warn { --access-accent: var(--on-attention); background: color-mix(in srgb, var(--attention) 42%, var(--surface)); }
  .access-card.fail { --access-accent: var(--on-error); background: color-mix(in srgb, var(--error) 50%, var(--surface)); }
  .access-heading { display: flex; align-items: center; gap: 14px; min-width: 0; margin-bottom: 10px; }
  .access-heading h2 { min-width: 0; font: var(--title); }
  .access-symbol {
    display: grid;
    place-items: center;
    flex: none;
    width: 64px;
    height: 64px;
    border-radius: min(var(--card), 20px);
    color: var(--access-accent);
    background: color-mix(in srgb, var(--access-accent) 10%, var(--surface));
  }
  .access-card > .big { font-size: clamp(32px, 3.5vw, 48px); line-height: 1.15; color: var(--access-accent); }
</style>
