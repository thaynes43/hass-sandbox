<script lang="ts">
  import type { Snippet } from 'svelte'
  import { cameraDemand, garageCamera } from '../core/camera-demand.ts'
  import { session, themeOpen, view } from '../shell/runtime.ts'
  import EntryControls from './EntryControls.svelte'
  import Facts from './Facts.svelte'
  import Icon from '../shell/Icon.svelte'
  import { accessSheet, doorTime, type AccessTile } from '../core/access-sheet.ts'
  import { garageName } from '../core/access-view.ts'
  import type { Entry } from '../core/view-model.ts'

  // The status of each lock, garage door and door sensor, and every other entry as reported.
  let { entries, now, group, epoch, adjustments }: { entries: readonly Entry[]; now: number; group: 'garage' | 'locks'; epoch?: number | null; adjustments?: Snippet<[Entry]> } = $props()

  const live = session.state
  const camera = $derived(group === 'garage' && epoch && $view.viewId === 'home'
    ? garageCamera($view.byGroup.cameras ?? []) : undefined)
  // Load the preview once for as long as it stays on screen, not again for each reading.
  const watching = $derived(!!camera && !!epoch)
  let CameraDetail = $state.raw<typeof import('./CameraDetail.svelte').default>()
  let cameraFailed = $state.raw(false)
  $effect(() => {
    if (!watching) return
    let active = true
    void import('./CameraDetail.svelte').then(module => { if (active) CameraDetail = module.default },
      () => { if (active) cameraFailed = true })
    return () => {
      active = false
      CameraDetail = undefined
      cameraFailed = false
    }
  })
  const access = $derived(accessSheet(entries, now))
  const doors = $derived(group === 'garage' && !adjustments && entries.length > 0 && entries.length <= 2 && entries.every(e => e.kind === 'cover'))

  function symbol({ entry, status }: AccessTile): string {
    if (status === 'unavailable') return 'access-unavailable'
    if (status === 'unknown') return 'access-unknown'
    if (status === 'jammed' || status === 'failed') return 'alert'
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

<div class="sheets access-sheets" class:single={entries.length < 2} class:watch={doors && !!camera} data-testid="access-detail" data-group={group}>
  {#if !doors && access.counts.length > 0}
    <p class="row empty" data-testid="access-summary">
      {#each access.counts as count (count.status)}
        <span class={count.flag ? `tag ${count.flag}` : 'title'} data-status={count.status}>{count.text}</span>
      {/each}
    </p>
  {/if}
  {#each access.tiles as tile (tile.entry.key)}
    {@const contact = tile.entry.kind === 'binary_sensor' && tile.entry.attributes.device_class === 'door'}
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
        {#if doors}
          {@const position = tile.rows.find(([key]) => key === 'Position')?.[1]}
          <div>
            <h2>{garageName(tile.entry)}</h2>
            <p><span class="big">{tile.value}</span> {doorTime(tile, now)}{position ? ' · ' + position : ''}</p>
          </div>
        {:else if contact}
          <h2>{tile.entry.label.replace(/\s+USL Entry Contact$/i, '')}</h2>
        {:else}
          <h2>{tile.entry.label}</h2>
        {/if}
      </div>
      {#if !doors}
        <div class="reading-lines">
          {#if tile.note}<p class="muted">Reported note</p>{/if}
          <p class={tile.note ? 'full' : 'big'}>{tile.value}</p>
          {#each contact ? [] : supporting(tile) as line (line)}
            <p class:muted={!tile.flag}>{line}</p>
          {/each}
        </div>
        <Facts rows={contact || (tile.entry.kind === 'cover' && tile.entry.attributes.device_class === 'garage')
          ? tile.rows.filter(([key]) => key !== 'Type') : tile.rows} muted={!tile.flag} />
        {@render adjustments?.(tile.entry)}
      {/if}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (tile.entry.kind === 'lock' || tile.entry.kind === 'cover')}
        <EntryControls entry={tile.entry} />
      {/if}
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
  {#if camera && epoch}
    <div class="garage-camera" data-testid="garage-camera">
      {#if CameraDetail}
        <CameraDetail inline entries={[camera]} {epoch} demand={cameraDemand([camera], $live, epoch, !$themeOpen)} />
      {:else}
        <p role="status">{cameraFailed ? 'Preview unavailable' : 'Opening camera…'}</p>
      {/if}
    </div>
  {/if}
</div>

<style>
  .access-sheets {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
    grid-auto-rows: max-content;
    align-items: stretch;
  }
  .access-sheets.single { grid-template-columns: 1fr; }
  .access-sheets > .empty { flex-wrap: wrap; }
  .access-sheets[data-group='locks'] {
    display: flex;
    flex-wrap: wrap;
  }
  .access-sheets[data-group='locks'] .empty { width: 100%; }
  .access-sheets[data-group='locks'] .access-card {
    flex: 1 0 max(230px, 25% - var(--gap));
  }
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
  .access-sheets.watch {
    grid-template-columns: minmax(0, 1.9fr) minmax(320px, 1fr);
    grid-template-rows: repeat(2, minmax(max-content, 1fr));
  }
  .watch .garage-camera {
    grid-area: 1 / 1 / 3 / 2;
    width: 100%;
    aspect-ratio: 16 / 9;
    min-height: 330px;
  }
  .watch .access-card { grid-column: 2; }
  .watch.single .access-card { grid-row: 1 / 3; }
  @media (max-width: 760px) {
    .access-sheets.watch { grid-template-columns: 1fr; grid-template-rows: auto; }
    .watch .garage-camera { grid-area: 1 / 1; min-height: 0; }
    .watch .access-card, .watch.single .access-card { grid-area: auto; }
  }
  .access-card {
    --access-accent: var(--muted);
    gap: 4px;
    padding: clamp(12px, 1.4vh, 20px);
    font: 400 clamp(15px, 1.6vh, 18px)/1.25 var(--font);
    background: var(--surface);
    color: var(--ink);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 45%, transparent);
  }
  .access-card[data-status='locked'], .access-card[data-status='closed'] { --access-accent: var(--primary); }
  .access-card.warn { --access-accent: var(--on-attention); background: color-mix(in srgb, var(--attention) 42%, var(--surface)); }
  .access-card.fail { --access-accent: var(--on-error); background: color-mix(in srgb, var(--error) 50%, var(--surface)); }
  .access-heading { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .reading-lines, .watch .access-heading { flex: 1; }
  .access-heading h2 { min-width: 0; font: 500 1.23em/1.2 var(--font); }
  .access-symbol {
    display: grid;
    place-items: center;
    flex: none;
    width: 42px;
    height: 42px;
    border-radius: var(--card);
    color: var(--access-accent);
    background: color-mix(in srgb, var(--access-accent) 10%, var(--surface));
  }
  .access-card .big { font: 500 1.1em/1.25 var(--font); color: var(--access-accent); }
</style>
