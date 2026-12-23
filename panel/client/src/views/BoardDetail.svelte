<script lang="ts">
  import { readBoard, serial, type Ask, type BoardRead } from '../core/board-actions.ts'
  import { boardDetail, boardTime } from '../core/board-detail.ts'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import BoardFrame from './BoardFrame.svelte'

  let { frame, raw, now, offline, more }: {
    frame?: string; raw: unknown; now: number; offline: boolean; more: () => void
  } = $props()
  const report = $derived(boardDetail(raw))
  const scheduled = $derived(report.scheduled?.filter(event => event.at > now))
  let expanded = $state(true)

  // The session this sheet was opened in. A viewer has none, and a later session is never used here,
  // so the sheet stays read only until it is opened again.
  const epoch = import.meta.env.VITE_PANEL_CONTROLS === '1' ? cardEpoch() : undefined
  const ask: Ask | undefined = import.meta.env.VITE_PANEL_CONTROLS !== '1' || epoch === undefined
    ? undefined : serial(body => cardRequest('board', epoch, body))
  let first = $state.raw<BoardRead | undefined>()
  let Studio = $state.raw<typeof import('./BoardStudio.svelte').default>()
  let tab = $state.raw('')
  const tabs = $derived(first ? [
    ['', 'Status', true], ['message', 'Message', first.can('send')], ['art', 'Artwork', first.can('send')], ['library', 'Library', first.can('library')],
    ['ai', 'AI', first.can('art') || first.can('message')], ['schedule', 'Schedule', first.can('schedule')],
  ].filter(row => row[2]) as [string, string, boolean][] : [])
  $effect(() => {
    let open = true
    void ask?.({ op: 'read' }).then(raw => { if (open) first = readBoard(raw) }, () => {})
    return () => { open = false }
  })
  function choose(next: string) {
    tab = next
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && next && !Studio) void import('./BoardStudio.svelte').then(module => Studio = module.default, () => tab = '')
  }
</script>

{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && tabs.length}
  <div class="tabs" role="group" aria-label="Board" data-testid="board-tabs">
    {#each tabs as [id, label] (id)}
      <button type="button" class="chip" aria-pressed={tab === id} onclick={() => choose(id)}>{label}</button>
    {/each}
  </div>
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first && Studio}
  <div class="controls" hidden={!tab}><Studio {ask} {first} {tab} {offline} {now} source={report.source} /></div>
{/if}
{#if !tab || !Studio}
<div class="board-panel" data-testid="board-detail">
  <section class="card stack preview">
    <div class="row">
      <h2 class="grow">{offline ? 'Last reported frame' : 'Controller preview'}</h2>
      <button type="button" class="chip tint" data-testid="board-info" onclick={more}>More info</button>
    </div>
    {#if frame}
      <BoardFrame {frame} />
    {:else}
      <p class="grow muted">No frame available</p>
    {/if}
    <div class="line">
      <div><p class="muted">Source</p><h2>{report.source ?? 'Unavailable'}</h2></div>
      <div data-testid="board-ttl">
        <p class="muted">TTL</p>
        <p>{boardTime(report.expires, now, offline) || 'No expiry reported'}</p>
      </div>
    </div>
    {#if report.sleep}<p class="warn">{report.sleep}</p>{/if}
  </section>
  <section class="card stack">
    <button type="button" class="chip tint" data-testid="board-queue" aria-expanded={expanded}
      disabled={!report.sequence?.length && !scheduled?.length}
      onclick={() => expanded = !expanded}>
      Queue status {report.sequence && scheduled ? '· ' + (report.sequence.length + scheduled.length) : ''}
      <span class="grow"></span>{expanded ? 'Collapse' : 'Expand'}
    </button>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="scroll" tabindex="0" role="region" aria-label="Upcoming frames" data-testid="board-schedule">
      {#each [report.sequence, scheduled] as rows, lane (lane)}
        <h2>{lane ? 'Upcoming automations' : 'Up next'}</h2>
        {#each (expanded ? rows : []) ?? [] as slot, index (index)}
          <div class="unit">
            <div class="grow">
              <p>{slot.source}</p>
              <p class="muted">{slot.zone ? (index + 1) + ' · ' + slot.zone + ' · ' : ''}{boardTime(slot.at, now, offline, !!slot.zone)}</p>
            </div>
          </div>
        {:else}
          <p class="muted">{rows?.[0]?.source ?? (!rows ? 'Unavailable' : lane ? 'Nothing scheduled' : 'Nothing queued')}</p>
        {/each}
      {/each}
    </div>
  </section>
</div>
{/if}

<style>
  .tabs { display: flex; flex: none; flex-wrap: wrap; gap: 10px; }
  .tabs .chip[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); }
  .controls { flex: 1; display: flex; flex-direction: column; gap: var(--gap); min-height: 0; }
  .controls[hidden] { display: none; }
  .board-panel {
    flex: 1;
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1.45fr) minmax(370px, 1fr);
    gap: var(--gap);
    min-height: 0;
  }
  .preview :global(.vb) { container-type: size; flex: 1; min-height: 0; }
  .chip { min-height: 52px; }
  .line > div:last-child { text-align: right; }
  .muted { font: var(--detail); }
  .warn { border-radius: var(--control); padding: 8px 14px; }
  .scroll h2 { margin: 8px 0; color: var(--primary); }
  @media (max-height: 800px) {
    .card { padding: 12px; gap: 8px; }
    h2, .line { font: var(--label); }
  }
  @media (max-width: 860px) {
    .board-panel { grid-template: 420px 380px / 1fr; overflow-y: auto; }
  }
</style>
