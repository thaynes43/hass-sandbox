<script module lang="ts">
  /** What this display may open, in the order a frame is made, kept and scheduled. `cut` starts a new group. */
  export const boardTabs = (can: (grant: string) => boolean) => ([
    ['', 'Now', true], ['message', 'Message', can('send'), 'cut'], ['art', 'Artwork', can('send')],
    ['ai', 'AI', can('art') || can('message')], ['library', 'Library', can('library'), 'cut'], ['schedule', 'Automations', can('schedule')],
  ] as [string, string, boolean, string?][]).filter(row => row[2])
</script>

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
  let failed = $state.raw(false)
  let open = true
  const tabs = $derived(first ? boardTabs(first.can) : [])
  function load() {
    failed = false
    void ask?.({ op: 'read' }).then(raw => {
      if (open) failed = !(first = readBoard(raw))
    }, () => failed = open)
  }
  $effect(() => {
    load()
    return () => { open = false }
  })
  function choose(next: string) {
    tab = next
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && next && !Studio) void import('./BoardStudio.svelte').then(module => Studio = module.default, () => tab = '')
  }
</script>

{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && tabs.length}
  <div class="tabs">
    <div class="tabs grow" role="group" aria-label="Board" data-testid="board-tabs">
      {#each tabs as [id, label, , cut] (id)}
        <button type="button" class="chip {cut}" aria-pressed={tab === id} onclick={() => choose(id)}>{label}</button>
      {/each}
    </div>
    {#if tab}
      <button type="button" class="live" aria-label="Back to what is on the board now" data-testid="board-live" onclick={() => choose('')}>
        <span class="grow"><span class="ell name">{report.source ?? 'Unavailable'}</span><span class="ell">{offline ? 'Last reported' : report.sleep || 'On the board now'}</span></span>
        {#if frame}<BoardFrame {frame} />{/if}
      </button>
    {/if}
  </div>
{:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && failed}
  <div class="tabs" role="status"><p>Board controls did not load. This view is read only.</p><button type="button" class="chip" onclick={load}>Try again</button></div>
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first && Studio}
  <div class="controls" hidden={!tab}><Studio {ask} {first} {tab} {offline} {now} source={report.source} go={choose} /></div>
{/if}
{#if !tab || !Studio}
<div class="board-panel" data-testid="board-detail">
  <section class="card stack preview">
    <div class="row">
      <div class="grow"><p class="muted">{offline ? 'Last reported frame' : 'On the board now'}</p><h2 class="ell">{report.source ?? 'Unavailable'}</h2></div>
      <div class="end" data-testid="board-ttl"><p class="muted">Until</p><p>{boardTime(report.expires, now, offline) || 'No expiry reported'}</p></div>
    </div>
    {#if frame}
      <BoardFrame {frame} />
    {:else}
      <p class="grow muted">No frame available</p>
    {/if}
    <div class="row">
      {#if report.sleep}<p class="warn">{report.sleep}</p>{/if}
      <span class="grow"></span>
      <button type="button" class="chip" data-testid="board-info" onclick={more}>More info</button>
    </div>
  </section>
  <section class="card stack">
    <button type="button" class="chip" data-testid="board-queue" aria-expanded={expanded}
      disabled={!report.sequence?.length && !scheduled?.length}
      onclick={() => expanded = !expanded}>
      <span class="grow">Queue {report.sequence && scheduled ? '· ' + (report.sequence.length + scheduled.length) : ''}</span>{expanded ? 'Show less' : 'Show all'}
    </button>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="scroll" tabindex="0" role="region" aria-label="Upcoming frames" data-testid="board-schedule">
      {#each [report.sequence, scheduled] as rows, lane (lane)}
        <h2>{lane ? 'Upcoming automations' : 'Up next'}</h2>
        {#each (expanded ? rows : []) ?? [] as slot, index (index)}
          <div class="unit">
            <div class="grow">
              <p>{slot.source}</p>
              <p class="muted">{[slot.zone && index + 1, slot.zone, boardTime(slot.at, now, offline, !!slot.zone)].filter(Boolean).join(' · ')}</p>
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
  .tabs { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 6px; }
  .chip { min-height: 48px; padding: 0 16px; background: var(--high); font: 500 16px/20px var(--font); }
  .chip[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); }
  .cut { margin-left: 14px; }
  .live { display: flex; align-items: center; gap: 10px; width: 290px; min-height: 52px; font: 400 14px/18px var(--font); text-align: right; }
  .live .ell { display: block; }
  .live .name { font: 600 16px/20px var(--font); }
  .live :global(.vb) { width: 118px; }
  .controls { flex: 1; display: flex; flex-direction: column; gap: 8px; min-height: 0; }
  .controls[hidden] { display: none; }
  .board-panel { flex: 1; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1.7fr) minmax(320px, 1fr); gap: var(--gap); min-height: 0; }
  .card { padding: 14px; gap: 10px; }
  .preview :global(.vb) { container-type: size; flex: 1; min-height: 0; }
  .end { text-align: right; }
  h2 { font: 600 19px/24px var(--font); }
  p { font: 500 16px/20px var(--font); }
  .muted { font: 400 14px/18px var(--font); }
  .warn { border-radius: var(--control); padding: 6px 12px; }
  .unit { min-height: 52px; }
  .scroll { flex: 1; min-height: 0; }
  .scroll h2 { margin: 6px 0; font: 600 16px/20px var(--font); color: var(--primary); }
  @media (max-width: 860px) {
    .board-panel { grid-template: 420px 380px / 1fr; overflow-y: auto; }
  }
</style>
