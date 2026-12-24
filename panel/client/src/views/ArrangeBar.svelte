<script lang="ts">
  import { LABELS } from '../core/layout.ts'
  import Icon from '../shell/Icon.svelte'
  import { resetLayout, undoArrange } from '../shell/arrange.ts'
  import { arrange } from '../shell/runtime.ts'

  // The line in the header while cards are moved. It loads with what moves them.
  const picked = $derived(LABELS.get($arrange.picked ?? ''))
</script>

<div class="banner tint grow" role="status" data-testid="arrange-bar">
  <!-- Keep room for a connection notice even when a card is selected. -->
  <span class="grow clamp2">{picked ? `Tap the card to swap with ${picked}.` : 'Tap two cards to swap them.'}</span>
  <button type="button" class="chip" data-testid="arrange-undo" disabled={$arrange.undo.length === 0} onclick={undoArrange}>
    <Icon name="undo" />Undo
  </button>
  <button type="button" class="chip" data-testid="arrange-reset" onclick={resetLayout}>Reset</button>
</div>

<style>
  /* Beside a connection notice on a narrow display the date gives its room to these words, which would be cut to
     "Tap two…". It comes back when the notice goes or Arrange ends. */
  @media (max-width: 1600px) { :global(header:has(.beside) .date) { display: none; } }
</style>
