<script lang="ts">
  import { now, session, storage, view } from '../shell/runtime.ts'
  import type { TimerCard } from '../core/timer-view.ts'
  import { describe } from '../core/view-model.ts'

  // Rendered inside the Timers card's button, after its heading: spans only.
  // The card reads the board once and hands it in, so the heading, the tap and these rows agree.
  let { card }: { card: TimerCard } = $props()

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
  <!-- Only until the board with the buttons has loaded, or when it cannot. -->
  <span class="kt-rows" data-testid="timer-glance" data-rows={board.rows.length}>
    {#each board.rows as row (row.slot)}
      <span class="reading" data-testid="entry-{row.key}" data-timer={row.slot} data-status={row.status}>
        <span class="grow ell">{row.name}</span><span class="kt-left">{row.value}</span>
      </span>
    {/each}
  </span>
{:else if plan}
  {#each plan.rows as { entry } (entry.key)}
    <span class="reading" data-testid="timer-countdown-{entry.key}">{describe(entry, $now).value}</span>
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
  .kt-rows { display: grid; flex: 1; align-content: space-evenly; }
  .kt-left { font-weight: 700; font-variant-numeric: tabular-nums; }
  [data-status='ringing'] { background: var(--attention); color: var(--on-attention); }
</style>
