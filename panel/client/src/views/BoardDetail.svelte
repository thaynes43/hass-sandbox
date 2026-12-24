<script module lang="ts">
  /** What this display may open, in the order a frame is made, kept and scheduled. `cut` starts a new group. */
  export const boardTabs = (can: (grant: string) => boolean) => ([
    ['', 'Now', true], ['message', 'Message', can('send'), 'cut'], ['art', 'Artwork', can('send')],
    ['ai', 'AI', can('art') || can('message')], ['library', 'Library', can('library'), 'cut'], ['schedule', 'Automations', can('schedule')],
  ] as [string, string, boolean, string?][]).filter(row => row[2])
</script>

<script lang="ts">
  import { untrack } from 'svelte'
  import { readBoard, serial, type Ask, type BoardRead } from '../core/board-actions.ts'
  import { boardDetail, boardTime } from '../core/board-detail.ts'
  import { cardRequest, link } from '../core/card-actions.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import BoardFrame from './BoardFrame.svelte'
  import FirstRead from './FirstRead.svelte'

  let { frame, note, raw, now, offline, more }: {
    frame?: string; note?: string; raw: unknown; now: number; offline: boolean; more: () => void
  } = $props()
  const report = $derived(boardDetail(raw))
  const scheduled = $derived(report.scheduled?.filter(event => event.at > now))
  let expanded = $state(true)

  // What is typed here outlives its session. Each session has a line of its own, so what still waits its turn when one
  // ends is never sent in the next, which can have the same number. A viewer has none.
  const keys = import.meta.env.VITE_PANEL_CONTROLS === '1' ? sheetKeys(link) : undefined
  const ask: Ask | undefined = $derived.by(() => {
    const own = $keys
    return import.meta.env.VITE_PANEL_CONTROLS === '1' && own ? serial(body => cardRequest('board', own === $keys ? own.epoch : NaN, body)) : undefined
  })
  /** For the editors: each request goes out in the session of its tap. The readings after a change go on in the next one. */
  const lasting: Ask = async body => untrack(() => ask!(body))
  /** Null once the gateway has said no. */
  let first = $state.raw<BoardRead | null>()
  // Whether this session has answered. Until then everything keeps its place, and nothing can be sent.
  let fresh = $derived((void ask, false))
  let Studio = $state.raw<typeof import('./BoardStudio.svelte').default>()
  let tab = $state.raw('')
  const tabs = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first ? boardTabs(first.can) : [])
  async function read() {
    const own = ask
    const next = readBoard(await lasting({ op: 'read' }))
    if (own !== ask) return
    first = next
    fresh = true
  }
  function choose(next: string) {
    tab = next
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && next && !Studio) void import('./BoardStudio.svelte').then(module => Studio = module.default, () => tab = '')
  }
</script>

