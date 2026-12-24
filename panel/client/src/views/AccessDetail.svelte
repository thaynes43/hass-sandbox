<script lang="ts">
  import { untrack, type Snippet } from 'svelte'
  import { cameraDemand, garageCamera } from '../core/camera-demand.ts'
  import { session, themeOpen, view } from '../shell/runtime.ts'
  import EntryControls from './EntryControls.svelte'
  import Facts from './Facts.svelte'
  import Icon from '../shell/Icon.svelte'
  import Lost from '../shell/Lost.svelte'
  import { accessSheet, doorTime, surface, type AccessTile } from '../core/access-sheet.ts'
  import { garageName } from '../core/access-view.ts'
  import type { Entry } from '../core/view-model.ts'

  // The status of each lock, garage door and door sensor, and every other entry as reported.
  let { entries, now, group, epoch, adjustments }: { entries: readonly Entry[]; now: number; group: 'garage' | 'locks'; epoch: number | null; adjustments?: Snippet<[Entry]> } = $props()

  const live = session.state
  // The picture keeps its place and its size while the connection is lost.
  const camera = $derived(group === 'garage' && $view.viewId === 'home'
    ? garageCamera($view.byGroup.cameras ?? []) : undefined)
  // Load the preview once, not again for each reading. A lost connection needs no second one. If its file
  // fails, its place says so and offers another try, as a sheet does.
  const watching = $derived(!!camera && !!epoch)
  let CameraDetail = $state.raw<typeof import('./CameraDetail.svelte').default>()
  let cameraFailed = $state.raw(false)
  $effect(() => {
    if (!watching || untrack(() => CameraDetail)) return
    cameraFailed = false
    void import('./CameraDetail.svelte').then(module => CameraDetail = module.default, () => cameraFailed = true)
  })
  const access = $derived(accessSheet(entries, now))
  const doors = $derived(group === 'garage' && !adjustments && entries.length > 0 && entries.length <= 2 && entries.every(e => e.kind === 'cover'))

  const locks = $derived(access.tiles.filter(tile => tile.entry.kind === 'lock'))
  const others = $derived(access.tiles.filter(tile => tile.entry.kind !== 'lock'))
  const split = $derived(group === 'locks' && locks.length > 1 && others.length > 0 && others.length < 5)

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

