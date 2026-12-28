<script module lang="ts">
  /** What this display may open. The first three are for everybody, children too, and have a drawing. */
  export const boardTabs = (can: (grant: string) => boolean) => ([
    ['pic', 'Pictures', can('send'), 'photos'],
    ['message', 'Words', can('send'), 'words', 'M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM7 9h10M7 13h6'],
    ['art', 'Paint', can('send'), 'palette'],
    ['library', 'Library', can('library')], ['schedule', 'Automations', can('schedule')], ['', 'Queue', true],
  ] as [string, string, boolean, string?, string?][]).filter(row => row[2])
</script>

<script lang="ts">
  import { untrack } from 'svelte'
  import { explain, failure, readBoard, serial, type Answer, type Ask, type BoardRead } from '../core/board-actions.ts'
  import { boardDetail, boardTime, type BoardPlan } from '../core/board-detail.ts'
  import { cardRequest, link } from '../core/card-actions.ts'
  import { sheetKeys, within } from '../core/first-read.ts'
  import { ending } from '../core/opening.ts'
  import Icon from '../shell/Icon.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import BoardTap from './BoardTap.svelte'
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
    return import.meta.env.VITE_PANEL_CONTROLS === '1' && own ? serial(body => cardRequest('board', own.over ? NaN : own.epoch, body)) : undefined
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
    const opens = !first
    first = readBoard(await within($keys, lasting({ op: 'read' })))
    fresh = true
    if (opens && !tab && first.can('send')) choose('pic')
  }
  // The card chosen among those that come, by its own name: the list moves under it.
  let row = $state.raw('')
  const plan = $derived(report.plan)
  const chosen = $derived(plan?.rows.find(one => one.id === row))
  let said = $state.raw<Partial<Answer>>({})
  let busy = $state.raw(false)
  /** One tap. What the board is like after it comes to every display by itself. With a key that is not about the chosen card the choice ends. */
  const tell = (does?: string | null, own?: string | null) => async () => {
    ending(1000) // the same key then stands for the next card
    busy = true
    said = {}
    if (own) row = ''
    const told = said = await lasting({ op: 'plan', do: does }).catch(error => ({ said: explain(failure(error)), no: true })) as Answer
    busy = false
    // It is about that moment. What hangs there and what comes goes on without it.
    setTimeout(() => said === told && (said = {}), 20_000)
  }
  function choose(next: string) {
    tab = next
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && next && !Studio) void import('./BoardStudio.svelte').then(module => Studio = module.default, () => tab = '')
  }
</script>

