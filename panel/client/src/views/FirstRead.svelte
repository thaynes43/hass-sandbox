<script lang="ts">
  import { untrack } from 'svelte'
  import { firstRead, type FirstRead, type Keys, type Waiting } from '../core/first-read.ts'

  // Stands in place of keys that wait for their first answer, and gets it: it reads while it is on the sheet
  // (core/first-read.ts). Show it for as long as the answer is missing. Each session is asked anew.
  let { what, read, keys, refused }: {
    /** The name of the keys, a plural. */
    what: string
    /** Fails with the gateway's error. The sheet keeps the answer. */
    read: () => Promise<unknown>
    /** Of the session. Without one nothing is asked. */
    keys?: Keys
    /** A clear no, before any answer. Nothing is asked again. */
    refused?: () => void
  } = $props()
  let waiting = $state.raw<Waiting>('')
  let first: FirstRead
  $effect.pre(() => {
    const own = keys
    return own && untrack(() => {
      waiting = ''
      first = firstRead(() => read().then(() => { own.had = true }), next => {
        waiting = next
        if (next === 'no') refused?.()
      }, own.back, own.had)
      return first.close
    })
  })
</script>

{#if waiting === 'late' || waiting === 'lost'}
  <div class="row" data-testid="first-read">
    <p class="muted" role="status">{waiting === 'late' ? `Loading ${what}…` : `${what[0].toUpperCase() + what.slice(1)} are unavailable. The panel tries again by itself.`}</p>
    {#if waiting === 'lost'}<button type="button" class="chip" onclick={() => first.again()}>Try again</button>{/if}
  </div>
{/if}