{#snippet card(tile: AccessTile)}
  {@const contact = tile.entry.kind === 'binary_sensor' && tile.entry.attributes.device_class === 'door'}
  {@const position = tile.rows.find(([key]) => key === 'Position')?.[1]}
  {@const about = [doorTime(tile, now), position && tile.status !== 'closed' && !tile.entry.gone && position + ' open'].filter(Boolean).join(' · ')}
  <article
    class="card fact access-card {surface(tile)}"
    data-testid="detail-{tile.entry.key}"
    data-tone={tile.tone}
    data-status={tile.status}
    class:gone={tile.entry.gone}
  >
    <div class="access-heading">
      <span class="access-symbol" class:busy={tile.status === 'moving'} aria-hidden="true">
        <Icon name={symbol(tile)} />
      </span>
      <div>
        {#if doors}
          <h2>{garageName(tile.entry)}</h2>
        {:else if contact}
          <h2>{tile.entry.label.replace(/\s+USL Entry Contact$/i, '')}</h2>
        {:else}
          <h2>{tile.entry.label}</h2>
        {/if}
        {#if tile.note}<p class="muted">Reported note</p>{/if}
        <p class="{tile.note ? 'full' : 'big'}">{tile.value}</p>
        {#if doors}
          <!-- On a display with keys this line stands above them. -->
          {#if import.meta.env.VITE_PANEL_CONTROLS !== '1'}<p>{about}</p>{/if}
        {:else}
          {#each contact ? [] : supporting(tile) as line (line)}
            <p class:muted={!tile.flag}>{line}</p>
          {/each}
        {/if}
      </div>
    </div>
    {#if !doors}
      <Facts rows={contact || (tile.entry.kind === 'cover' && tile.entry.attributes.device_class === 'garage')
        ? tile.rows.filter(([key]) => key !== 'Type') : tile.rows} muted={!tile.flag} />
      {@render adjustments?.(tile.entry)}
    {/if}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (tile.entry.kind === 'lock' || tile.entry.kind === 'cover')}
      <EntryControls entry={tile.entry} about={about || (tile.entry.gone ? '' : tile.value)} />
    {/if}
  </article>
{/snippet}

<div class="sheets access-sheets" class:single={entries.length < 2} class:watch={doors && !!camera} class:split data-testid="access-detail" data-group={group}>
  {#if !doors && access.counts.length > 0}
    <p class="row empty" data-testid="access-summary">
      {#each access.counts as count (count.status)}
        <span class="{count.flag ? `tag ${count.status === 'moving' ? 'busy' : count.flag}` : 'title'}" data-status={count.status}>{count.text}</span>
      {/each}
    </p>
  {/if}
  {#if split}
    <!-- The locks take the room. What only reports stands beside them. -->
    <div class="tiles">{#each locks as tile (tile.entry.key)}{@render card(tile)}{/each}</div>
    <div class="tiles beside">{#each others as tile (tile.entry.key)}{@render card(tile)}{/each}</div>
  {:else}
    {#each access.tiles as tile (tile.entry.key)}
      {@render card(tile)}
    {:else}
      <p class="card muted">This is no longer reported.</p>
    {/each}
  {/if}
  {#if camera}
    <div class="garage-camera" data-testid="garage-camera">
      {#if CameraDetail}
        <CameraDetail inline entries={[camera]} {epoch} demand={cameraDemand([camera], $live, epoch, !$themeOpen)} />
      {:else if cameraFailed}
        <Lost label="The picture" lost={true} />
      {:else}
        <p class:wait={epoch} role="status">{epoch ? 'Opening camera…' : 'Preview unavailable'}</p>
      {/if}
    </div>
  {/if}
</div>

<style>
  .access-sheets {
    --entry-text: clamp(16px, 2.1vh, 22px);
    --entry-tap: clamp(48px, 6.6vh, 72px);
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
    grid-auto-rows: minmax(max-content, clamp(140px, 42vh, 460px));
    align-items: stretch;
  }
  .access-sheets:has(> .empty) { grid-template-rows: max-content; }
  .access-sheets.single { grid-template-columns: 1fr; }
  .access-sheets > .empty { flex-wrap: wrap; }
  .access-sheets .tag { font: 500 var(--entry-text)/1.3 var(--font); }
  .access-sheets.split {
    grid-template: max-content minmax(max-content, 1fr) / minmax(0, 2fr) minmax(0, 1fr);
    align-content: stretch;
  }
  .tiles { display: grid; grid-template-columns: 1fr 1fr; grid-auto-rows: minmax(max-content, 1fr); gap: var(--gap); }
  .beside { grid-template-columns: 1fr; }
  .garage-camera {
    grid-area: 1 / 1 / 3 / 2;
    display: flex;
    justify-content: center;
    align-items: center;
    width: 100%;
    aspect-ratio: 16 / 9;
    min-height: 330px;
    border-radius: var(--card);
    overflow: hidden;
    background: var(--canvas);
    color: var(--muted);
  }
  .access-sheets.watch {
    grid-template-columns: minmax(0, 1.9fr) minmax(320px, 1fr);
    grid-template-rows: repeat(2, minmax(max-content, 1fr));
  }
  .watch .access-card { grid-column: 2; }
  .watch.single .access-card { grid-row: 1 / 3; }
  @media (max-width: 760px) {
    .access-sheets.watch, .access-sheets.split { grid-template: auto / 1fr; }
    .garage-camera { grid-area: 1 / 1; min-height: 0; }
    .watch .access-card, .watch.single .access-card { grid-area: auto; }
  }
  .access-card {
    --access-accent: var(--muted);
    --entry-push: auto; /* In a tall tile the buttons keep to its foot. */
    gap: 4px;
    padding: clamp(12px, 2.2vh, 24px);
    font: 400 var(--entry-text)/1.25 var(--font);
    color: var(--ink);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 45%, transparent);
  }
  .access-card[data-status='locked'], .access-card[data-status='closed'] { --access-accent: var(--ok); }
  .access-card.moving { --access-accent: var(--ink); background: color-mix(in srgb, var(--moving) 45%, var(--surface)); }
  .access-card.warn { --access-accent: var(--on-attention); background: color-mix(in srgb, var(--attention) 42%, var(--surface)); }
  .access-card.fail { --access-accent: var(--on-error); background: color-mix(in srgb, var(--error) 50%, var(--surface)); }
  /* A palette with solid faults fills a failed door with its error color, and every word on it is on-error. */
  @container style(--faults: solid) {
    .access-card.fail { background: var(--error); color: var(--on-error); box-shadow: none; }
    .access-card.fail .muted { color: inherit; }
    .access-card.fail .access-symbol { background: color-mix(in srgb, var(--on-error) 16%, transparent); }
  }
  .access-heading { display: flex; gap: 0.9em; min-width: 0; }
  .access-heading > div { min-width: 0; }
  .access-heading h2 { font: 500 1.15em/1.2 var(--font); }
  .access-symbol {
    display: grid;
    place-items: center;
    flex: none;
    width: 5em;
    height: 5em;
    border-radius: var(--card);
    color: var(--access-accent);
    background: color-mix(in srgb, var(--access-accent) 10%, var(--surface));
  }
  .access-card .big { font: 500 2.3em/1.2 var(--font); color: var(--access-accent); }
  .beside .access-card { justify-content: center; }
</style>