<div class="board">
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first !== null}
  <!-- It has its place from the start, so nothing moves when the tabs come. -->
  <div class="choices tabs">
    {#if tabs.length}
      <div class="choices grow" role="group" aria-label="Board" data-testid="board-tabs">
        {#each tabs as [id, label, , icon, path] (id)}
          <button type="button" class="chip {icon ? 'big' : 'calm'}" aria-pressed={tab === id} onclick={() => choose(id)}>{#if icon}<Icon name={icon} {path} />{/if}{label}</button>
        {/each}
      </div>
    {/if}
    {#if tab && tab !== 'pic' && tab !== 'message'}
      <button type="button" class="live" data-testid="board-live" onclick={() => choose('')}>
        <span class="grow"><span>{offline ? 'Last reported' : report.sleep || (report.waits ? 'Not on the board yet' : 'On the board now')}</span><span>{report.source ?? 'Unavailable'}</span></span>
        {#if frame}<BoardFrame {frame} />{/if}
      </button>
    {/if}
  </div>
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  {#if !fresh}
    <!-- Another picture says that the board reports again, so nobody waits for the next try. After a no it asks quietly. -->
    {#key frame}<FirstRead what="board controls" {read} keys={$keys} back={first === null} refused={() => first = null} />{/key}
  {/if}
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && ask && first && Studio}
  <Studio ask={lasting} {first} {tab} {offline} paused={!fresh} {now} source={report.now} waits={report.waits} shown={frame} blank={note} go={choose} />
{/if}
{#if !(tab && Studio && tabs.length)}
<div class="board-panel" data-testid="board-detail">
  <section class="card stack preview">
    <div class="choices">
      <div class="grow"><p class="muted">{offline ? 'Last reported frame' : report.waits || 'On the board now'}{plan?.why ? ' · ' + plan.why : ''}</p><h2 class="ell">{report.source ?? 'Unavailable'}</h2></div>
      <div class="end" data-testid="board-ttl"><p class="muted">Until</p><p>{boardTime(report.expires, now, offline) || 'No expiry reported'}</p></div>
    </div>
    <div class="hung"><BoardFrame {frame} {note} /></div>
    <div class="choices" class:taps={plan}>
      {#if plan && tabs.length}{@render taps(plan.keys)}{/if}
      {#if report.sleep && report.sleep !== note}<p class="warn">{report.sleep}</p>{/if}
      <span class="grow"></span>
      <button type="button" class="chip" data-testid="board-info" onclick={more}>More info</button>
    </div>
  </section>
  <section class="card stack">
  {#if plan}
    <div class="next">
      <h2 class="grow">Coming&nbsp;up</h2>
      {#if tabs.length}<p role="status" class:warn={said.no} class:tint={said.said}>{said.said || plan.tip}</p>{/if}
    </div>
    <div class="scroll stack" data-testid="board-plan">
      {#each plan.rows as { id, name, note }, place (place)}
        <button type="button" class="pick" aria-pressed={row === id} disabled={!id} onclick={() => row = id!}>{name}<span class="muted">{note}</span></button>
      {/each}
    </div>
    {#if tabs.length}<div class="choices taps all">{@render taps(plan.all, chosen?.does)}</div>{/if}
  {:else}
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
  {/if}
  </section>
</div>
{/if}
</div>

<!-- Those below the list do nothing until a card is chosen, and then what they can do with that one. -->
{#snippet taps(keys: BoardPlan['keys'], those?: BoardPlan['rows'][0]['does'])}
  {#each keys as [text, confirm, own], place (place)}
    {@const does = own ?? those?.[place]}
    {@const act = tell(does, own)}
    <BoardTap {text} {confirm} {act} disabled={!does || offline || !fresh || busy} />
  {/each}
{/snippet}

<style>
  /* Shared with the editors, which only ever show in here: compact text, 48px touch targets, one look for each control. */
  .board { flex: 1; display: flex; flex-direction: column; gap: 8px; min-height: 0; }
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
  .board :global(:is(:disabled, [aria-disabled='true'])) { opacity: 0.55; }
  /* What cannot be sent has no color that calls for a finger. */
  .board :global(.primary:disabled) { background: var(--muted); }
  .board :global(:is(.warn, .tint, .fail):not(.chip)) { padding: 6px 12px; border-radius: var(--control); }
  .tabs { min-height: 56px; }
  .board .big { min-height: 56px; padding: 0 22px 0 16px; font-size: 19px; }
  /* Not at the right edge: the small board that comes there would push them from under the finger. */
  .board .big + .calm { margin-left: 14px; }
  .board :global(.calm:where(:not([aria-pressed='true'], [aria-expanded='true']))) { background: none; }
  /* An answer of two lines has its room beside the heading, so the list below never moves under a finger. */
  .live, .next { display: flex; align-items: center; gap: 10px; min-height: 52px; }
  .live { width: 290px; text-align: right; }
  .live > .grow { display: grid; }
  .live :global(.vb) { width: 118px; }
  /* The same two columns for the queue and the editors, so the board stays where it is when they come. */
  .board > :global(:is(.board-panel, .studio):where(:not([hidden]))) { flex: 1; display: grid; grid-template: minmax(0, 1fr) / minmax(0, var(--half, 1.3fr)) minmax(340px, 1fr); gap: 8px var(--gap); min-height: 0; }
  /* A board in its own dark frame in every theme. The large one is as large as the space allows in either direction,
   * and a point on it still maps to its cell by proportion. */
  .board :global(:is([role='img'], .hung > *)) { border-radius: 4px; background: #101112; box-shadow: 0 0 0 var(--frame, 4px) #101112; }
  .board :global(.hung) { --frame: 10px; flex: 1; min-height: 0; display: grid; place-items: center; container-type: size; }
  .board :global(.hung > *) { width: min(100% - 26px, 100cqh * 2.1346 - 56px); }
  /* A heading that folds its list, not a call to action. */
  .queue { display: flex; align-items: center; min-height: 48px; margin: -8px 0; font: 600 17px/22px var(--font); }
  .board button.queue { background: none; color: inherit; }
  .queue:not(:disabled)::after { content: '›'; margin-left: 10px; font-size: 22px; color: var(--muted); transform: rotate(-90deg); }
  .queue[aria-expanded='false']::after { transform: rotate(90deg); }
  .end { text-align: right; }
  .slot { padding: 6px 0; }
  .scroll { flex: 1; min-height: 0; }
  .pick, .taps > :global(.chip) { min-height: var(--row, 56px); font: 500 var(--size, 17px)/1.3 var(--font); }
  .pick { display: grid; flex: none; padding: 6px 14px; border-radius: var(--control); background: var(--high); text-align: left; }
  .pick:disabled { opacity: 1; }
  .all > :global(*) { flex: 1 0 30%; }
  .scroll h2 { margin: 6px 0; color: var(--primary); }
  @media (min-height: 900px) {
    .board { --half: 1fr; --row: 72px; --size: 21px; }
    .tabs { min-height: 80px; }
    .board .big { min-height: 80px; padding: 0 34px 0 26px; font-size: 27px; }
    .big :global(svg) { width: 38px; height: 38px; }
  }
  @media (max-width: 860px) {
    .board > .board-panel { grid-template: 420px 380px / 1fr; overflow-y: auto; }
    .board > :global(.studio) { grid-template: auto / 1fr; overflow-y: auto; }
  }
</style>
