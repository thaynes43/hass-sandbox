<script lang="ts">
  import { now } from '../shell/runtime.ts'
  import type { TimerCard } from '../core/timer-view.ts'
  import { describe } from '../core/view-model.ts'

  // Rendered inside the Timers card's button, after its heading: spans only.
  // The card reads the board once and hands it in, so the heading, the tap and these rows agree.
  let { card }: { card: TimerCard } = $props()

  const board = $derived(card.board)
</script>

{#each board.rows as row (row.slot)}
  <!-- Only until the board with the buttons has loaded, or when it cannot. -->
  <span class="reading" class:warn={row.status === 'ringing'} data-testid="entry-{row.key}" data-timer={row.slot} data-status={row.status}>
    <span class="grow ell">{row.name}</span><span>{row.value}</span>
  </span>
{:else}
  {#each card.stand as entry (entry.key)}
    <span class="reading" data-testid="timer-countdown-{entry.key}">{describe(entry, $now).value}</span>
  {:else}
    <!-- Fewer than three timers reported: what the others are doing is not known, so nothing is said to be off. -->
    <span class="reading muted" data-testid="timer-glance-idle" data-slots={board.slots.length}>
      {board.quiet ? 'No timers running' : `${board.slots.length} of 3 timers reported`}
    </span>
  {/each}
{/each}
