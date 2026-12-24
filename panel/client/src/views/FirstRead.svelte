<script lang="ts">
  import type { Waiting } from '../core/first-read.ts'

  // One line in place of keys that wait for their first answer (core/first-read.ts). `what` is a plural.
  let { what, waiting, again }: { what: string; waiting: Waiting; again: () => void } = $props()
</script>

{#if waiting === 'late' || waiting === 'lost'}
  <div class="row" data-testid="first-read">
    <p class="muted" role="status">{waiting === 'late' ? `Loading ${what}…` : `${what[0].toUpperCase() + what.slice(1)} are unavailable. The panel tries again by itself.`}</p>
    {#if waiting === 'lost'}<button type="button" class="chip" onclick={again}>Try again</button>{/if}
  </div>
{/if}