<div class="board">
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && tabs.length}
  <div class="choices">
    <div class="choices grow" role="group" aria-label="Board" data-testid="board-tabs">
      {#each tabs as [id, label, , cut] (id)}
        <button type="button" class="chip {cut}" aria-pressed={tab === id} onclick={() => choose(id)}>{label}</button>
      {/each}
    </div>
    {#if tab}
      <button type="button" class="live" data-testid="board-live" onclick={() => choose('')}>
        <span class="grow"><span>{offline ? 'Last reported' : report.sleep || 'On the board now'}</span><span>{report.source ?? 'Unavailable'}</span></span>
        {#if frame}<BoardFrame {frame} />{/if}
      </button>
    {/if}
  </div>
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  {#key $keys}
    {#if $keys && !fresh}
      <!-- Another picture says that the board reports again, so nobody waits for the next try. After a no it asks quietly. -->
      {#key frame}<FirstRead what="board controls" {read} back={$keys.back || first === null} refused={() => first = null} />{/key}
    {/if}
  {/key}
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first && Studio}
  <Studio ask={lasting} {first} {tab} {offline} paused={!fresh} {now} source={report.source} go={choose} />
{/if}
{#if !(tab && Studio && tabs.length)}
<div class="board-panel" data-testid="board-detail">
  <section class="card stack preview">
    <div class="choices">
      <div class="grow"><p class="muted">{offline ? 'Last reported frame' : 'On the board now'}</p><h2 class="ell">{report.source ?? 'Unavailable'}</h2></div>
      <div class="end" data-testid="board-ttl"><p class="muted">Until</p><p>{boardTime(report.expires, now, offline) || 'No expiry reported'}</p></div>
    </div>
    <div class="hung"><BoardFrame {frame} {note} /></div>
    <div class="choices">
      {#if report.sleep && report.sleep !== note}<p class="warn">{report.sleep}</p>{/if}
      <span class="grow"></span>
      <button type="button" class="chip" data-testid="board-info" onclick={more}>More info</button>
    </div>
  </section>
  <section class="card stack">
    <button type="button" class="queue" data-testid="board-queue" aria-expanded={expanded}
      disabled={!report.sequence?.length && !scheduled?.length}
      onclick={() => expanded = !expanded}>
      <span class="grow">Queue {report.sequence && scheduled ? '· ' + (report.sequence.length + scheduled.length) : ''}</span>{!report.sequence?.length && !scheduled?.length ? '' : expanded ? 'Show less' : 'Show all'}
    </button>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="scroll" tabindex="0" role="region" aria-label="Upcoming frames" data-testid="board-schedule">
      {#each [report.sequence, scheduled] as rows, lane (lane)}
        <h2>{lane ? 'Upcoming automations' : 'Up next'}</h2>
        {#each (expanded ? rows : []) ?? [] as slot, index (index)}
          <div class="slot">
            <p>{slot.source}</p>
            <p class="muted">{[slot.zone && index + 1, slot.zone, boardTime(slot.at, now, offline, !!slot.zone)].filter(Boolean).join(' · ')}</p>
          </div>
        {:else}
          <p class="muted">{rows?.[0]?.source ?? (!rows ? 'Unavailable' : lane ? 'Nothing scheduled' : 'Nothing queued')}</p>
        {/each}
      {/each}
    </div>
  </section>
</div>
{/if}
</div>

<style>
  /* Shared with the editors, which only ever show in here: compact text, 48px touch targets, one look for each control. */
  .board, .board-panel { flex: 1; display: flex; flex-direction: column; gap: 8px; min-height: 0; }
  .board :global(.card) { padding: 14px; gap: 10px; }
  .board :global(h2) { font: 600 17px/22px var(--font); }
  .board :global(p), .board :global(label), .live { font: 400 16px/20px var(--font); }
  .board :global(.muted) { font: 400 14px/18px var(--font); }
  .board :global(.choices) { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .board :global(.chip) { min-width: 48px; min-height: 48px; padding: 0 14px; font: 500 16px/20px var(--font); }
  .board :global(.chip:where(:not(.primary, .fail))) { background: var(--high); }
  .board :global([aria-pressed='true']), .board :global([aria-checked='true']), .board :global([aria-expanded='true']) { background: var(--selected); color: var(--on-selected); }
  /* A chosen one is ringed as well; an open fold or settings row is not a choice and keeps the tint alone. */
  .board :global([aria-pressed='true']), .board :global([aria-checked='true']) { box-shadow: inset 0 0 0 2px var(--primary); }
  .board :global(:disabled) { opacity: 0.55; }
  .board :global(:is(.warn, .tint, .fail):not(.chip)) { padding: 6px 12px; border-radius: var(--control); }
  .cut { margin-left: 14px; }
  .live { display: flex; align-items: center; gap: 10px; width: 290px; min-height: 52px; text-align: right; }
  .live > .grow { display: grid; }
  .live :global(.vb) { width: 118px; }
  .board-panel { display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1.7fr) minmax(320px, 1fr); gap: var(--gap); }
  /* The board in its own frame, as large as the space allows in either direction. */
  .hung { flex: 1; min-height: 0; display: grid; place-items: center; container-type: size; }
  .hung > :global(.vb) { width: min(100%, 100cqh * 2.06); padding: 2.4%; border-radius: var(--inner, 10px); background: #101112; }
  /* A heading that folds its list, not a call to action. */
  .queue { display: flex; align-items: center; min-height: 48px; margin: -8px 0; font: 600 17px/22px var(--font); }
  .board button.queue { background: none; color: inherit; }
  .queue:not(:disabled)::after { content: '›'; margin-left: 10px; font-size: 22px; color: var(--muted); transform: rotate(-90deg); }
  .queue[aria-expanded='false']::after { transform: rotate(90deg); }
  .end { text-align: right; }
  .slot { padding: 6px 0; }
  .scroll { flex: 1; min-height: 0; }
  .scroll h2 { margin: 6px 0; color: var(--primary); }
  @media (max-width: 860px) {
    .board-panel { grid-template: 420px 380px / 1fr; overflow-y: auto; }
  }
</style>
