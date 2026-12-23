<script lang="ts">
  import { tick } from 'svelte'
  import { alertHistory, checkerReport, healthBoard, muteStatus } from '../core/health-detail.ts'
  import type { Entry } from '../core/view-model.ts'
  import Facts from './Facts.svelte'
  import Icon from '../shell/Icon.svelte'

  // Only the shared clock and reported readings drive this board.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const board = $derived(healthBoard(entries, now))
  const beat = $derived(board.heartbeat)
  const alerts = $derived(alertHistory(entries))
  let historyOpen = $state(false)
  // The one check opened to its full text. A key that is no longer reported opens nothing.
  let opened = $state.raw<string | null>(null)
  // Status changes also change row keys. Only the fixed public label follows a
  // checker across lanes. Never retain the opened report across a diff or outage.
  let selected = $state.raw<string | null>(null)
  const current = $derived(entries.find(entry =>
    (entry.kind === 'checker' || entry.kind === 'dependency') && entry.label === selected))
  const report = $derived(current && checkerReport(current))
  const mute = $derived(current && muteStatus(current))
  let back = $state.raw<globalThis.HTMLButtonElement>()
  let ledger = $state.raw<globalThis.HTMLDivElement>()

  async function show(label: string) {
    selected = label
    await tick()
    back?.focus()
  }

  async function close() {
    const label = selected
    selected = null
    await tick()
    if (!ledger) return
    const button = Array.from(ledger.querySelectorAll('button')).find(item => item.value === label)
    const target = button ?? ledger
    target.focus()
  }
</script>

