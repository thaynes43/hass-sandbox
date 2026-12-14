<script lang="ts">
  import { healthBoard } from '../core/health-detail.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'

  /*
   * Home's Health group as a status board, in place of the plain sheets. The
   * heartbeat keeps the left side. The other entries are in lanes at the
   * right, the most pressing first. It is read-only: it takes the entries and
   * the clock it is handed, and has no timer, request or action of its own.
   */
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const board = $derived(healthBoard(entries, now))
  const beat = $derived(board.heartbeat)
  // The one check opened to its full text. A key that is no longer reported opens nothing.
  let opened = $state<string | null>(null)
</script>

<div class="board" data-testid="health-detail" data-state={board.worst ?? 'empty'}>
  {#if board.total === 0}
    <p class="card muted none">This is no longer reported.</p>
  {:else}
    <section class="pulse card" data-rank={beat?.rank ?? 'none'} aria-label="Heartbeat">
      <div class="top">
        <span class="mark"><Icon name="health" /></span>
        <span class="kicker grow">Heartbeat</span>
        {#if beat}
          <span class="word">{beat.word}</span>
        {/if}
      </div>
      {#if beat}
        <article class="beat" data-testid="detail-{beat.entry.key}" data-tone={beat.reading.tone}>
          <h2>{beat.entry.label}</h2>
          <p class="age">{beat.reading.value}</p>
          {#if beat.reading.title !== beat.entry.label}
            <p>{beat.reading.title}</p>
          {/if}
          {#if beat.reading.detail}
            <p class="stamp">{beat.reading.detail}</p>
          {/if}
          <dl class="facts">
            {#each beat.rows as [name, value] (name)}
              <dt>{name}</dt>
              <dd>{value}</dd>
            {/each}
          </dl>
        </article>
      {:else}
        <p class="age">No heartbeat</p>
        <p class="stamp">Health has no single date and time reading to use as a heartbeat.</p>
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
          <p class="lanehead"><span>{lane.title}</span><span class="lanecount">{lane.checks.length}</span></p>
          <div class="checks">
            {#each lane.checks as check (check.entry.key)}
              {@const open = opened === check.entry.key}
              <article
                class="check"
                class:closed={check.long && !open}
                data-testid="detail-{check.entry.key}"
                data-tone={check.reading.tone}
                data-rank={check.rank}
              >
                <h2>{check.entry.label}</h2>
                <p class="value" class:wordy={check.wordy}>{check.reading.value}</p>
                {#if check.reading.title !== check.entry.label}
                  <p class="clip">{check.reading.title}</p>
                {/if}
                {#if check.reading.detail}
                  <p class="more clip">{check.reading.detail}</p>
                {/if}
                <dl class="facts">
                  {#each check.rows as [name, value] (name)}
                    <dt>{name}</dt>
                    <dd class="clip">{value}</dd>
                  {/each}
                </dl>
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
  /*
   * Role tokens only, and only text on a fill the theme tests pair up. A block
   * on a colored fill sets quiet and rule to its own text color, so nothing
   * muted is put on a color it was not chosen for.
   */
  .board {
    --quiet: var(--muted);
    --rule: var(--line);
    display: grid;
    flex: 1;
    grid-template-columns: 540px minmax(0, 1fr);
    gap: var(--gap);
    min-height: 0;
  }

  .none {
    grid-column: 1 / -1;
    align-self: start;
  }

  .pulse {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 28px;
    overflow-y: auto;
    overflow-wrap: anywhere;
    touch-action: pan-y;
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

  .top {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .mark :global(svg) {
    width: 44px;
    height: 44px;
  }

  .kicker,
  .lanehead {
    font: var(--label);
    letter-spacing: 2px;
    text-transform: uppercase;
  }

  .word {
    padding: 6px 16px;
    border: 2px solid currentColor;
    border-radius: var(--pill);
    font: var(--label);
    white-space: nowrap;
  }

  .beat {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 8px;
  }

  .age {
    font: var(--display);
    letter-spacing: -3px;
  }

  .stamp,
  .more,
  dt {
    color: var(--quiet);
  }

  dl {
    margin-top: 4px;
    padding-top: 12px;
    border-top: 1px solid var(--rule);
  }

  dl:empty {
    display: none;
  }

  .tally {
    display: grid;
    gap: 4px;
    margin-top: auto;
    padding-top: 16px;
    border-top: 1px solid var(--rule);
  }

  .count {
    display: flex;
    align-items: baseline;
    gap: 12px;
  }

  .n {
    min-width: 44px;
    font: var(--value);
    text-align: right;
  }

  .ledger {
    display: flex;
    flex-direction: column;
    gap: 20px;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  .lane {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .lanehead {
    display: flex;
    align-items: center;
    gap: 12px;
    color: var(--muted);
  }

  .lane[data-rank='fault'] > .lanehead {
    color: var(--ink);
  }

  .lanecount {
    padding: 2px 12px;
    border-radius: var(--pill);
    background: var(--surface);
    color: var(--ink);
    letter-spacing: 0;
  }

  .lane[data-rank='fault'] .lanecount {
    background: var(--error);
    color: var(--on-error);
  }

  .lane[data-rank='missing'] .lanecount {
    background: var(--attention);
    color: var(--on-attention);
  }

  .checks {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--gap);
    align-items: start;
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
