<script lang="ts">
  import type { TimerCard } from '../core/timer-view.ts'
  import { describe } from '../core/view-model.ts'

  // Rendered inside the Timers card's button, after its heading: spans only.
  // The card reads the board once and hands it in, so the heading, the tap and these rows agree.
  let { card, now }: { card: TimerCard; now: number } = $props()

  const board = $derived(card.board)
  const plan = $derived(card.stand)
</script>

{#if board.rows.length > 0}
  <span class="timers" data-testid="timer-glance" data-rows={board.rows.length}>
    {#each board.rows as row (row.slot)}
      <span class="timer" data-testid="entry-{row.key}" data-timer={row.slot} data-status={row.status}>
        <span class="who">
          <span class="name ell">{row.name}</span>
          {#if row.note}
            <span class="hint ell">{row.note}</span>
          {/if}
        </span>
        <span class="time">{row.value}</span>
      </span>
    {/each}
  </span>
{:else if plan}
  <!-- All three timers are idle and silent, and the countdown has something to read: it takes the card, as it reads on its own. -->
  {#each plan.rows as row (row.entry.key)}
    {@const reading = describe(row.entry, now)}
    {#if reading.note}
      <span class="note l{row.lines}" class:dense={row.dense} data-testid="timer-countdown-{row.entry.key}" data-tone={reading.tone}>
        {reading.value}
      </span>
    {:else if plan.tall}
      <span class="reading tall" data-testid="timer-countdown-{row.entry.key}" data-tone={reading.tone}>
        <span class="ell">{reading.title}</span>
        <span class="sub">
          <span class="val ell">{reading.value}</span>
          {#if reading.detail}
            <span class="muted grow ell">{reading.detail}</span>
          {/if}
        </span>
      </span>
    {:else}
      <span class="reading" data-testid="timer-countdown-{row.entry.key}" data-tone={reading.tone}>
        <span class="grow ell">{reading.title}</span>
        <span class="val ell">{reading.glance ?? reading.value}</span>
      </span>
    {/if}
  {/each}
  {#if plan.hidden > 0}
    <span class="reading muted">{plan.hidden} more</span>
  {/if}
{:else}
  <!-- Fewer than three timers reported: what the others are doing is not known, so nothing is said to be off. -->
  <span class="reading muted" data-testid="timer-glance-idle" data-slots={board.slots.length}>
    {board.quiet ? 'No timers running' : `${board.slots.length} of 3 timers reported`}
  </span>
{/if}

<style>
  /* One to three rows share the card's fixed box equally, so a row never moves the card. */
  .timers {
    display: grid;
    flex: 1;
    grid-auto-rows: minmax(0, 1fr);
    gap: 4px;
    min-height: 0;
  }

  .timer {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
    min-height: 0;
    padding: 0 12px;
    border-radius: var(--control);
    overflow: hidden;
  }

  .who {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .name {
    font: var(--label);
  }

  .hint {
    color: var(--muted);
    font: var(--detail);
  }

  .time {
    flex: none;
    font: var(--value);
    font-variant-numeric: tabular-nums;
    letter-spacing: -1px;
    white-space: nowrap;
  }

  [data-rows='2'] .name {
    font: var(--title);
  }

  [data-rows='2'] .time {
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  /* A lone timer has the whole card: its name, then the time in the largest type. */
  [data-rows='1'] > .timer {
    flex-direction: column;
    align-items: stretch;
    justify-content: center;
    gap: 0;
  }

  [data-rows='1'] .who {
    flex: none;
  }

  [data-rows='1'] .name {
    font: var(--title);
  }

  [data-rows='1'] .time {
    font: var(--display);
    letter-spacing: -3px;
  }

  [data-status='active'] > .time {
    color: var(--primary);
  }

  [data-status='paused'] > .time {
    color: var(--muted);
  }

  /* A word, not a time: it stays at one size so it fits beside the name. */
  .timers > [data-status='unknown'] > .time {
    color: var(--muted);
    font: var(--value);
    font-style: italic;
    letter-spacing: -1px;
  }

  [data-status='ringing'] {
    background: var(--attention);
    color: var(--on-attention);
  }
</style>
