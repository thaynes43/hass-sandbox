<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { firstRead, type Waiting } from '../core/first-read.ts'

  // Stands in place of keys that wait for their first answer, and gets it: it reads while it is on the sheet
  // (core/first-read.ts). Show it for as long as the answer is missing, in a {#key} of the session.
  let { what, read, back = false, refused }: {
    /** The name of the keys, a plural. */
    what: string
    /** Fails with the gateway's error. The sheet keeps the answer. */
    read: () => Promise<unknown>
    back?: boolean
    /** A clear no. Nothing is asked again. */
    refused?: () => void
  } = $props()
  let waiting = $state.raw<Waiting>('')
  const first = untrack(() => firstRead(read, next => {
    waiting = next
    if (next === 'no') refused?.()
  }, back))
  onDestroy(first.close)
</script>

{#if waiting === 'late' || waiting === 'lost'}
  <div class="row" data-testid="first-read">
    <p class="muted" role="status">{waiting === 'late' ? `Loading ${what}…` : `${what[0].toUpperCase() + what.slice(1)} are unavailable. The panel tries again by itself.`}</p>
    {#if waiting === 'lost'}<button type="button" class="chip" onclick={first.again}>Try again</button>{/if}
  </div>
{/if}
