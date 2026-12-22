<script lang="ts">
  import { healthBoard } from '../core/health-detail.ts'
  import type { Entry } from '../core/view-model.ts'
  import Facts from './Facts.svelte'
  import Icon from '../shell/Icon.svelte'

  // Only the shared clock and reported readings drive this board.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const board = $derived(healthBoard(entries, now))
  const beat = $derived(board.heartbeat)
  // The one check opened to its full text. A key that is no longer reported opens nothing.
  let opened = $state.raw<string | null>(null)
</script>

<div class="board" data-testid="health-detail" data-state={board.worst ?? 'empty'}>
  {#if board.total === 0}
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
    </section>
    <!-- The lanes scroll when they are long, so the keyboard has to be able to reach them. -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="ledger" role="region" aria-label="Reported checks" tabindex="0">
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
                <h2>{check.entry.label}</h2>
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
                  <button type="button" class="toggle" aria-expanded={open} onclick={() => (opened = open ? null : check.entry.key)}>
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
    overflow-y: auto;
    touch-action: pan-y;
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
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: clamp(4px, 0.7vh, 9px) var(--gap);
  }

  /* The lanes that ask for something get wider checks, with room for their reasons. */
  .lane[data-rank='fault'] > .checks,
  .lane[data-rank='missing'] > .checks {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .check {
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
    gap: 0.7em;
    padding: 0.25em 0.9em;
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

  .check.simple h2 {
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

  .check h2 {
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

  .toggle {
    display: flex;
    align-items: center;
    align-self: flex-start;
    justify-content: center;
    min-height: var(--tap);
    margin-top: 6px;
    padding: 0 20px;
    border-radius: var(--pill);
    background: var(--high);
    color: var(--ink);
    font: var(--label);
    white-space: nowrap;
  }

  .toggle[aria-expanded='true'] {
    background: var(--selected);
    color: var(--on-selected);
  }
</style>