<div class="board" data-testid="health-detail" data-state={board.worst ?? 'empty'}>
  {#if board.total === 0 && !selected}
    <p class="card muted none">This is no longer reported.</p>
  {:else}
    <section class="pulse card" data-rank={beat?.rank ?? 'none'} aria-label="Heartbeat">
      <span class="mark"><Icon name="health" /></span>
      {#if beat}
        <article class="beat" data-testid="detail-{beat.entry.key}" data-tone={beat.reading.tone}>
          <div>
            <h2>{beat.entry.label}</h2>
            {#if beat.reading.detail}
              <p class="stamp">{beat.reading.detail}</p>
            {/if}
            <Facts rows={beat.rows} />
          </div>
          <div class="timing">
            <span class="word">{beat.word}</span>
            <span class="age">{beat.reading.value}</span>
          </div>
        </article>
      {:else}
        <p class="grow">No heartbeat reported</p>
      {/if}
      {#if board.tally.length > 0}
        <div class="tally">
          {#each board.tally as item (item.rank)}
            <p class="count" data-rank={item.rank}><span class="n">{item.count}</span><span>{item.words}</span></p>
          {/each}
        </div>
      {/if}
      {#if !selected && (alerts.length || historyOpen)}
        <button type="button" class="chip" aria-expanded={historyOpen} onclick={() => historyOpen = !historyOpen}>
          {historyOpen ? 'Back to checks' : 'Alert history'}
        </button>
      {/if}
    </section>
    {#if historyOpen}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <section class="stack scroll" data-testid="health-history" aria-label="Alert history" tabindex="0">
        <h2>Recent alert history</h2>
        {#if alerts.length}
          <div class="card" role="table" aria-label="Latest 20 reported changes">
            <div role="row" class="muted">
              <span role="columnheader">When</span>
              <span role="columnheader">Checker</span>
              <span role="columnheader">Check</span>
              <span role="columnheader">Change</span>
            </div>
            {#each alerts as alert, index (index)}
              <div role="row">
                <span role="cell" class="stamp">{alert.time}</span>
                <span role="rowheader">{alert.label}</span>
                <span role="cell">{alert.name}</span>
                <span role="cell">{alert.before}{alert.elapsed ? ' for ' + alert.elapsed : ''} → {alert.after}</span>
              </div>
            {/each}
          </div>
        {:else}
          <p class="card muted">No recent changes available.</p>
        {/if}
      </section>
    {:else if selected}
      <section class="stack scroll" data-testid="health-results" aria-label={selected}>
        <div class="row">
          <button type="button" class="chip" bind:this={back} onclick={close}>
            <Icon name="back" />Back to checks
          </button>
          <div class="grow">
            <h2>{selected}</h2>
            {#if report?.checked}<p class="stamp">Last checked {report.checked}</p>{/if}
            {#if mute}<p>{mute}</p>{/if}
          </div>
          {#if report?.total}<p>{report.passing} of {report.total} passing</p>{/if}
          <span class="status" data-status={current?.state}>{current?.state === 'ok' ? 'OK' : current?.state ?? 'Unavailable'}</span>
        </div>
        {#if report?.results.length}
          <div class="card" role="table" aria-label={selected}>
            <div role="row" class="muted">
              <span role="columnheader">Check</span>
              <span role="columnheader">Status</span>
              <span role="columnheader">Reading</span>
              <span role="columnheader">Changed</span>
            </div>
            {#each report.results as result, index (index)}
              <div role="row">
                <span role="rowheader">{result.name}</span>
                <span role="cell" class="status" data-status={result.state}>{result.state === 'ok' ? 'OK' : result.state ?? 'Unknown'}</span>
                <span role="cell">{result.value && result.value !== result.state ? result.value : '—'}</span>
                <span role="cell" class="stamp">{result.changed ?? '—'}</span>
              </div>
            {/each}
          </div>
          {#if report.clipped || (report.total && report.total > report.results.length)}
            <p class="muted">Showing {report.results.length} individual results.</p>
          {/if}
        {:else}
          <p class="card muted">{current?.state || report ? 'No individual results reported.' : 'Current results are unavailable.'}</p>
        {/if}
      </section>
    {/if}
    <!-- The lanes scroll when they are long, so the keyboard has to be able to reach them. -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="ledger scroll" bind:this={ledger} class:concealed={!!selected || historyOpen} role="region" aria-label="Reported checks" tabindex="0">
      {#each board.lanes as lane (lane.rank)}
        <section class="lane" data-testid="health-lane-{lane.rank}" data-rank={lane.rank}>
          {#if board.lanes.length > 1 || lane.rank !== 'ok'}
            <p class="lanehead">{lane.title}</p>
          {/if}
          <div class="checks">
            {#each lane.checks as check (check.entry.key)}
              {@const open = opened === check.entry.key}
              {@const simple = check.rank === 'ok' && check.reading.value.toLowerCase() === 'ok' && !check.reading.detail && check.reading.title === check.entry.label && !check.rows.length && !check.long}
              <article
                class="check"
                class:simple
                class:closed={check.long && !open}
                data-testid="detail-{check.entry.key}"
                data-tone={check.reading.tone}
                data-rank={check.rank}
              >
                {#if simple}
                  <span class="tick" role="img" aria-label={check.word}><Icon name="check" /></span>
                {/if}
                {#if check.entry.kind === 'checker' || check.entry.kind === 'dependency'}
                  <button class="drill line" type="button" value={check.entry.label} onclick={() => show(check.entry.label)}>
                    {check.entry.label}<Icon name="next" />
                  </button>
                  {#if muteStatus(check.entry)}<span class="stamp">Alerts muted</span>{/if}
                {:else}
                  <h2>{check.entry.label}</h2>
                {/if}
                {#if !simple}
                  <p class="value" class:wordy={check.wordy}>{check.reading.value}</p>
                {/if}
                {#if check.reading.title !== check.entry.label}
                  <p class="clip">{check.reading.title}</p>
                {/if}
                {#if check.reading.detail}
                  <p class="more clip">{check.reading.detail}</p>
                {/if}
                <Facts rows={check.rows} />
                {#if check.long}
                  <button type="button" class="chip toggle" aria-expanded={open} onclick={() => (opened = open ? null : check.entry.key)}>
                    {open ? 'Show less' : 'Show all'}
                  </button>
                {/if}
              </article>
            {/each}
          </div>
        </section>
      {:else}
        <p class="card muted">No other checks are reported.</p>
      {/each}
    </div>
  {/if}
</div>

<style>
  .board {
    --quiet: var(--muted);
    --rule: var(--line);
    --good: light-dark(#006959, #79e1b2);
    display: grid;
    flex: 1;
    grid-template-rows: auto minmax(0, 1fr);
    gap: var(--gap);
    min-height: 0;
    min-width: 0;
  }

  .none {
    grid-row: 1 / -1;
    align-self: start;
  }

  .pulse {
    display: flex;
    align-items: center;
    gap: 1em;
    padding: 0.8em 1.1em;
    max-height: 30vh;
    overflow-y: auto;
    overflow-wrap: anywhere;
    touch-action: pan-y;
    font-size: clamp(16px, 1.12vw, 24px);
    line-height: 1.25;
  }

  .pulse[data-rank='ok'] {
    background: linear-gradient(105deg, color-mix(in srgb, var(--good) 12%, var(--surface)), var(--surface));
  }

  .pulse .chip {
    color: var(--on-selected);
    background: var(--selected);
  }

  .pulse[data-rank='overdue'] {
    --quiet: var(--on-error);
    --rule: var(--on-error);
    background: var(--error);
    color: var(--on-error);
  }

  .pulse[data-rank='missing'],
  .pulse[data-rank='none'] {
    --quiet: var(--on-attention);
    --rule: var(--on-attention);
    background: var(--attention);
    color: var(--on-attention);
  }

  .mark,
  .tick {
    display: grid;
    place-items: center;
    flex: none;
    border-radius: 50%;
    width: 2.7em;
    height: 2.7em;
    background: color-mix(in srgb, currentColor 12%, transparent);
  }

  .mark :global(svg) {
    width: 65%;
    height: 65%;
  }

  .pulse[data-rank='ok'] .mark,
  .pulse[data-rank='ok'] .word,
  .tick {
    color: var(--good);
  }

  .beat {
    display: flex;
    flex: 1;
    align-items: center;
    justify-content: space-between;
    gap: 1em;
  }

  .beat h2 {
    font: 500 1.1em/1.3 var(--font);
  }

  .timing {
    text-align: end;
  }

  .word {
    display: block;
    font-weight: 500;
  }

  .stamp, .age {
    font-size: 0.83em;
    font-variant-numeric: tabular-nums;
  }

  .age,
  .stamp,
  .more,
  .board :global(dt) {
    color: var(--quiet);
  }

  .board :global(dl) {
    margin-top: 4px;
    padding-top: 12px;
    border-top: 1px solid var(--rule);
  }

  .board :global(dl:empty) {
    display: none;
  }

  .tally {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 1em;
    align-items: center;
    max-width: 42%;
    padding-inline-start: 1em;
    border-left: 1px solid var(--rule);
  }

  .count {
    display: flex;
    align-items: center;
    gap: 0.5em;
    font-size: 0.88em;
  }

  .n {
    font-size: 1.95em;
    font-weight: 500;
  }

  .ledger, .lane {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .ledger {
    min-height: 0;
  }

  .lane {
    flex: none;
  }

  .lane:only-child[data-rank='ok'] {
    flex-grow: 1;
  }

  .lanehead {
    font: var(--label);
  }

  .checks {
    display: grid;
    flex: auto;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: clamp(4px, 0.7vh, 9px) var(--gap);
  }

  /* The lanes that ask for something get wider checks, with room for their reasons. */
  .lane[data-rank='fault'] > .checks,
  .lane[data-rank='missing'] > .checks {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .check {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
    padding: 14px 20px;
    border: 2px solid var(--surface);
    border-radius: var(--card);
    background: var(--surface);
    overflow-wrap: anywhere;
  }

  .simple {
    flex-direction: row;
    align-items: center;
    gap: 0.5em;
    padding: 0 0.75em;
    font-size: clamp(16px, 1.08vw, 23px);
    border: none;
    border-radius: 0.6em;
  }

  .tick {
    width: 1.4em;
    height: 1.4em;
  }

  .tick :global(svg) {
    width: 78%;
    height: 78%;
    stroke-width: 2.5;
  }

  .check.simple :is(h2, .drill) {
    font: 450 1em/1.25 var(--font);
  }

  .check[data-rank='fault'] {
    --quiet: var(--on-error);
    --rule: var(--on-error);
    border-color: var(--error);
    background: var(--error);
    color: var(--on-error);
  }

  /* No reading: a dashed edge and slanted words, so it is not told by color alone. */
  .check[data-rank='missing'] {
    border: 2px dashed var(--muted);
  }

  .check[data-rank='missing'] > .value {
    color: var(--muted);
    font-style: italic;
  }

  .check :is(h2, .drill) {
    font: var(--label);
    letter-spacing: 0;
  }

  .value {
    font: var(--value);
    letter-spacing: -1px;
  }

  .value.wordy {
    font: var(--body);
    letter-spacing: 0;
  }

  .closed :global(dd),
  .closed .clip,
  .closed > .wordy {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
  }

  .ledger.concealed {
    display: none;
  }

  .drill {
    align-self: stretch;
    width: 100%;
    gap: 4px;
    min-height: clamp(44px, 6vh, 64px);
  }

  /* The whole line opens, so the whole line lights up. */
  .drill:active:enabled {
    transform: none;
    box-shadow: none;
  }

  .drill:active::after {
    border-radius: var(--card);
    background: color-mix(in srgb, currentColor 18%, transparent);
  }

  .drill::after {
    content: '';
    position: absolute;
    inset: 0;
  }

  .row {
    flex-wrap: wrap;
  }

  [role='table'] {
    flex: none;
  }

  [role='row'] {
    display: grid;
    grid-template-columns: 3fr 2fr 3fr 3fr;
    align-items: center;
    gap: var(--gap);
    padding: 0.55em 0;
    overflow-wrap: anywhere;
  }

  [role='row'] + div {
    border-top: 1px solid var(--rule);
  }

  .status {
    justify-self: start;
    text-transform: capitalize;
    border-radius: var(--pill);
    padding: 0.2em 0.6em;
    color: var(--quiet);
  }

  .status[data-status='ok'] {
    padding-inline: 0;
    color: var(--good);
  }

  .status:is([data-status='warning'], [data-status='degraded']) {
    background: var(--attention);
    color: var(--on-attention);
  }

  .status[data-status='critical'] {
    background: var(--error);
    color: var(--on-error);
  }

  .toggle {
    align-self: flex-start;
    margin-top: 6px;
    background: var(--high);
    color: var(--ink);
  }
</style>
