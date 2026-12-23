<script lang="ts">
  import { session, storage, view } from '../shell/runtime.ts'
  import Photo from './Photo.svelte'
  import type { TimerCard } from '../core/timer-view.ts'
  import type { CountdownFace } from '../core/countdown-view.ts'

  // Rendered inside the Timers card's button, after its heading: spans only.
  // The card reads the board once and hands it in, so the heading, the tap and these rows agree.
  let { card, countdowns }: { card: TimerCard; countdowns: readonly CountdownFace[] | null } = $props()

  // More dots than this no longer read as places: the place is written out.
  const DOTS = 12

  const board = $derived(card.board)
  const plan = $derived(card.stand)

  // The first ring loads the chime. It sounds only on a screen where someone turned it on.
  const ringing = $derived(board.rows.some(({ status }) => status === 'ringing'))
  $effect(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && ringing) {
      void import('../core/timer-chime.ts').then(chime => chime.pageChime({ session, storage, view }), () => {})
    }
  })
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
  {#each countdowns ?? [] as { sheet, shown, at, live } (sheet.entry.key)}
    {@const count = sheet.rows.length}
    <span class="event" data-testid="timer-countdown-{sheet.entry.key}" data-view={live ? 'live' : 'browse'}>
      {#if shown}
        {#if shown.art}
          <Photo art revision={shown.art} />
        {/if}
        <span class="what">
          <span class="clamp2">{shown.title}</span>
          {#if shown.subtitle}
            <span class="sub ell" data-testid="countdown-subtitle">{shown.subtitle}</span>
          {/if}
        </span>
        <span class="remaining ell">{shown.text}</span>
        <span class="muted ell">{shown.when}</span>
      {:else}
        <span class="clamp2">{sheet.reading.value}</span>
      {/if}
      {#if count > 1}
        <span class="pips" role="img" aria-label={shown ? `${at + 1} of ${count}` : sheet.count} data-testid="countdown-dots">
          {#if count > DOTS}
            {shown ? `${at + 1}/${count}` : count}
          {:else}
            {#each sheet.rows as row, place (row.index)}
              <span class="pip" class:here={place === at}></span>
            {/each}
          {/if}
        </span>
      {/if}
    </span>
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
  .what {
    display: block;
    max-width: 100%;
  }

  .sub {
    display: block;
  }

  /* One dot per countdown, as a row under the date. The wide one is shown now. */
  .pips {
    display: flex;
    flex: none;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-height: 8px;
    font: var(--detail);
  }

  .pip {
    width: 8px;
    height: 8px;
    border-radius: var(--pill);
    background: currentColor;
    opacity: 0.45;
  }

  .pip.here {
    width: 22px;
    opacity: 1;
  }

  /* Each row grows to fit its name and time. */
  .timers {
    display: grid;
    flex: 1 0 auto;
    gap: 4px;
    min-height: 0;
  }

  .timer {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
    min-height: 1.4em;
    padding: 0 5px;
    border-radius: var(--control);
  }

  .who {
    display: flex;
    flex: 1;
    gap: 6px;
    align-items: baseline;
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
